"""What the routes tell of a synth's memory switch."""

import asyncio
import re
from pathlib import Path

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import event, func, select
from test_agent_instance_memory import backend
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_agent_lifecycle import lifecycle_fixture
from test_synth_ownership import client_for

from deerflow.agent_instances.contract import DefinitionSnapshot
from deerflow.agent_instances.memory import execution_memory_enabled
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceRow

pytestmark = pytest.mark.asyncio
INSTANCES = "/api/agent-instances"
INTERFACE = Path(__file__).parents[2] / "frontend-hm/src/core/agent-instances/synths.ts"


@pytest.fixture(autouse=True)
def configuration(monkeypatch):
    from deerflow.config import agents_api_config
    from deerflow.config.agents_api_config import AgentsApiConfig

    monkeypatch.setattr(agents_api_config, "_agents_api_config", AgentsApiConfig(enabled=True, synths=100, synths_per_user=100))


def always_there(interface, answer):
    """Fail when ``answer`` lacks a field the interface declares without ``?``, nested objects included."""
    body = re.search(rf"^export interface {interface}\b[^{{]*\{{\n(.*?)^\}}", INTERFACE.read_text(encoding="utf-8"), re.M | re.S).group(1)
    fields = set(re.findall(r"^  (\w+):", body, re.M))
    assert fields and fields <= set(answer), f"{interface} declares {sorted(fields - set(answer))}, which the answer lacks"
    for name, inner in re.findall(r"^  (\w+)\??: \{\n(.*?)^  \}", body, re.M | re.S):
        if answer.get(name) is not None:
            nested = set(re.findall(r"^    (\w+):", inner, re.M))
            assert nested <= set(answer[name]), f"{interface}.{name} declares {sorted(nested - set(answer[name]))}, which the answer lacks"


async def add_unprepared_synths(sf, total):
    """Rows of synths still being set up, up to ``total`` synths: a list has no Home of theirs to look into."""
    async with sf() as session, session.begin():
        first = (await session.scalars(select(AgentInstanceRow).order_by(AgentInstanceRow.created_at, AgentInstanceRow.id).limit(1))).one()
        for number in range(await session.scalar(select(func.count()).select_from(AgentInstanceRow)), total):
            revision = DefinitionSnapshot.capture(owner_id="alice", config={"name": f"synth-{number}", "memory_enabled": number % 2 == 0}, soul="")
            session.add(AgentDefinitionRevisionRow(revision=revision.revision, owner_id=revision.owner_id, config=revision.config, soul=revision.soul))
            await session.flush()
            key = f"{number:032x}"
            copied = {column.name: getattr(first, column.name) for column in AgentInstanceRow.__table__.columns}
            copied |= {"id": key, "principal_id": "agent:" + key, "creation_id": key, "home_id": None, "status": "provisioning", "definition_revision": revision.revision}
            session.add(AgentInstanceRow(**copied))


async def shown(client, synth_id):
    """What the list and the synth's own page say, and what its definition says."""
    listed = next(row for row in (await client.get(INSTANCES)).json()["instances"] if row["id"] == synth_id)
    one = (await client.get(f"{INSTANCES}/{synth_id}")).json()
    definition = (await client.get(f"{INSTANCES}/{synth_id}/definition")).json()
    always_there("SynthView", listed)
    always_there("SynthView", one)
    always_there("SynthDetail", one)
    return listed["memory_enabled"], one["memory_enabled"], definition["settings"]["memory_enabled"]


@pytest.mark.parametrize("on", [True, False])
async def test_every_answer_about_a_synth_says_whether_its_memory_is_on(instances, monkeypatch, on):
    agents, authority, sf, *_ = await lifecycle_fixture(instances)
    monkeypatch.setattr(agents, "residents", None)
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:
        settings = {} if on else {"memory_enabled": False}
        created = (await client.post(INSTANCES, json={"creation_id": operation(), "name": "Nova", "sharing": "shared", "brief": "", "settings": settings})).json()
        synth = f"{INSTANCES}/{created['id']}"
        assert await shown(client, created["id"]) == (on, on, on)
        renamed = (await client.patch(synth, json={"generation": created["generation"], "name": "Nova 2"})).json()
        paused = (await client.post(f"{synth}/lifecycle", json={"generation": renamed["generation"], "operation_id": operation(), "action": "suspend"})).json()["instance"]
        restored = (await client.post(f"{synth}/lifecycle", json={"generation": paused["generation"], "operation_id": operation(), "action": "restore"})).json()["instance"]
        handed = (await client.post(f"{synth}/owner", json={"operation_id": operation(), "owner_id": "bob"})).json()
        for answer in (created, renamed, paused, restored, handed):
            always_there("SynthView", answer)
            assert answer["memory_enabled"] is on


async def test_switching_follows_the_current_definition_and_keeps_what_was_remembered(instances, tmp_path, monkeypatch):
    agents, authority, sf, _lifecycle, _attachments, _provider, memory = await lifecycle_fixture(instances)
    monkeypatch.setattr(agents, "residents", None)
    agents.memory_service = memory
    agent = await create(agents, shared_with=BOB)
    base = backend(tmp_path)

    async def owners_memory():
        """The owner's way to it now: a manager is bound to one generation of the synth."""
        return base.with_storage(await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True))

    await asyncio.to_thread((await owners_memory()).create_fact, "Kept for later", agent_name="analyst", user_id="alice")

    async def remembered():
        document = await asyncio.to_thread((await owners_memory()).get_memory, agent_name="analyst", user_id="alice")
        return [fact["content"] for fact in document["facts"]]

    generation = agent.generation
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:
        for on in (False, True):
            answer = await client.post(
                f"{INSTANCES}/{agent.id}/lifecycle",
                json={"generation": generation, "operation_id": operation(), "action": "adopt", "brief": "Help.", "settings": {"memory_enabled": on}, "only_if_idle": True},
            )
            assert answer.status_code == 200, answer.text
            generation = answer.json()["instance"]["generation"]
            assert answer.json()["instance"]["memory_enabled"] is on
            assert await shown(client, agent.id) == (on, on, on)
            # A conversation learns and reads only while the memory is on.
            chat = await authority.create(actor=BOB, instance_id=agent.id, creation_id=operation())
            run = await authority.execution(actor=BOB, thread_id=chat["thread_id"])
            assert execution_memory_enabled(run, MemoryConfig()) is on
            assert await remembered() == ["Kept for later"]


async def test_a_list_reads_its_definitions_together_and_the_company_list_says_nothing_of_memory(instances, monkeypatch):
    from deerflow.agent_instances import company

    agents, authority, sf, *_ = await lifecycle_fixture(instances)
    monkeypatch.setattr(agents, "residents", None)

    async def allowed(*args, **kwargs):
        return None

    monkeypatch.setattr(company, "_require_administrator", allowed)
    await create(agents)
    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    counted = {}
    engine = sf.kw["bind"].sync_engine
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:
        # The first read of a new Home is remembered, so it is not counted.
        await client.get(INSTANCES)
        for total in (10, 100):
            await add_unprepared_synths(sf, total)
            event.listen(engine, "before_cursor_execute", record)
            statements.clear()
            try:
                listed = (await client.get(INSTANCES, params={"include_provisioning": True})).json()["instances"]
            finally:
                event.remove(engine, "before_cursor_execute", record)
            # Each has a definition of its own, and every other one is off.
            assert len(listed) == total and len({row["definition_revision"] for row in listed}) == total
            assert sum(row["memory_enabled"] for row in listed) == total // 2
            assert sum("agent_definition_revisions" in statement for statement in statements) == 1
            counted[total] = len(statements)
        assert counted[10] == counted[100]
        answer = await client.get(f"{INSTANCES}/company")
        assert answer.status_code == 200, answer.text
        assert answer.json()["shared"] and "memory_enabled" not in answer.text
