"""What only a synth's owner does, and handing a shared synth to another person."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import httpx
import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import select, text
from test_agent_conversation_http import app_for
from test_agent_instances import create, definition, pending_creation, share
from test_agent_instances import instances as instances
from test_agent_lifecycle import lifecycle_fixture
from test_agent_work_records import command, in_hand_of
from test_agent_work_records import work as work
from test_work_execution import activation
from test_work_execution import execution as execution

from app.gateway.refusals import refusal_handler
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, IsOwner, LifecyclePending, NotOwner, Ownerless, PersonUnavailable, Refusal, SynthOwnerLimit, SynthPrivate
from deerflow.agent_instances.lifecycle import InstanceLifecycle
from deerflow.agent_instances.ownership import hand_over
from deerflow.config import agents_api_config
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.spaces.model import SpaceEventRow, SpaceGrantRow, SpaceRow
from deerflow.persistence.thread_meta.sql import ThreadMetaRepository
from deerflow.spaces.attachments import ResourceMount
from deerflow.spaces.contract import PrincipalRef, ResolvedPrincipal

CAROL = PrincipalRef("human", "carol")


@pytest.fixture(autouse=True)
def room(monkeypatch):
    """Everybody has room for another synth until a test says otherwise."""
    limits = {"per_user": 10}
    monkeypatch.setattr(agents_api_config, "per_person_synth_limit", lambda: limits["per_user"])
    return limits


def people(agents, *, off=()):
    """Resolve Alice, Bob and Carol, but for the people whose accounts are off."""
    resolver = agents.files.registry._resolver
    lookup = agents.directory.human

    async def human(reference):
        if reference.subject_id in off:
            return None
        return ResolvedPrincipal(reference) if reference == CAROL else await lookup(reference)

    agents.directory.human = resolver._human = human


@asynccontextmanager
async def client_for(agents, authority, sf, monkeypatch, person):
    app = app_for(agents, authority, ThreadMetaRepository(sf, instance_authority=authority), monkeypatch, actor=person)
    app.add_exception_handler(Refusal, refusal_handler)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        yield client


async def stored(sf, agent):
    async with sf() as session:
        row = await session.get(AgentInstanceRow, agent.id)
        rows = {held.user_id: held for held in await session.scalars(select(AgentInstanceGrantRow).where(AgentInstanceGrantRow.instance_id == agent.id))}
        operations = list(await session.scalars(select(AgentLifecycleRow).where(AgentLifecycleRow.instance_id == agent.id)))
        home = await session.get(SpaceRow, row.home_id) if row.home_id is not None else None
        return row, rows, operations, home


async def make(sf, agent, **values):
    async with sf() as session, session.begin():
        row = await session.get(AgentInstanceRow, agent.id)
        for name, value in values.items():
            setattr(row, name, value)


async def no_owner(sf, agent):
    await make(sf, agent, owner_id=None, previous_owner_id="alice", ownerless_since=datetime.now(UTC), ownerless_reason="account-off")


def utc(value):
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


@pytest.mark.asyncio
@pytest.mark.parametrize("receiver_held", [True, False])
async def test_a_hand_over_takes_effect_at_once_and_leaves_the_giver_one_of_its_people(instances, receiver_held):
    agents, _files, sf, _catalog = instances
    agent = await create(agents, shared_with=BOB if receiver_held else None)
    _row, _rows, _operations, home_before = await stored(sf, agent)
    async with sf() as session:
        events = len(list(await session.scalars(select(SpaceEventRow).where(SpaceEventRow.space_id == agent.home_id))))
    key, before = operation(), datetime.now(UTC)
    given = await hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=key, owner_id="bob")
    assert (given.owner_id, given.access, given.status, given.generation) == ("bob", "shared", "active", agent.generation)
    row, rows, [recorded], home = await stored(sf, agent)
    assert (row.owner_id, row.owner_set_how, row.owner_set_by, row.owner_seen_at, row.generation, row.sharing) == ("bob", "hand-over", "alice", None, agent.generation, "shared")
    assert utc(row.owner_since) >= before
    assert set(rows) == {"alice"}
    assert (rows["alice"].shared_by, rows["alice"].seen_at) == ("alice", rows["alice"].shared_at) and utc(rows["alice"].shared_at) >= before
    assert (recorded.operation_id, recorded.actor_id, recorded.phase, recorded.prior_status, recorded.generation) == (key, "alice", "complete", "active", agent.generation)
    assert recorded.request == {"action": "hand-over", "owner_id": "bob", "previous_owner_id": "alice"}
    assert (recorded.home_id, recorded.home_generation, recorded.attachment_ids, recorded.resolved_by) == (agent.home_id, home_before.generation, [], None)
    assert home.generation == home_before.generation
    async with sf() as session:
        assert len(list(await session.scalars(select(SpaceEventRow).where(SpaceEventRow.space_id == agent.home_id)))) == events
        assert [held.subject_id for held in await session.scalars(select(SpaceGrantRow).where(SpaceGrantRow.space_id == agent.home_id))] == [agent.principal.subject_id]
    assert (await agents.get(actor=BOB, instance_id=agent.id)).access == "owner"
    assert (await agents.get(actor=ALICE, instance_id=agent.id)).access == "shared"
    with pytest.raises(NotOwner):
        await agents.rename(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, name="Mine")
    [listed] = await InstanceLifecycle(agents).status(actor=BOB, instance_id=agent.id)
    assert (listed["action"], listed["complete"], listed["abandoned"], listed["retry"]) == ("hand-over", True, False, None)


@pytest.mark.asyncio
async def test_a_hand_over_stops_no_reply_and_the_giver_keeps_their_conversations(instances):
    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    people(agents)
    agent = await create(agents, shared_with=BOB)
    conversations = {person: await authority.create(actor=person, instance_id=agent.id) for person in (ALICE, BOB)}
    running = [await authority.execution(actor=person, thread_id=chat["thread_id"]) for person, chat in conversations.items()]
    await hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="carol")
    for reply in running:
        await reply.validate()
    assert await authority.allowed(actor=ALICE, thread_id=conversations[ALICE]["thread_id"])


@pytest.mark.asyncio
async def test_a_receiver_without_room_is_refused_by_name_and_nothing_changes(instances, room):
    """Every synth a person owns that is not deleted counts, one still being set up too."""
    agents, _files, sf, _catalog = instances
    agent = await create(agents)
    await create(agents, actor=BOB)
    unfinished = await pending_creation(agents, with_home=True, actor=BOB)
    room["per_user"] = 2
    with pytest.raises(SynthOwnerLimit) as refused:
        await hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="bob")
    assert (refused.value.status, refused.value.extra) == (409, {"per_user": 2, "mine": 2, "user_id": "bob"})
    assert refused.value.detail == "bob already owns as many synths as one person can own here (2), so they cannot receive another."
    row, rows, operations, _home = await stored(sf, agent)
    assert (row.owner_id, rows, operations) == ("alice", {}, [])
    await make(sf, unfinished, status="deleted")
    await hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="bob")


@pytest.mark.asyncio
async def test_a_receiver_is_a_current_person_other_than_the_owner(instances):
    agents, _files, sf, _catalog = instances
    people(agents, off={"carol"})
    agent = await create(agents)
    for owner_id in ("carol", "nobody", "not a person"):
        with pytest.raises(PersonUnavailable) as refused:
            await hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id=owner_id)
        assert refused.value.extra == {"user_id": owner_id}
    with pytest.raises(IsOwner) as refused:
        await hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="alice")
    assert refused.value.extra == {"user_id": "alice"}
    assert (await stored(sf, agent))[0].owner_id == "alice"


@pytest.mark.asyncio
async def test_a_shared_synth_with_nobody_on_its_list_is_handed_over_like_any_other(instances):
    agents, _files, sf, _catalog = instances
    agent = await create(agents)
    await share(agents, agent, BOB)
    async with sf() as session, session.begin():
        await session.delete(await session.get(AgentInstanceGrantRow, (agent.id, "bob")))
    given = await hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="bob")
    assert (given.owner_id, given.sharing) == ("bob", "shared")


@pytest.mark.asyncio
async def test_a_private_synth_is_not_handed_over_and_only_its_owner_is_told_why(instances, monkeypatch):
    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    await make(sf, agent, sharing="private")
    with pytest.raises(SynthPrivate):
        await hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="bob")
    body = {"operation_id": operation(), "owner_id": "bob"}
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:
        answer = await client.post(f"/api/agent-instances/{agent.id}/owner", json=body)
        assert (answer.status_code, answer.json()) == (409, {"detail": "A private synth cannot be shared or handed to another person.", "reason": "synth-private"})
    async with client_for(agents, authority, sf, monkeypatch, BOB) as client:
        answer, unknown = [await client.post(f"/api/agent-instances/{identifier}/owner", json=body) for identifier in (agent.id, "f" * 32)]
        assert (answer.status_code, answer.content) == (unknown.status_code, unknown.content) == (404, b'{"detail":"This synth is not available.","reason":"unavailable"}')
    row, rows, operations, _home = await stored(sf, agent)
    assert (row.owner_id, row.sharing, rows, operations) == ("alice", "private", {}, [])


@pytest.mark.asyncio
async def test_a_hand_over_sent_again_by_the_giver_answers_the_synth_as_they_now_see_it(instances, monkeypatch):
    agents, authority, sf, lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    people(agents)
    agent = await create(agents)
    body = {"operation_id": operation(), "owner_id": "bob"}
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:
        path = f"/api/agent-instances/{agent.id}/owner"
        first = await client.post(path, json=body)
        assert first.status_code == 200 and (first.json()["owner_id"], first.json()["access"]) == ("bob", "shared"), first.text
        again = await client.post(path, json=body)
        assert (again.status_code, again.json()) == (200, first.json())
        assert (await client.post(path, json={**body, "owner_id": "carol"})).status_code == 409
        other = await client.post(path, json={**body, "operation_id": operation()})
        assert (other.status_code, other.json()["reason"]) == (403, "not-owner")
        [recorded] = (await stored(sf, agent))[2]
        assert recorded.operation_id == body["operation_id"]
        async with sf() as session, session.begin():
            await session.delete(await session.get(AgentInstanceGrantRow, (agent.id, "alice")))
        assert (await client.post(path, json=body)).json()["reason"] == "unavailable"
    with pytest.raises(NotOwner):
        # Somebody else's operation id is no retry of theirs.
        await share(agents, agent, CAROL)
        await hand_over(agents, actor=CAROL, instance_id=agent.id, operation_id=body["operation_id"], owner_id="bob")
    key = operation()
    await lifecycle.change(actor=BOB, instance_id=agent.id, expected_generation=agent.generation, operation_id=key, action="suspend")
    with pytest.raises(AgentConflict):
        await hand_over(agents, actor=BOB, instance_id=agent.id, operation_id=key, owner_id="carol")


@pytest.mark.asyncio
async def test_a_synth_that_is_not_the_callers_to_give_is_refused_in_that_order(instances):
    agents, _authority, sf, _lifecycle, attachments, provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents, shared_with=BOB)
    give = dict(instance_id=agent.id, owner_id="alice")
    with pytest.raises(NotOwner) as refused:
        await hand_over(agents, actor=BOB, operation_id=operation(), **give)
    assert (refused.value.status, refused.value.extra) == (403, {"owner_id": "alice"})
    pending = await pending_creation(agents)
    await share(agents, pending, BOB)
    for person in (ALICE, BOB):
        with pytest.raises(AgentDenied):
            await hand_over(agents, actor=person, instance_id=pending.id, operation_id=operation(), owner_id="alice")
    home = await agents.files.registry.get(actor=agent.principal, space_id=agent.home_id)
    await attachments.attach(actor=agent.principal, incarnation=operation(), resources=[ResourceMount(home.id, home.generation, "home", writable=True)])
    provider.uncertain, key = True, operation()
    await InstanceLifecycle(agents).change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=key, action="suspend")
    with pytest.raises(LifecyclePending) as refused:
        await hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="bob")
    assert refused.value.extra == {"operation_id": key}
    await no_owner(sf, agent)
    with pytest.raises(Ownerless):
        await hand_over(agents, actor=BOB, operation_id=operation(), **give)
    with pytest.raises(AgentDenied):
        await hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="bob")


@pytest.mark.asyncio
async def test_a_running_reply_reads_the_owner_again_after_a_hand_over(instances):
    """A reply's own copy of the synth predates the hand-over; the owner it reads now is the new one."""
    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    people(agents)
    agent = await create(agents)
    chat = await authority.create(actor=ALICE, instance_id=agent.id)
    reply = await authority.execution(actor=ALICE, thread_id=chat["thread_id"])
    assert reply.owner_loop is asyncio.get_running_loop()
    assert await asyncio.to_thread(reply.owner_now_sync) == "alice"
    await hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="bob")
    assert reply.instance.owner_id == "alice" and await asyncio.to_thread(reply.owner_now_sync) == "bob"
    with pytest.raises(AgentDenied):
        reply.owner_now_sync()


@pytest.mark.asyncio
async def test_hand_overs_beside_a_running_reply_never_wait_for_each_other_in_a_circle(instances):
    """A reply checks the Home's row and then the synth's; a hand-over takes them in the same order."""
    from sqlalchemy.exc import DBAPIError

    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    if sf.kw["bind"].dialect.name != "postgresql":
        pytest.skip("SQLite has one writer at a time")
    people(agents)
    agent = await create(agents, shared_with=CAROL)
    chat = await authority.create(actor=CAROL, instance_id=agent.id)
    reply = await authority.execution(actor=CAROL, thread_id=chat["thread_id"])
    stop, failures, checked = asyncio.Event(), [], [0]

    async def running():
        while not stop.is_set():
            try:
                await reply.validate()
                checked[0] += 1
            except DBAPIError as exc:
                failures.append(repr(exc.orig)[:120])

    replies = [asyncio.create_task(running()) for _ in range(2)]
    owner, other = ALICE, BOB
    try:
        for _ in range(20):
            try:
                await hand_over(agents, actor=owner, instance_id=agent.id, operation_id=operation(), owner_id=other.subject_id)
                owner, other = other, owner
            except DBAPIError as exc:
                failures.append(repr(exc.orig)[:120])
    finally:
        stop.set()
        await asyncio.wait_for(asyncio.gather(*replies), 30)
    assert failures == [] and checked[0] > 0


@pytest.mark.asyncio
async def test_two_hand_overs_at_once_end_in_one_done_and_one_refused(instances):
    agents, _files, sf, _catalog = instances
    people(agents)
    agent = await create(agents)
    results = await asyncio.gather(
        *(hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id=receiver) for receiver in ("bob", "carol")),
        return_exceptions=True,
    )
    [done] = [result for result in results if not isinstance(result, Exception)]
    [refused] = [result for result in results if isinstance(result, Exception)]
    assert isinstance(refused, NotOwner) and refused.extra == {"owner_id": done.owner_id}
    row, rows, operations, _home = await stored(sf, agent)
    assert row.owner_id == done.owner_id and set(rows) == {"alice"} and len(operations) == 1


async def waits_for(sf, statement, parameters, work):
    """Run the work while another transaction holds what the statement takes; whether it waited, and its outcome."""
    async with sf() as session, session.begin():
        await session.execute(text(statement), parameters)
        task = asyncio.create_task(work())
        waited = False
        for _ in range(100):
            await asyncio.sleep(0.05)
            if task.done():
                break
            async with sf() as observer:
                if await observer.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted AND pid IN (SELECT pid FROM pg_stat_activity WHERE datname = current_database())")):
                    waited = True
                    break
    return waited, await task


@pytest.mark.asyncio
@pytest.mark.parametrize("lock", ["giver", "receiver", "synth"])
async def test_a_hand_over_waits_for_both_people_and_for_the_synth(instances, lock):
    """So that it serializes with their accounts' changes, with their creations and with other owner changes."""
    agents, _files, sf, _catalog = instances
    if sf.kw["bind"].dialect.name != "postgresql":
        pytest.skip("SQLite has one writer")
    agent = await create(agents)
    person = {"giver": "alice", "receiver": "bob"}.get(lock)
    statement, parameters = ("SELECT pg_advisory_xact_lock(hashtext(:key))", {"key": f"agent-personal:{person}"}) if person else ("SELECT id FROM agent_instances WHERE id = :id FOR UPDATE", {"id": agent.id})
    waited, given = await waits_for(sf, statement, parameters, lambda: hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="bob"))
    assert waited and given.owner_id == "bob"


@pytest.mark.asyncio
async def test_two_hand_overs_to_a_person_with_room_for_one_give_them_one(instances, room):
    agents, _files, sf, _catalog = instances
    first, second = await create(agents), await create(agents)
    room["per_user"] = 1
    results = await asyncio.gather(*(hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="bob") for agent in (first, second)), return_exceptions=True)
    assert sorted(type(result).__name__ for result in results) == ["AgentInstance", "SynthOwnerLimit"]


@pytest.mark.asyncio
async def test_resuming_needs_only_the_owner(instances):
    """Who created the synth, and whether their account is on, decide nothing."""
    agents, _authority, sf, lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents, shared_with=BOB)
    paused = await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=operation(), action="suspend")
    await hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="bob")
    with pytest.raises(NotOwner):
        await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=paused["instance"].generation, operation_id=operation(), action="restore")
    people(agents, off={"alice"})
    resumed = await lifecycle.change(actor=BOB, instance_id=agent.id, expected_generation=paused["instance"].generation, operation_id=operation(), action="restore")
    assert resumed["complete"] and resumed["instance"].status == "active"


@pytest.mark.asyncio
@pytest.mark.parametrize("resolve", ["resume", "abandon"])
async def test_the_owner_finishes_or_gives_up_an_operation_another_person_began(instances, resolve):
    """As the upgrade leaves one: begun by a person who managed the synth, under the Home's next generation."""
    agents, _authority, sf, lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent, key = await create(agents, shared_with=BOB), operation()
    async with sf() as session, session.begin():
        home, row = await session.get(SpaceRow, agent.home_id), await session.get(AgentInstanceRow, agent.id)
        home.generation += 1
        session.add(
            AgentLifecycleRow(
                instance_id=agent.id,
                operation_id=key,
                actor_id="bob",
                generation=agent.generation,
                home_generation=home.generation,
                home_id=agent.home_id,
                request={"action": "suspend"},
                attachment_ids=[],
                phase="pending",
                prior_status="active",
            )
        )
        row.status, row.generation = "suspended", agent.generation + 1
    with pytest.raises(NotOwner):
        await lifecycle.change(actor=BOB, instance_id=agent.id, expected_generation=agent.generation, operation_id=key, action="suspend")
    with pytest.raises(NotOwner):
        await lifecycle.abandon(actor=BOB, instance_id=agent.id, expected_generation=agent.generation + 1, operation_id=key)
    if resolve == "resume":
        result = await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=key, action="suspend")
        assert result["complete"] and not result.get("abandoned")
    else:
        result = await lifecycle.abandon(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation + 1, operation_id=key)
        assert result["abandoned"]
    row, _rows, [recorded], _home = await stored(sf, agent)
    assert (row.status, recorded.phase, recorded.actor_id, recorded.resolved_by) == ("suspended", {"resume": "complete", "abandon": "abandoned"}[resolve], "bob", "alice")


@pytest.mark.asyncio
async def test_the_next_owner_saves_a_brief_and_the_synth_keeps_its_configuration_name(instances, monkeypatch):
    """No custom agent of anybody is read or written, and a setting that is not sent keeps its value."""
    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    monkeypatch.setattr("deerflow.persistence.agents.get_agent_store", lambda *args, **kwargs: pytest.fail("A brief is no custom agent"))
    monkeypatch.setattr(agents, "residents", None)
    snapshot = definition(soul="First brief.")
    agent = await create(agents, snapshot=snapshot)
    await hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="bob")
    generation = agent.generation
    async with client_for(agents, authority, sf, monkeypatch, BOB) as client:
        for sent in ({"description": "Reads invoices", "memory_enabled": False}, {"thinking_enabled": True}):
            answer = await client.post(f"/api/agent-instances/{agent.id}/lifecycle", json={"generation": generation, "operation_id": operation(), "action": "adopt", "brief": "Second brief.", "settings": sent})
            assert answer.status_code == 200, answer.text
            generation = answer.json()["instance"]["generation"]
        saved = (await client.get(f"/api/agent-instances/{agent.id}/definition")).json()
    assert (saved["brief"], saved["settings"]["description"], saved["settings"]["memory_enabled"], saved["settings"]["thinking_enabled"], saved["settings"]["skills"]) == ("Second brief.", "Reads invoices", False, True, [])
    revision = await agents.definition(actor=BOB, instance_id=agent.id)
    assert (revision.owner_id, revision.config["name"]) == ("bob", snapshot.config["name"])
    assert revision.config["mcp_plugins"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"action": "adopt"},
        {"action": "adopt", "brief": "Help."},
        {"action": "adopt", "settings": {}},
        {"action": "adopt", "brief": "x" * 65537, "settings": {}},
        {"action": "adopt", "brief": "Help.", "settings": {"name": "other"}},
        {"action": "adopt", "brief": "Help.", "settings": {"mcp_plugins": []}},
        {"action": "adopt", "brief": "Help.", "settings": {"github": None}},
        {"action": "adopt", "brief": "Help.", "settings": {"reasoning_effort": "extreme"}},
        {"action": "adopt", "brief": "Help.", "settings": {}, "definition_name": "analyst"},
        {"action": "suspend", "brief": "Help."},
        {"action": "suspend", "settings": {}},
        {"action": "hand-over"},
        {"action": "assign-owner"},
    ],
)
async def test_a_lifecycle_request_that_does_not_fit_its_action_is_refused_whole(instances, monkeypatch, body):
    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:
        answer = await client.post(f"/api/agent-instances/{agent.id}/lifecycle", json={"generation": agent.generation, "operation_id": operation(), **body})
    assert answer.status_code == 422
    row, _rows, operations, _home = await stored(sf, agent)
    assert (row.status, row.generation, operations) == ("active", agent.generation, [])


@pytest.mark.asyncio
async def test_everyone_with_access_reads_the_brief(instances, monkeypatch):
    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents, shared_with=BOB, snapshot=definition(soul="Keep prices to yourself."))
    for ownerless in (False, True):
        for person in (ALICE, BOB) if not ownerless else (BOB,):
            async with client_for(agents, authority, sf, monkeypatch, person) as client:
                answer = await client.get(f"/api/agent-instances/{agent.id}/definition")
            assert answer.status_code == 200 and (answer.json()["brief"], answer.json()["revision"]) == ("Keep prices to yourself.", agent.definition_revision)
            assert set(answer.json()) == {"revision", "brief", "settings"}
        await no_owner(sf, agent)
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:
        assert (await client.get(f"/api/agent-instances/{agent.id}/definition")).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("sharing", ["private", "shared"])
async def test_nothing_the_owner_does_to_a_synth_changes_whether_it_is_private(instances, monkeypatch, sharing):
    agents, authority, sf, lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    await make(sf, agent, sharing=sharing)
    other = "shared" if sharing == "private" else "private"
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:
        path = f"/api/agent-instances/{agent.id}"
        for body in ({"generation": agent.generation, "name": "Renamed", "sharing": other}, {"generation": agent.generation, "sharing": other}):
            assert (await client.patch(path, json=body)).status_code == 422
        renamed = await client.patch(path, json={"generation": agent.generation, "name": "Renamed"})
        assert renamed.status_code == 200 and renamed.json()["sharing"] == sharing
        generation = renamed.json()["generation"]
        for change in ({"action": "suspend"}, {"action": "restore"}, {"action": "adopt", "brief": "Help.", "settings": {}}):
            changed = await client.post(path + "/lifecycle", json={"operation_id": operation(), "generation": generation, **change})
            assert changed.status_code == 200, changed.text
            generation = changed.json()["instance"]["generation"]
            assert (await stored(sf, agent))[0].sharing == changed.json()["instance"]["sharing"] == sharing


@pytest.mark.asyncio
async def test_a_hand_over_is_no_proof_that_an_attempt_was_contained(execution):
    """It is recorded beside the operations that stop the synth's work, and stops none."""
    service, admitted, row, sf = execution
    attempt = await service.reserve(execution=admitted, work_id=row["id"], request=activation(admitted, row))
    current = await service.work.get(actor=ALICE, instance_id=admitted.instance.id, work_id=row["id"])
    key = operation()
    await hand_over(service.agents, actor=ALICE, instance_id=admitted.instance.id, operation_id=key, owner_id="bob")
    await in_hand_of(sf, row, BOB)
    recover = command(current, "reconcile_attempt", attempt_id=attempt.attempt_id, containment_operation_id=key, note="Contained by the hand-over")
    with pytest.raises(AgentConflict, match="contained"):
        await service.work.command(actor=BOB, instance_id=admitted.instance.id, work_id=row["id"], request=recover)
