"""The functions that decide who uses an agent, who changes it and who reaches its files."""

import re
from pathlib import Path

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import func, select
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_agent_lifecycle import lifecycle_fixture

from deerflow.agent_instances import agent_access
from deerflow.agent_instances.contract import AgentPermission
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.spaces.files import SpaceFileOperationRow
from deerflow.persistence.spaces.model import SpaceGrantRow, SpaceRow
from deerflow.spaces.contract import HostActor, InvalidPrincipal, Permission, PrincipalRef, SpaceNotFound

BACKEND = Path(__file__).resolve().parents[1]
FILE_RIGHTS = (0, 0, 17, 17, 0, 0, 27, 27)


async def _hold(sf, agent, level, *, rights=0):
    async with sf() as session, session.begin():
        for row in (await session.get(AgentInstanceGrantRow, (agent.id, "bob")), await session.get(SpaceGrantRow, (agent.home_id, "human", "bob"))):
            if row is not None:
                await session.delete(row)
        await session.flush()
        if level:
            session.add(AgentInstanceGrantRow(instance_id=agent.id, user_id="bob", permissions=level))
        if rights:
            session.add(SpaceGrantRow(space_id=agent.home_id, principal_kind="human", subject_id="bob", permissions=rights))


@pytest.mark.parametrize("value", [None, 0, 8, -1, True, "7", 1.0])
def test_a_value_that_is_not_a_stored_level_meets_nothing(value):
    assert not any(agent_access.meets(value, level) or agent_access.manages(value, level) or agent_access.permits(value, level) for level in range(1, 8))
    assert agent_access.home_rights(value) == Permission(0)


@pytest.mark.asyncio
async def test_the_sql_and_the_python_decision_agree_for_every_level(instances):
    agents, _files, sf, _catalog = instances
    agent = await create(agents)
    for held in range(8):
        await _hold(sf, agent, held)
        async with sf() as session:
            stored = await agent_access.access(session, agent.id, "bob")
            assert stored == (held or None)
            for level in range(1, 8):
                person = agent_access.people()
                counted = await session.scalar(select(func.count()).where(person.instance_id == agent.id, person.user_id == "bob", agent_access.at_level(person, level)))
                met = held & level == level and held > 0
                assert bool(counted) is agent_access.meets(stored, level) is agent_access.permits(stored, level) is met
                assert await agent_access.access(session, agent.id, "bob", level) == (held if met else None)
                assert (("bob", held) in await agent_access.everyone(session, agent.id, level)) is met


@pytest.mark.asyncio
async def test_only_a_level_that_includes_managing_makes_a_person_one_who_may_change_the_agent(instances):
    agents, _files, sf, _catalog = instances
    agent = await create(agents)
    for held in range(8):
        await _hold(sf, agent, held)
        async with sf() as session, session.begin():
            assert await agent_access.owner(session, agent.id, "bob") == (held if held & 4 else None)
            assert await agent_access.owner(session, agent.id, "bob", agent_access.MANAGE_WORK, lock=True) == (held if held & 6 == 6 else None)
            assert await agent_access.owner(session, "f" * 32, "bob") is None


@pytest.mark.asyncio
async def test_access_rereads_a_row_only_when_asked_for_the_current_one(instances):
    agents, _files, sf, _catalog = instances
    agent = await create(agents)
    await _hold(sf, agent, 7)
    async with sf() as session:
        held_by_session = await session.get(AgentInstanceGrantRow, (agent.id, "bob"))
        await session.commit()
        await _hold(sf, agent, 1)
        assert held_by_session.permissions == 7
        assert await agent_access.access(session, agent.id, "bob") == 7
        assert await agent_access.access(session, agent.id, "bob", fresh=True) == 1


async def _outcome(call):
    try:
        return await call()
    except Exception as exc:
        return type(exc), str(exc)


async def _reaches(files, actor, home_id, permission, generation):
    async def read():
        space = await files.registry.get(actor=actor, space_id=home_id, permission=permission, expected_generation=generation)
        return space.permissions, space.generation, space.status

    async def admit():
        async with files.registry.admitted(actor=actor, requests={home_id: (permission, generation)}) as (_session, rows):
            row, grant = rows[home_id]
            return row.id, grant.principal_kind, grant.subject_id, grant.permissions

    return [await _outcome(read), await _outcome(admit)]


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["active", "archived", "deleted", "stale", "pending-backup"])
async def test_the_host_gives_a_person_what_their_synced_space_grant_gave(instances, state):
    """For every level and right: the same permissions, the same refusal and the same sentence."""
    agents, files, sf, _catalog = instances
    agent = await create(agents)
    async with sf() as session, session.begin():
        home = await session.get(SpaceRow, agent.home_id)
        home.status = state if state in {"archived", "deleted"} else "active"
        generation = home.generation + (1 if state == "stale" else 0)
        if state == "pending-backup":
            session.add(SpaceFileOperationRow(space_id=home.id, operation_id=operation(), actor_kind="human", actor_id="alice", generation=home.generation, phase="pending", request={"action": "backup"}, result=None))
    for level in range(8):
        for permission in (Permission.READ, Permission.WRITE, Permission.EXPORT, Permission.ADMIN, Permission.READ | Permission.EXPORT):
            await _hold(sf, agent, level, rights=FILE_RIGHTS[level])
            before = await _reaches(files, BOB, agent.home_id, permission, generation)
            await _hold(sf, agent, level)
            assert await _reaches(files, agent_access.area(agent, BOB), agent.home_id, permission, generation) == before


@pytest.mark.asyncio
async def test_the_host_reaches_only_the_home_it_was_made_for(instances):
    agents, files, sf, _catalog = instances
    agent, other = await create(agents), await create(agents)
    await _hold(sf, agent, 7)
    host = agent_access.area(agent, BOB)
    assert isinstance(host, HostActor) and host.subject == BOB
    assert (await files.registry.get(actor=host, space_id=agent.home_id)).permissions == Permission(27)
    with pytest.raises(SpaceNotFound):
        await files.registry.get(actor=host, space_id=other.home_id)
    with pytest.raises(SpaceNotFound):
        await files.registry.get(actor=agent_access.area(other, BOB), space_id=other.home_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["active", "suspended", "archived"])
async def test_a_paused_or_retired_agents_files_are_read_as_those_of_an_active_one(instances, status):
    agents, files, sf, _catalog = instances
    agent = await create(agents)
    await _hold(sf, agent, 3)
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, agent.id)).status = status
    assert (await files.registry.get(actor=agent_access.area(agent, BOB), space_id=agent.home_id)).permissions == Permission(17)


@pytest.mark.asyncio
async def test_the_host_acts_for_nobody_whose_account_does_not_resolve(instances):
    agents, files, sf, _catalog = instances
    agent = await create(agents)
    stranger = PrincipalRef("human", "departed")
    async with sf() as session, session.begin():
        session.add(AgentInstanceGrantRow(instance_id=agent.id, user_id="departed", permissions=7))
    for call in (
        files.registry.get(actor=agent_access.area(agent, stranger), space_id=agent.home_id),
        files.quota(actor=agent_access.area(agent, stranger), space_id=agent.home_id),
    ):
        with pytest.raises(InvalidPrincipal):
            await call


@pytest.mark.asyncio
async def test_a_level_taken_away_ends_the_hosts_rights_at_the_next_admission(instances):
    agents, _authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    await _hold(sf, agent, 7)
    host = agent_access.area(agent, BOB)
    async with agents.files.registry.admitted(actor=host, requests={agent.home_id: (Permission.ADMIN, None)}):
        pass
    await _hold(sf, agent, int(AgentPermission.USE))
    with pytest.raises(SpaceNotFound):
        async with agents.files.registry.admitted(actor=host, requests={agent.home_id: (Permission.READ, None)}):
            pass


@pytest.mark.asyncio
async def test_the_host_leaves_no_space_grant_behind(instances):
    agents, files, sf, _catalog = instances
    agent = await create(agents)
    await _hold(sf, agent, 7)
    async with files.registry.admitted(actor=agent_access.area(agent, BOB), requests={agent.home_id: (Permission.WRITE, None)}):
        pass
    async with sf() as session:
        assert await session.get(SpaceGrantRow, (agent.home_id, "human", "bob")) is None
        assert await session.get(SpaceGrantRow, (agent.home_id, "human", "alice")) is not None
    assert ALICE.subject_id != BOB.subject_id


# Whoever writes a person's row, and the schema. Every reader goes through the functions.
WRITERS = {
    "packages/harness/deerflow/agent_instances/agent_access.py",
    "packages/harness/deerflow/agent_instances/service.py",
    "packages/harness/deerflow/agent_instances/lifecycle.py",
    "packages/harness/deerflow/persistence/agent_instances/model.py",
    "packages/harness/deerflow/persistence/models/__init__.py",
    "app/gateway/agent_operator_supervision.py",
    "app/gateway/auth/accounts.py",
}


def _sources():
    for root in ("app", "packages/harness/deerflow"):
        for path in sorted((BACKEND / root).rglob("*.py")):
            name = path.relative_to(BACKEND).as_posix()
            if "/migrations/" not in name:
                yield name, path.read_text(encoding="utf-8")


def test_only_the_functions_and_the_writers_of_the_rows_name_the_table():
    assert {name for name, text in _sources() if "AgentInstanceGrantRow" in text} == WRITERS
    # A writer fetches a row only to change or delete it; none reads its level.
    for name in WRITERS:
        text = (BACKEND / name).read_text(encoding="utf-8")
        assert "AgentInstanceGrantRow.permissions" not in text and "AgentInstanceGrantRow.user_id ==" not in text, name


# A level that is tested: one held by a name, an item, an attribute or a call.
HELD = r"(?:permissions?\b|\bheld\b|grant\b|rows\[0\]\[2\]|basis\[0\])(?:\", ?[^()]*\)|[\"')\]])*"
LEVEL = r"(?:\(?(?:int\()?(?:AgentPermission|agent_access|contract)\b|\(?[1-7]\b|\(?(?:int\()?(?:required|needed|permission|expected|level|REVIEW|INSPECT|MANAGE|DELEGATE|USE)\b)"
BIT_TEST = re.compile(rf"{HELD}\s*&\s*{LEVEL}|\w\([^()\n]*\)\s*&\s*[1-7]\b|&\s*\(?(?:int\()?AgentPermission|permissions\.(?:bitwise_and|between)\(|permissions\.op\(\"&\"\)\(|1 <= [\w.]*(?:permissions?|grant) <= 7")
# What is left: rights on a Space, an account's route permissions, and the shape of a level.
NOT_A_LEVEL = {
    "app/gateway/agent_snapshot_source.py": ["permissions & required"],
    "app/gateway/chat_storage.py": ["permissions & required"],
    "app/gateway/native_file_sources.py": ["permissions & required"],
    "app/telegram_bots/agent_list_source.py": ["& AgentPermission"],
    "app/telegram_bots/agent_lists.py": ["1 <= permissions <= 7"],
    "packages/harness/deerflow/agent_instances/agent_access.py": ["held & int(level", "& int(AgentPermission", "permissions.between(", 'permissions.op("&")('],
    "packages/harness/deerflow/agent_instances/agent_files.py": ['permissions.op("&")('],
    "packages/harness/deerflow/agent_instances/service.py": ["1 <= permissions <= 7"],
}


@pytest.mark.parametrize(
    "code",
    [
        "grant.permissions & required != required",
        "view.permissions & needed == needed",
        "view.permissions & (AgentPermission.INSPECT | AgentPermission.MANAGE)",
        "getattr(execution.instance, 'permissions', 0) & AgentPermission.MANAGE",
        'getattr(execution.instance, "permissions", 0) & AgentPermission.MANAGE',
        "permissions & (3 if require_inspect else 1)",
        "recipient_grant & required == required",
        "prompt_permissions(self.source) & 2",
        "rows[0][2] & 6 != 6",
        "basis[0] & 2",
        'data["permissions"] & 6',
        "not permissions & int(AgentPermission.USE)",
        "held & MANAGE == MANAGE",
        "grant.permissions.bitwise_and(int(AgentPermission.USE))",
        'AgentInstanceGrantRow.permissions.op("&")(int(INSPECT)) != 0',
        "AgentInstanceGrantRow.permissions.between(1, 7)",
        "type(permissions) is not int or not 1 <= permissions <= 7",
    ],
)
def test_the_search_for_bit_tests_finds_each_form_they_had(code):
    assert BIT_TEST.search(code)


def test_no_other_module_tests_the_bits_of_a_level():
    found = {}
    for name, text in _sources():
        if name.startswith(("app/telegram_bots/", "app/gateway/", "app/subagent_batches/", "packages/harness/deerflow/agent_instances/")):
            matches = [" ".join(match.group(0).split()) for match in BIT_TEST.finditer(text)]
            if matches:
                found[name] = matches
    assert found == NOT_A_LEVEL
