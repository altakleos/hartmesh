"""The functions that decide who has access to a synth, who owns it and who reaches its files."""

import re
from pathlib import Path

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import func, literal, select
from test_agent_instances import create, set_access
from test_agent_instances import instances as instances
from test_agent_lifecycle import lifecycle_fixture

from deerflow.agent_instances import agent_access
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.spaces.files import SpaceFileOperationRow
from deerflow.persistence.spaces.model import SpaceGrantRow, SpaceRow
from deerflow.spaces.contract import HostActor, InvalidPrincipal, Permission, PrincipalRef, SpaceNotFound

BACKEND = Path(__file__).resolve().parents[1]
# What each relation to a synth lets a person do with its files.
RIGHTS = {"owner": 27, "shared": 17, None: 0}


async def _hold(sf, agent, held):
    await set_access(sf, agent.id, BOB, held)


@pytest.mark.parametrize("value", [None, 0, 1, 7, True, "", "manager", "OWNER", 1.0])
def test_a_value_that_is_neither_relation_is_no_access(value):
    assert not agent_access.meets(value) and not agent_access.manages(value)
    assert not any(agent_access.may_answer(value, purpose) for purpose in ("information", "decision", "review"))
    assert agent_access.home_rights(value) == Permission(0)


def test_a_question_for_information_is_anybodys_with_access_and_the_others_the_owners():
    assert {purpose: [held for held in ("owner", "shared") if agent_access.may_answer(held, purpose)] for purpose in ("information", "decision", "review")} == {
        "information": ["owner", "shared"],
        "decision": ["owner"],
        "review": ["owner"],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["active", "suspended", "provisioning", "deleted"])
async def test_the_sql_and_the_python_decision_agree_for_every_relation(instances, status):
    agents, _files, sf, _catalog = instances
    agent = await create(agents)
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, agent.id)).status = status
    for held in ("owner", "shared", None):
        await _hold(sf, agent, held)
        seen = None if status == "deleted" else held
        async with sf() as session, session.begin():
            assert await agent_access.access(session, agent.id, "bob") == seen
            assert await agent_access.access(session, agent.id, "bob", lock=True) == seen
            assert await agent_access.access(session, agent.id, "bob", deleted=True) == held
            assert await agent_access.owner(session, agent.id, "bob") is (seen == "owner")
            assert await agent_access.owner(session, agent.id, "bob", deleted=True, lock=True) is (held == "owner")
            person = agent_access.people()
            assert await session.scalar(select(person.c.access).where(person.c.instance_id == agent.id, person.c.user_id == "bob")) == held
            assert await session.scalar(select(func.count()).select_from(AgentInstanceRow).where(AgentInstanceRow.id == agent.id, agent_access.has_access("bob"))) == bool(seen)
            assert dict(await agent_access.everyone(session, agent.id)).get("bob") == held
            rights = select(agent_access.file_rights(literal(agent.home_id), literal("bob"), literal(0)))
            assert (await session.scalar(rights) or 0) == RIGHTS[seen]


@pytest.mark.asyncio
async def test_an_owner_has_access_without_a_row_and_no_row_makes_them_shared(instances):
    agents, _files, sf, _catalog = instances
    agent = await create(agents)
    async with sf() as session, session.begin():
        assert await session.get(AgentInstanceGrantRow, (agent.id, "alice")) is None
        assert await agent_access.everyone(session, agent.id) == [("alice", "owner")]
        session.add(AgentInstanceGrantRow(instance_id=agent.id, user_id="alice"))
        await session.flush()
        assert await agent_access.everyone(session, agent.id) == [("alice", "owner")]


@pytest.mark.asyncio
async def test_an_ownerless_synth_is_reached_by_the_people_it_is_shared_with_alone(instances):
    agents, _files, sf, _catalog = instances
    agent = await create(agents, shared_with=BOB)
    async with sf() as session, session.begin():
        row = await session.get(AgentInstanceRow, agent.id)
        row.owner_id, row.previous_owner_id, row.ownerless_since, row.ownerless_reason, row.sharing = None, "alice", row.created_at, "account-off", "shared"
        await session.flush()
        assert await agent_access.everyone(session, agent.id) == [("bob", "shared")]
        assert await agent_access.access(session, agent.id, "alice") is None
        assert await agent_access.access(session, "f" * 32, "bob") is None


@pytest.mark.asyncio
async def test_what_was_shared_with_a_person_leaves_out_their_own_synths(instances):
    agents, _files, sf, _catalog = instances
    agent = await create(agents, shared_with=BOB)
    async with sf() as session, session.begin():
        given = (await session.get(AgentInstanceGrantRow, (agent.id, "bob"))).shared_at
        session.add(AgentInstanceGrantRow(instance_id=agent.id, user_id="alice"))
        await session.flush()
        for person, found in (("bob", [(agent.id, given)]), ("alice", []), ("carol", [])):
            rows = agent_access.shared_with(person)
            assert [tuple(row) for row in await session.execute(select(rows.c.instance_id, rows.c.shared_at))] == found


@pytest.mark.asyncio
async def test_access_is_read_again_each_time_it_is_asked(instances):
    agents, _files, sf, _catalog = instances
    agent = await create(agents)
    await _hold(sf, agent, "owner")
    async with sf() as session:
        await session.get(AgentInstanceRow, agent.id)
        await session.commit()
        await _hold(sf, agent, "shared")
        assert await agent_access.access(session, agent.id, "bob") == "shared"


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
async def test_the_host_gives_a_person_what_a_space_grant_of_the_same_rights_gives(instances, state):
    """For every relation and right: the same permissions, the same refusal and the same sentence."""
    agents, files, sf, _catalog = instances
    agent = await create(agents)
    async with sf() as session, session.begin():
        home = await session.get(SpaceRow, agent.home_id)
        home.status = state if state in {"archived", "deleted"} else "active"
        generation = home.generation + (1 if state == "stale" else 0)
        if state == "pending-backup":
            session.add(SpaceFileOperationRow(space_id=home.id, operation_id=operation(), actor_kind="human", actor_id="alice", generation=home.generation, phase="pending", request={"action": "backup"}, result=None))
    for held, rights in RIGHTS.items():
        for permission in (Permission.READ, Permission.WRITE, Permission.EXPORT, Permission.ADMIN, Permission.READ | Permission.EXPORT):
            async with sf() as session, session.begin():
                if rights:
                    session.add(SpaceGrantRow(space_id=agent.home_id, principal_kind="human", subject_id="bob", permissions=rights))
            # A grant gives a person nothing on a Home; what it gives elsewhere is what the host gives there.
            assert all(outcome[0] is SpaceNotFound for outcome in await _reaches(files, BOB, agent.home_id, permission, generation))
            lookup, files.home_lookup = files.home_lookup, None
            stored = await _reaches(files, BOB, agent.home_id, permission, generation)
            files.home_lookup = lookup
            async with sf() as session, session.begin():
                row = await session.get(SpaceGrantRow, (agent.home_id, "human", "bob"))
                if row is not None:
                    await session.delete(row)
            await _hold(sf, agent, held)
            assert await _reaches(files, agent_access.area(agent, BOB), agent.home_id, permission, generation) == stored
            await _hold(sf, agent, None)


@pytest.mark.asyncio
async def test_the_host_reaches_only_the_home_it_was_made_for(instances):
    agents, files, sf, _catalog = instances
    agent, other = await create(agents), await create(agents)
    await _hold(sf, agent, "owner")
    host = agent_access.area(agent, BOB)
    assert isinstance(host, HostActor) and host.subject == BOB
    assert (await files.registry.get(actor=host, space_id=agent.home_id)).permissions == Permission(27)
    with pytest.raises(SpaceNotFound):
        await files.registry.get(actor=host, space_id=other.home_id)
    with pytest.raises(SpaceNotFound):
        await files.registry.get(actor=agent_access.area(other, BOB), space_id=other.home_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["active", "suspended"])
async def test_a_paused_synths_files_are_read_as_those_of_an_active_one(instances, status):
    agents, files, sf, _catalog = instances
    agent = await create(agents, shared_with=BOB)
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, agent.id)).status = status
    assert (await files.registry.get(actor=agent_access.area(agent, BOB), space_id=agent.home_id)).permissions == Permission(17)


@pytest.mark.asyncio
async def test_a_deleted_synths_files_are_reached_by_nobody(instances):
    agents, files, sf, _catalog = instances
    agent = await create(agents, shared_with=BOB)
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, agent.id)).status = "deleted"
    for person in (ALICE, BOB):
        with pytest.raises(SpaceNotFound):
            await files.registry.get(actor=agent_access.area(agent, person), space_id=agent.home_id)


@pytest.mark.asyncio
async def test_the_host_acts_for_nobody_whose_account_does_not_resolve(instances):
    agents, files, sf, _catalog = instances
    agent = await create(agents)
    stranger = PrincipalRef("human", "departed")
    async with sf() as session, session.begin():
        session.add(AgentInstanceGrantRow(instance_id=agent.id, user_id="departed"))
    for call in (
        files.registry.get(actor=agent_access.area(agent, stranger), space_id=agent.home_id),
        files.quota(actor=agent_access.area(agent, stranger), space_id=agent.home_id),
    ):
        with pytest.raises(InvalidPrincipal):
            await call


@pytest.mark.asyncio
async def test_access_taken_away_ends_the_hosts_rights_at_the_next_admission(instances):
    agents, _authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    await _hold(sf, agent, "owner")
    host = agent_access.area(agent, BOB)
    async with agents.files.registry.admitted(actor=host, requests={agent.home_id: (Permission.ADMIN, None)}):
        pass
    await _hold(sf, agent, None)
    with pytest.raises(SpaceNotFound):
        async with agents.files.registry.admitted(actor=host, requests={agent.home_id: (Permission.READ, None)}):
            pass


@pytest.mark.asyncio
async def test_the_host_leaves_no_space_grant_behind(instances):
    agents, files, sf, _catalog = instances
    agent = await create(agents)
    await _hold(sf, agent, "owner")
    async with files.registry.admitted(actor=agent_access.area(agent, BOB), requests={agent.home_id: (Permission.WRITE, None)}):
        pass
    async with sf() as session:
        assert [row.principal_kind for row in await session.scalars(select(SpaceGrantRow).where(SpaceGrantRow.space_id == agent.home_id))] == ["nonhuman"]


# Whoever writes a person's row, counts the rows for the operator, and the schema.
# Every reader for a person goes through the functions.
WRITERS = {
    "packages/harness/deerflow/agent_instances/agent_access.py",
    "packages/harness/deerflow/agent_instances/service.py",
    "packages/harness/deerflow/agent_instances/ownership.py",
    "packages/harness/deerflow/agent_instances/sharing.py",
    "packages/harness/deerflow/persistence/agent_instances/model.py",
    "packages/harness/deerflow/persistence/models/__init__.py",
    "app/gateway/agent_operator_services.py",
    # Ends every row of a synth that goes with its owner's account.
    "app/gateway/account_data/delete.py",
    # The changes of owner, and what an administrator counts and a person has not seen.
    "packages/harness/deerflow/agent_instances/ownership.py",
    "packages/harness/deerflow/agent_instances/company.py",
    # Which synths nobody but a deleted person uses.
    "app/gateway/account_data/selection.py",
}


def _sources():
    for root in ("app", "packages/harness/deerflow"):
        for path in sorted((BACKEND / root).rglob("*.py")):
            name = path.relative_to(BACKEND).as_posix()
            if "/migrations/" not in name:
                yield name, path.read_text(encoding="utf-8")


def test_only_the_functions_and_the_writers_of_the_rows_name_the_table():
    assert {name for name, text in _sources() if "AgentInstanceGrantRow" in text} == WRITERS
    # None asks whether one person has a row. A released seat ends every row of its person.
    for name in WRITERS - {"packages/harness/deerflow/agent_instances/agent_access.py", "packages/harness/deerflow/agent_instances/ownership.py"}:
        text = (BACKEND / name).read_text(encoding="utf-8")
        assert "AgentInstanceGrantRow.user_id ==" not in text, name


OLD = re.compile(r"AgentPermission|ALL_AGENT_PERMISSIONS|ProtectedContext|protected_context|supervisor_id|\b(?:held|grant\.permissions)\s*&\s*[1-7]\b")


@pytest.mark.parametrize("code", ["AgentPermission.USE", "held & 4", "grant.permissions & 2", "row.supervisor_id", "AgentProtectedContextRow"])
def test_the_search_for_the_old_fields_finds_each_form(code):
    assert OLD.search(code)


def test_no_module_reads_a_level_a_supervisor_or_a_protected_context():
    assert {name: found for name, text in _sources() if (found := OLD.findall(text))} == {}
