"""Who reads a task, and in whose hands it is, for every way its people and its switch can be."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, operation
from sqlalchemy import select
from test_agent_instances import create, set_access
from test_agent_instances import instances as instances

from deerflow.agent_instances import task_access
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef

pytestmark = pytest.mark.asyncio
# Toni owns the synth, ana and bo use it, casey does not.
PEOPLE = ("toni", "ana", "bo", "casey")
NOW = datetime(2030, 1, 1, tzinfo=UTC)


@pytest_asyncio.fixture
async def case(instances):
    agents, _files, sf, _catalog = instances
    agent = await create(agents, name="Analyst")
    for person in ("ana", "bo"):
        await set_access(sf, agent.id, PrincipalRef("human", person), "shared")
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, agent.id)).owner_id = "toni"
        session.add_all([UserRow(id=person, email=f"{person}@example.com", password_hash="x", system_role="user") for person in PEOPLE])

    async def add(session, creator="ana", *, instance=agent, **values):
        fields = {"objective": "Compare", "success_criteria": "", "priority": "normal", "assignment_revision": 1, "revision": 1, "status": "open", "review_required": False, "review_state": "none"}
        row = AgentWorkRow(id=operation(), instance_id=instance.id, creator_id=creator, definition_revision=instance.definition_revision, **fields | values)
        session.add(row)
        await session.flush()
        return row.id

    async def task(**values):
        async with sf() as session, session.begin():
            return await add(session, **values)

    async def timed(**values):
        """A task that comes again, and what was made for one of its times."""
        task_id, time_id = operation(), operation()
        async with sf() as session, session.begin():
            session.add(ScheduledTaskRow(id=task_id, user_id="toni", thread_id=None, context_mode="agent_work", title="Report", prompt="Write", schedule_type="cron", schedule_spec={}, timezone="UTC", status="enabled"))
            await session.flush()
            session.add(ScheduledTaskDetailsRow(task_id=task_id, instance_id=agent.id, own_name=False, sources=[], given_at=NOW, results_from=NOW, **values))
            session.add(ScheduledTaskRunRow(id=time_id, task_id=task_id, thread_id="", scheduled_for=NOW, trigger="schedule", status="success"))
            work_id = await add(session, "toni")
            session.add(ScheduledTaskPieceRow(occurrence_id=time_id, task_id=task_id, work_id=work_id, repeats=True, due_at=NOW, starts=0, skipped=0))
        return task_id, work_id

    async def write(change):
        async with sf() as session, session.begin():
            await change(session)

    async def readers(work_id):
        """Asked one by one and in a list, which have to say the same."""
        found = set()
        async with sf() as session:
            for person in PEOPLE:
                one = await task_access.may_read(session, work_id, person)
                query = select(AgentWorkRow.id).join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id).where(AgentWorkRow.id == work_id, task_access.reads(person))
                assert (await session.scalar(query) is not None) is one
                found |= {person} if one else set()
        return found

    async def standing(work_id):
        async with sf() as session:
            return await task_access.standing(session, work_id)

    return SimpleNamespace(agents=agents, sf=sf, agent=agent, task=task, timed=timed, write=write, readers=readers, standing=standing)


async def _off(session, person):
    session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=person, disabled_at=NOW))


async def _gone(session, person):
    (await session.get(UserRow, person)).released_at = NOW


async def test_a_task_is_read_by_whoever_gave_it_and_an_open_one_by_everyone(case):
    closed, open_, unset = await case.task(open_to_everyone=False), await case.task(open_to_everyone=True), await case.task()
    assert await case.readers(closed) == {"ana"}
    assert await case.readers(open_) == {"toni", "ana", "bo"}
    # On a shared synth nothing is as good as closed.
    assert await case.readers(unset) == {"ana"}
    async with case.sf() as session:
        assert not await task_access.may_read(session, operation(), "ana")


async def test_what_the_synth_made_itself_goes_back_to_a_person(case):
    synth = f"agent:{case.agent.id}"
    assert await case.readers(await case.task(creator=synth, giver_id="ana", open_to_everyone=False)) == {"ana"}
    assert await case.readers(await case.task(creator=synth, open_to_everyone=False)) == {"toni"}


@pytest.mark.parametrize("leave", [_off, _gone])
async def test_the_owner_stands_in_for_whoever_left(case, leave):
    closed = await case.task(open_to_everyone=False)
    await case.write(lambda session: leave(session, "ana"))
    # Whether the reader's own account is on is asked before the rule.
    assert await case.readers(closed) - {"ana"} == {"toni"}
    held = await case.standing(closed)
    assert (held.giver_id, held.holder_id, held.why) == ("ana", "toni", {_off: "account-off", _gone: "account-deleted"}[leave])


@pytest.mark.parametrize("issuer", ["https://login.example.com/", None])
async def test_a_provider_account_is_off_by_its_subject(case, issuer):
    async def away(session):
        row = await session.get(UserRow, "ana")
        row.password_hash, row.oauth_provider, row.oauth_id, row.oauth_issuer = None, "company", "sub-1", issuer
        session.add(DisabledIdentityRow(issuer="https://login.example.com", subject="sub-1", disabled_at=NOW))

    closed = await case.task(open_to_everyone=False)
    await case.write(away)
    assert "toni" in await case.readers(closed)


async def test_an_account_that_somebody_else_has_at_another_provider_is_not_off(case):
    async def another(session):
        row = await session.get(UserRow, "ana")
        row.password_hash, row.oauth_provider, row.oauth_id, row.oauth_issuer = None, "company", "sub-1", "https://login.example.com"
        session.add(DisabledIdentityRow(issuer="https://other.example.com", subject="sub-1", disabled_at=NOW))
        session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="sub-1", disabled_at=NOW))

    closed = await case.task(open_to_everyone=False)
    await case.write(another)
    assert await case.readers(closed) == {"ana"}


async def test_nobody_stands_in_when_only_the_access_was_taken(case):
    closed, open_ = await case.task(open_to_everyone=False), await case.task(open_to_everyone=True)
    ana = PrincipalRef("human", "ana")
    await set_access(case.sf, case.agent.id, ana, None)
    assert await case.readers(closed) == set()
    assert await case.readers(open_) == {"toni", "bo"}
    held = await case.standing(closed)
    assert (held.giver_id, held.holder_id, held.why) == ("ana", None, None)
    await set_access(case.sf, case.agent.id, ana, "shared")
    assert await case.readers(closed) == {"ana"}


async def test_without_an_owner_nobody_stands_in(case):
    closed = await case.task(open_to_everyone=False)

    async def change(session):
        await _gone(session, "ana")
        row = await session.get(AgentInstanceRow, case.agent.id)
        row.owner_id, row.previous_owner_id, row.ownerless_since, row.ownerless_reason = None, "toni", NOW, "account-off"

    await case.write(change)
    assert await case.readers(closed) - {"ana"} == set()
    assert (await case.standing(closed)).holder_id is None


async def test_another_owner_gets_a_scheduled_task_and_no_other(case):
    mine = await case.task(creator="toni", open_to_everyone=False)
    (closed, piece), (open_, open_piece) = await case.timed(open_to_everyone=False), await case.timed(open_to_everyone=True)
    assert await case.readers(piece) == {"toni"} and await case.readers(open_piece) == {"toni", "ana", "bo"}

    bo = PrincipalRef("human", "bo")
    await set_access(case.sf, case.agent.id, bo, "owner")
    await set_access(case.sf, case.agent.id, PrincipalRef("human", "toni"), "shared")
    assert await case.readers(piece) == {"bo"} and await case.readers(open_piece) == {"toni", "ana", "bo"}
    assert await case.readers(mine) == {"toni"}
    held = await case.standing(piece)
    assert (held.giver_id, held.holder_id, held.why, held.open, held.task_id) == ("bo", "bo", "giver", False, closed)
    async with case.sf() as session:
        assert [person for person in PEOPLE if await task_access.may_read_task(session, closed, person)] == ["bo"]
        assert [person for person in PEOPLE if await task_access.may_read_task(session, open_, person)] == ["toni", "ana", "bo"]


async def test_a_private_synth_has_no_switch_and_only_its_owner(case):
    private = await create(case.agents, name="Notes", sharing="private")
    held = await case.standing(await case.task(creator="somebody before", instance=private))
    assert (held.open, held.giver_id, held.holder_id, held.why) == (None, ALICE.subject_id, ALICE.subject_id, "giver")


async def test_a_synth_that_was_deleted_shows_nobody_anything(case):
    open_ = await case.task(open_to_everyone=True)

    async def change(session):
        (await session.get(AgentInstanceRow, case.agent.id)).status = "deleted"

    await case.write(change)
    assert await case.readers(open_) == set()


async def test_where_nobody_signs_in_the_one_person_has_no_account_and_keeps_their_tasks(case):
    closed = await case.task(creator="default", open_to_everyone=False)
    await set_access(case.sf, case.agent.id, PrincipalRef("human", "default"), "shared")
    assert await case.readers(closed) == set()
    assert (await case.standing(closed)).holder_id == "default"


async def test_a_group_hears_only_of_an_open_task_and_nobody_of_one_they_do_not_read(case):
    closed, open_ = await case.task(open_to_everyone=False), await case.task(open_to_everyone=True)
    private = await case.task(creator="alice", instance=await create(case.agents, name="Notes", sharing="private"))
    async with case.sf() as session, session.begin():
        await session.run_sync(lambda sync: AgentWorkAttemptRow.__table__.create(sync.connection(), checkfirst=True))
        session.add(
            AgentWorkAttemptRow(
                id=operation(),
                work_id=closed,
                thread_id="a-thread",
                run_id="a-run",
                activation_id=operation(),
                assignment_revision=1,
                instance_generation=1,
                definition_revision=case.agent.definition_revision,
                requester_id="ana",
                status="succeeded",
                request={},
                created_at=NOW,
            )
        )

    async def told(person, **which):
        async with case.sf() as session:
            return [await task_access.may_be_told(session, person, group=group, **which) for group in (False, True)]

    assert await told("ana", work_id=closed) == [True, False] == await told("ana", run_id="a-run")
    assert await told("toni", work_id=closed) == [False, False] == await told("toni", run_id="a-run")
    assert await told("toni", work_id=open_) == [True, True] == await told("alice", work_id=private)
    # Gone by now, or never a task.
    assert await told("ana", work_id=operation()) == [False, False]
    assert await told("toni", run_id="another-run") == [True, True] == await told("toni")
