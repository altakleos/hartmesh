"""Tasks after a synth is handed over, loses its owner or is put away.

The next owner decides about each one; until then none of them starts. What is
already at work is not touched.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import select, text
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_synth_account_commands import world as bare_world  # noqa: F401 (fixture)
from test_synth_worker import CUTS, SYNTH_CONTEXT_MODE, WEEKLY, Killed, _no_room
from test_synth_worker import company as company
from test_timed_piece_ends import RESULT
from test_timed_piece_ends import works as works
from test_work_execution import execution as execution

from app.gateway import services
from app.gateway.account_export import AccountExportService
from app.gateway.auth.accounts import AccountsCommand
from deerflow.agent_instances import company as administration
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import ResidentBusy
from deerflow.agent_instances.ownership import forget, hand_over
from deerflow.agent_instances.work import AgentWork
from deerflow.agent_instances.work_execution import WorkExecution
from deerflow.persistence.agent_instances.model import AgentInstanceRow, AgentMemoryMarkRow, AgentMemoryRow, SynthLibraryEntryRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow
from deerflow.persistence.memory_clearings import MemoryClearingRow
from deerflow.persistence.memory_items import MemoryItemRow
from deerflow.persistence.scheduled_task_details import NewTaskDetails, ScheduledTaskDetailsRepository
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskActRow, ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_details.sql import keep_act
from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import ALL_CONTEXT_MODES, ScheduledTaskRow
from deerflow.persistence.scheduled_tasks.sql import hold_active_tasks
from deerflow.persistence.service_connections.model import SynthConnectionGrantRow
from deerflow.spaces.contract import PrincipalRef

pytestmark = pytest.mark.asyncio
FILE = {"kind": "space_file", "space_id": "a" * 32, "path": "library/figures.csv"}
TABLES = (ScheduledTaskRow, ScheduledTaskRunRow, ScheduledTaskDetailsRow, ScheduledTaskPieceRow, ScheduledTaskActRow)


async def give_to(company, synth, owner, *, by=ALICE):
    await hand_over(company.service.agents, actor=by, instance_id=synth.id, operation_id=operation(), owner_id=owner)


async def shared(company):
    return await create(company.service.agents, name="Reporter", shared_with=BOB)


async def press(company, task_id="weekly"):
    """Start it by hand, as the scheduler takes it; its next date is still to come."""
    await company.write(ScheduledTaskRow, ScheduledTaskRow.id == task_id, next_run_at=datetime.now(UTC) + timedelta(days=1))
    await company.scheduler.dispatch_task(await company.tasks.get(task_id, user_id="alice", kinds=ALL_CONTEXT_MODES), now=datetime.now(UTC), trigger="manual")


async def state(company, task_id="weekly"):
    task, details = await company.task(task_id), await company.details.get(task_id)
    return task.user_id, task.status, details["off_reason"], details["previous_owner"]


async def turn_off(sf, person, *, now):
    """What turning an account off does to its tasks."""
    async with sf() as session, session.begin():
        if session.get_bind().dialect.name == "sqlite":
            await session.execute(text("BEGIN IMMEDIATE"))
        await hold_active_tasks(session, [person], now=now)


# ── A new owner ───────────────────────────────────────────────────────────


async def test_every_task_goes_over_and_is_off_until_the_new_owner_resumes_it(company):
    reporter = await shared(company)
    await company.give(instance=reporter)
    for task_id, status in {"paused": "paused", "done": "completed", "withdrawn": "cancelled"}.items():
        await company.give(task_id, instance=reporter)
        await company.write(ScheduledTaskRow, ScheduledTaskRow.id == task_id, status=status)
    await company.give("another synth's")
    await company.give("a chat", context_mode="fresh_thread_per_run")
    before = await company.details.get("weekly")

    await give_to(company, reporter, "bob")

    assert await state(company) == await state(company, "paused") == ("bob", "paused", "new_owner", "alice")
    assert await state(company, "done") == ("bob", "completed", None, "alice")
    assert await state(company, "withdrawn") == ("bob", "cancelled", None, "alice")
    assert await state(company, "another synth's") == ("alice", "enabled", None, None)
    assert ((await company.task("a chat")).user_id, (await company.task("a chat")).status) == ("alice", "enabled")
    now = await company.details.get("weekly")
    assert (now["given_by"], now["given_at"], now["revision"]) == ("alice", before["given_at"], before["revision"])
    assert now["results_from"] == now["off_at"] > before["results_from"]
    assert (await company.task()).next_run_at is None
    await company.poll(2)
    assert await company.history() == []


async def test_a_second_new_owner_reads_who_gave_it_to_them(company):
    reporter = await shared(company)
    await company.give(instance=reporter)
    await give_to(company, reporter, "bob")
    await give_to(company, reporter, "alice", by=BOB)
    assert await state(company) == ("alice", "paused", "new_owner", "bob")


@pytest.mark.parametrize("trigger", ["its time", "by hand"])
async def test_a_queued_time_never_starts_afterwards(company, monkeypatch, trigger):
    reporter = await shared(company)
    await company.give(instance=reporter)
    _no_room(company, monkeypatch, ResidentBusy("Reporter"), ResidentBusy("Reporter"))
    if trigger == "by hand":
        await press(company)
    await company.poll()
    ((time, _piece),) = await company.history()
    assert time.status == "queued"

    await give_to(company, reporter, "bob")

    ((time, piece),) = await company.history()
    assert (time.status, time.error, piece.outcome) == ("interrupted", "owner-changed", "stopped")
    assert time.finished_at is not None and time.lease_owner is None
    company.start_gateway()
    await company.poll(2)
    assert len(await company.history()) == 1 and company.launched == []
    await company.nothing_is_left()


@pytest.mark.parametrize("trigger", ["its time", "by hand"])
@pytest.mark.parametrize("moment", ["the assignment is made", "the attempt is written"])
async def test_a_start_in_flight_ends_with_the_change(company, monkeypatch, moment, trigger):
    reporter = await shared(company)
    await company.give(instance=reporter)
    target, name = {"the assignment is made": (AgentWork, "delegate"), "the attempt is written": (WorkExecution, "reserve")}[moment]
    whole = getattr(target, name)

    async def handed_over_first(self, **kwargs):
        monkeypatch.setattr(target, name, whole)
        await give_to(company, reporter, "bob")
        return await whole(self, **kwargs)

    monkeypatch.setattr(target, name, handed_over_first)
    if trigger == "by hand":
        await press(company)
    await company.poll()

    ((time, piece),) = await company.history()
    assert (time.status, time.error, piece.outcome) == ("interrupted", "owner-changed", "stopped")
    company.start_gateway()
    await company.poll()
    assert company.launched == []
    await company.nothing_is_left()
    assert await state(company) == ("bob", "paused", "new_owner", "alice")


async def test_work_under_way_goes_on(company, works):
    await company.write(AgentInstanceRow, AgentInstanceRow.id == company.instance.id, sharing="shared")
    await company.give()
    await company.poll()
    await give_to(company, company.instance, "bob")
    await company.poll()
    ((time, piece),) = await company.history()
    assert (time.status, piece.outcome) == ("running", None)

    await works[0].report(**RESULT)
    await works[0].end()
    await company.poll()

    ((time, piece),) = await company.history()
    assert (time.status, piece.outcome) == ("success", "result")
    assert await state(company) == ("bob", "paused", "new_owner", "alice")


async def test_a_start_by_hand_that_was_lost_is_not_made_again_for_the_new_owner(company, monkeypatch):
    """Its attempt is written, but nobody knows of a run: the time waits for the next Gateway."""
    await company.write(AgentInstanceRow, AgentInstanceRow.id == company.instance.id, sharing="shared")
    await company.give()

    async def gone(*_args, **_kwargs):
        raise Killed

    monkeypatch.setattr(services, "start_run", gone)
    with pytest.raises(Killed):
        await press(company)
        await company.poll()
    assert len(await company.rows(AgentWorkAttemptRow, AgentWorkAttemptRow.run_id.is_(None), AgentWorkAttemptRow.settled_at.is_(None))) == 1
    await give_to(company, company.instance, "bob")
    assert len(await company.start_again_after_the_end()) == 1
    await company.poll(3)

    assert company.launched == []
    ((time, piece),) = await company.history()
    assert (time.status, time.error, piece.outcome) == ("interrupted", "owner-changed", "stopped")


@pytest.mark.parametrize("switched_on", [False, True])
@pytest.mark.parametrize("schedule", ["weekly", "once"])
async def test_a_lost_start_of_the_owner_before_never_begins_in_the_new_ones_name(company, monkeypatch, schedule, switched_on):
    """The attempt is written and no run of it is known when the synth changes hands."""
    await (company.give() if schedule == "weekly" else company.once())
    with monkeypatch.context() as patched:
        CUTS["the attempt is written"](patched)
        with pytest.raises(Killed):
            await company.poll()
    await give_to(company, company.instance, "bob")
    assert await state(company, schedule) == ("bob", "paused", "new_owner", "alice")
    if switched_on:
        later = datetime.now(UTC) + timedelta(days=1)
        await company.write(ScheduledTaskRow, ScheduledTaskRow.id == schedule, status="enabled", next_run_at=later)
        await company.write(ScheduledTaskDetailsRow, ScheduledTaskDetailsRow.task_id == schedule, off_reason=None, off_at=None)
    assert len(await company.start_again_after_the_end()) == 1
    await company.poll(3)

    assert company.launched == [] and [row.requester_id for row in await company.rows(AgentWorkAttemptRow)] == ["alice"]
    ((time, piece),) = await company.history(schedule)
    assert (time.status, time.error, piece.outcome) == ("interrupted", "owner-changed", "stopped")
    assert (await state(company, schedule))[1] == ("enabled" if switched_on else "paused")


@pytest.mark.parametrize("schedule", ["weekly", "once"])
async def test_a_start_lost_while_it_was_made_leaves_the_task_off(company, monkeypatch, schedule):
    """Whoever started it for the owner before goes on, and finds that the synth has another one."""
    await (company.give() if schedule == "weekly" else company.once())
    whole = services.start_run

    async def lost(*_args, **_kwargs):
        monkeypatch.setattr(services, "start_run", whole)
        await give_to(company, company.instance, "bob")
        await company.settle("failed", contained_reason="run-never-started")

    monkeypatch.setattr(services, "start_run", lost)
    await company.poll(3)

    assert company.launched == [] and [row.requester_id for row in await company.rows(AgentWorkAttemptRow)] == ["alice"]
    assert await state(company, schedule) == ("bob", "paused", "new_owner", "alice")
    assert (await company.history(schedule))[0][0].finished_at is not None


async def test_the_change_and_the_time_never_wait_for_each_other(company):
    """Hand over, a due time, an account turned off and a look at the limits, all at once, again and again."""
    reporter = await shared(company)
    await company.give(instance=reporter)
    await company.give("second", instance=reporter)
    owner, other = "alice", "bob"
    for _round in range(12):
        await company.write(ScheduledTaskRow, ScheduledTaskRow.id.in_(("weekly", "second")), status="enabled", next_run_at=datetime.now(UTC) - timedelta(minutes=1))
        now = datetime.now(UTC)
        await asyncio.wait_for(
            asyncio.gather(
                give_to(company, reporter, other, by=PrincipalRef("human", owner)),
                company.scheduler.run_once(now=now),
                turn_off(company.sf, owner, now=now),
                company.tasks.end_queued_occurrences([owner], error="account-off", now=now),
                company.worker.recover(now=now),
            ),
            60,
        )
        for task_id in ("weekly", "second"):
            assert (await state(company, task_id))[:3] == (other, "paused", "new_owner")
            waiting = [time.id for time, _piece in await company.history(task_id) if time.status in {"queued", "launching"}]
            assert waiting == []
        await company.settle()
        await company.poll()
        owner, other = other, owner


# ── The synth is deleted ──────────────────────────────────────────────────


async def test_the_tasks_go_with_the_synth(company):
    reporter = await shared(company)
    await company.give(instance=reporter)
    await company.give("another synth's")
    await press(company)
    async with company.sf.kw["bind"].begin() as connection:
        for table in (AgentMemoryRow, AgentMemoryMarkRow, MemoryClearingRow, MemoryItemRow, SynthLibraryEntryRow, SynthConnectionGrantRow):
            await connection.run_sync(table.__table__.create, checkfirst=True)
    async with company.sf() as session, session.begin():
        await forget(session, [reporter.id])
    assert [row.id for row in await company.rows(ScheduledTaskRow)] == ["another synth's"]
    assert [row.task_id for row in await company.rows(ScheduledTaskDetailsRow)] == ["another synth's"]
    assert await company.rows(ScheduledTaskPieceRow) == await company.rows(ScheduledTaskRunRow) == []


# ── The owner's account ───────────────────────────────────────────────────


class Accounts:
    """People, their synths and the tasks of these."""

    def __init__(self, world):
        self.world, self.sf = world, world.sf
        self.tasks, self.times, self.details = ScheduledTaskRepository(self.sf), ScheduledTaskRunRepository(self.sf), ScheduledTaskDetailsRepository(self.sf)
        world.command = AccountsCommand(world.repo, tokens=None, schedules=self.tasks)

    async def give(self, task_id, synth, *, by=None, waiting=False):
        by = by or self.world.owner
        due = datetime.now(UTC) + timedelta(days=1)
        await self.tasks.create(
            task_id=task_id,
            user_id=by,
            thread_id=None,
            context_mode=SYNTH_CONTEXT_MODE,
            assistant_id=None,
            title=task_id,
            prompt="Write the weekly report",
            schedule_type="cron",
            schedule_spec=WEEKLY,
            timezone="UTC",
            next_run_at=due,
            details=NewTaskDetails(given_by=by, instance_id=synth.id, own_name=False, done_when="One page", sources=[FILE], responsibility="reports"),
        )
        if waiting:
            await self.times.create(run_record_id="time-" + task_id, task_id=task_id, thread_id="piece-" + task_id, scheduled_for=due, trigger="manual", status="queued")
        async with self.sf() as session, session.begin():
            await keep_act(session, instance_id=synth.id, operation_id=operation(), actor_id=by, action="make", request={}, result={"given_by": by}, task_id=task_id)

    async def state(self, task_id):
        async with self.sf() as session:
            task = await session.get(ScheduledTaskRow, task_id)
            details = await session.get(ScheduledTaskDetailsRow, task_id)
            return task.user_id, task.status, details.off_reason, details.previous_owner

    async def time(self, task_id):
        async with self.sf() as session:
            row, piece = await session.get(ScheduledTaskRunRow, "time-" + task_id), await session.get(ScheduledTaskPieceRow, "time-" + task_id)
            return row.status, row.error, piece.outcome

    async def assign(self, synth, person):
        actor = PrincipalRef("human", self.administrator)
        assert await administration.give_owner(self.world.service, actor, instance_id=synth.id, owner_id=person, operation_id=operation()) is None

    async def names(self, person):
        """Every place in the tables of tasks that still names this person."""
        found = []
        async with self.sf() as session:
            for table in TABLES:
                for row in await session.scalars(select(table)):
                    found += [f"{table.__tablename__}.{key}" for key, value in row.to_dict().items() if person in str(value)]
        return found


@pytest_asyncio.fixture
async def accounts(bare_world, monkeypatch):  # noqa: F811 (fixture)
    from app.gateway.auth.models import User

    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    found = Accounts(bare_world)
    found.administrator = str((await bare_world.repo.create_user(User(email="admin@example.com", password_hash="fixture", system_role="admin"))).id)
    return found


@pytest.mark.parametrize("sharing", ["private", "shared"])
async def test_an_account_turned_off_holds_the_tasks_and_restoring_brings_them_back(accounts, sharing):
    world = accounts.world
    synth = await world.synth(sharing)
    await accounts.give("weekly", synth, waiting=True)
    await accounts.give("paused", synth)
    await accounts.tasks.update("paused", user_id=world.owner, updates={"status": "paused"}, kinds=ALL_CONTEXT_MODES)

    await world.disable()
    off = "no_owner" if sharing == "shared" else None
    assert await accounts.state("weekly") == (world.owner, "paused", off, None)
    status, error, outcome = await accounts.time("weekly")
    assert (status, outcome) == ("interrupted", "stopped") and error

    await world.command.run("enable", account_id=world.owner, restore_held=True)
    assert await accounts.state("weekly") == (world.owner, "enabled", None, None)
    assert await accounts.state("paused") == (world.owner, "paused", None, None)


async def test_enabling_without_restoring_leaves_them_paused(accounts):
    synth = await accounts.world.synth("shared")
    await accounts.give("weekly", synth)
    await accounts.world.disable()
    await accounts.world.enable()
    assert await accounts.state("weekly") == (accounts.world.owner, "paused", None, None)


async def test_a_restored_account_leaves_the_tasks_to_the_new_owner(accounts):
    world = accounts.world
    synth = await world.synth("shared", world.peer)
    await accounts.give("weekly", synth)
    await world.disable()
    await accounts.assign(synth, world.peer)
    expected = (world.peer, "paused", "new_owner", world.owner)
    assert await accounts.state("weekly") == expected
    await world.command.run("enable", account_id=world.owner, restore_held=True)
    assert await accounts.state("weekly") == expected


async def test_a_task_that_went_away_and_came_back_is_not_restored_unread(accounts):
    """The record of what was held can outlast both changes, when a restore failed in between."""
    world = accounts.world
    synth = await world.synth("shared", world.peer)
    await accounts.give("weekly", synth)
    await accounts.assign(synth, world.peer)
    await accounts.assign(synth, world.owner)
    assert await accounts.tasks.restore_held("weekly", user_id=world.owner, now=datetime.now(UTC)) == "changed_since"


async def test_a_task_that_waits_for_its_new_owner_goes_on_waiting_when_their_account_was_off(accounts):
    world = accounts.world
    synth = await world.synth("shared", world.peer)
    await accounts.give("weekly", synth)
    await accounts.assign(synth, world.peer)
    command = world.command
    await command.run("disable", account_id=world.peer)
    await command.run("enable", account_id=world.peer, restore_held=True)
    assert await accounts.state("weekly") == (world.peer, "paused", "new_owner", world.owner)


async def test_a_deleted_account_leaves_shared_tasks_with_the_synth_and_its_id_nowhere(accounts):
    world = accounts.world
    private, shared_one, handed = [await world.synth(sharing) for sharing in ("private", "shared", "shared")]
    await accounts.give("private", private, waiting=True)
    await accounts.give("shared", shared_one, waiting=True)
    await accounts.give("handed over", handed, waiting=True)
    await accounts.assign(handed, world.peer)
    async with world.sf() as session, session.begin():
        details = await session.get(ScheduledTaskDetailsRow, "shared")
        details.opened_by, details.opened_key, details.opened_at = world.owner, "key", datetime.now(UTC)
        details.withdrawn_by = world.owner
    assert "scheduled_task_pieces.pressed_by" in await accounts.names(world.owner)

    await world.disable()
    await world.release()

    assert await accounts.tasks.get_internal("private") is None
    assert await accounts.state("shared") == ("synth:" + shared_one.id, "paused", "no_owner", None)
    assert await accounts.state("handed over") == (world.peer, "paused", "new_owner", None)
    assert await accounts.names(world.owner) == []

    await accounts.assign(shared_one, world.peer)
    assert await accounts.state("shared") == (world.peer, "paused", "new_owner", None)
    assert (await accounts.tasks.get_internal("shared"))["prompt"] == "Write the weekly report"


async def test_an_operators_deletion_takes_the_tasks_too(accounts):
    world = accounts.world
    synth = await world.synth("shared")
    await accounts.give("weekly", synth, waiting=True)
    await world.disable()
    await world.service.host_delete(synth.id, host_id="fixture-host")
    assert await accounts.names(world.owner) == [] and await accounts.tasks.get_internal("weekly") is None


async def test_the_download_names_the_synth_of_each_task(accounts):
    world = accounts.world
    synth = await world.synth("shared")
    await accounts.give("weekly", synth)
    exports = AccountExportService.__new__(AccountExportService)
    exports._app = SimpleNamespace(state=SimpleNamespace(scheduled_task_repo=accounts.tasks))
    (task,) = await exports._schedules(world.owner)
    assert (task["id"], task["prompt"], task["context_mode"]) == ("weekly", "Write the weekly report", SYNTH_CONTEXT_MODE)
    assert task["synth"] == {"id": synth.id, "name": "Analyst"} and task["done_when"] == "One page"
    assert (task["sources"], task["responsibility"]) == ([FILE], "reports")
    assert "user_id" not in task


async def test_the_download_has_all_a_person_gave_with_a_task_of_the_assistant(accounts):
    owner = accounts.world.owner
    await accounts.tasks.create(
        task_id="weekly",
        user_id=owner,
        thread_id=None,
        context_mode="fresh_thread_per_run",
        assistant_id=None,
        title="weekly",
        prompt="Write the weekly report",
        schedule_type="cron",
        schedule_spec=WEEKLY,
        timezone="UTC",
        next_run_at=datetime.now(UTC) + timedelta(days=1),
        details=NewTaskDetails(given_by=owner, done_when="One page", sources=[FILE]),
    )
    (task,) = await accounts.tasks.list_by_user_with_synths(owner)
    assert (task["done_when"], task["sources"]) == ("One page", [FILE]) and "synth" not in task


# ── Closed again after somebody made a task ───────────────────────────────


@pytest_asyncio.fixture
async def closed_again(accounts, monkeypatch):
    """Both kinds of synth have a task, and the gate that let them be made is shut."""
    accounts.private, accounts.shared = [await accounts.world.synth(sharing) for sharing in ("private", "shared")]
    await accounts.give("private", accounts.private, waiting=True)
    await accounts.give("shared", accounts.shared, waiting=True)
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    return accounts


async def test_closed_again_a_shared_synths_task_outlives_the_account(closed_again):
    world = closed_again.world
    await world.disable()
    await world.release()
    assert await closed_again.tasks.get_internal("private") is None
    assert await closed_again.state("shared") == ("synth:" + closed_again.shared.id, "paused", "no_owner", None)
    assert await closed_again.names(world.owner) == []


async def test_closed_again_a_task_still_changes_hands(closed_again):
    world = closed_again.world
    await world.disable()
    assert await closed_again.state("shared") == (world.owner, "paused", "no_owner", None)
    await world.enable()
    assert await closed_again.state("shared") == (world.owner, "paused", None, None)
    await closed_again.assign(closed_again.shared, world.peer)
    assert await closed_again.state("shared") == (world.peer, "paused", "new_owner", world.owner)


async def test_closed_again_the_download_still_has_them(closed_again):
    exports = AccountExportService.__new__(AccountExportService)
    exports._app = SimpleNamespace(state=SimpleNamespace(scheduled_task_repo=closed_again.tasks))
    assert {task["id"] for task in await exports._schedules(closed_again.world.owner)} == {"private", "shared"}
