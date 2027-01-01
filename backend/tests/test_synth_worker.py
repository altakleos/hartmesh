"""A time of a synth's task makes one assignment and starts it once, whatever is lost on the way.

The time, the assignment and its attempt commit apart. The first tests end the
process between any two of these commits, once the task has run before, and let
a new process go on from what it finds.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_agent_work_records import command
from test_agent_work_records import work as work
from test_assignment_step_limit import USER, gateway
from test_resident_registry import registry as registry
from test_resident_registry import running
from test_work_execution import execution as execution
from test_work_internal_caller import app_for

from app.gateway import services
from app.gateway import synth_worker as module
from app.gateway.storage_spaces import ExecutionStatus
from app.gateway.synth_worker import SynthWorker
from app.scheduler import ScheduledTaskService
from app.telegram_bots.authority import AccessOff, AuthorityUnavailable, CeilingRefused
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentDenied, DefinitionSnapshot, Refusal, ResidentBusy, ResidentFilesFull, ResidentRunLimit
from deerflow.agent_instances.ownership import hand_over
from deerflow.agent_instances.timed_pieces import ClaimLost, TimedPieces
from deerflow.agent_instances.work import AgentWork
from deerflow.agent_instances.work_execution import WorkExecution
from deerflow.persistence.agent_instances.model import AgentConversationRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.run.model import RunChangeClockRow, RunRow
from deerflow.persistence.scheduled_task_details import NewTaskDetails, ScheduledTaskDetailsRepository
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_events.model import ScheduledTaskEventRow
from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import SYNTH_CONTEXT_MODE, ScheduledTaskRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.runtime.run_origin import make_origin, origin_kind_of
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.scheduler.runtime import ScheduledLaunchClaim
from deerflow.scheduler.schedules import UNSCHEDULABLE_ERROR_PREFIX

SYNTH = frozenset({SYNTH_CONTEXT_MODE})
RUN = "fresh_thread_per_run"
# Its day is three days ahead of the one the tests start on, so the next time is never near: no test meets it by the day or hour it runs at.
WEEKLY = {"cron": f"0 9 * * {(datetime.now(UTC) + timedelta(days=3)).isoweekday() % 7}"}
START_RUN = services.start_run


class Killed(BaseException):
    """The process is gone: nothing catches this and nothing is tidied up."""


class Company:
    """One installation whose Gateway can be ended and started again."""

    # A task is its owner's alone, as a new one is, unless a test or its file (``open_tasks``) says otherwise.
    opens = False

    def __init__(self, execution, monkeypatch) -> None:
        self.service, self.admitted, self.other, self.sf = execution
        self.instance = self.admitted.instance
        self.execution, self.monkeypatch = execution, monkeypatch
        self.tasks, self.times = ScheduledTaskRepository(self.sf), ScheduledTaskRunRepository(self.sf)
        self.details = ScheduledTaskDetailsRepository(self.sf)
        self.runs, self.launched, self.gateways, self.refusals = MemoryRunStore(), [], 0, []
        self.chats = []
        self.app = app_for(execution, monkeypatch)
        self.app.state.storage_spaces_enabled, self.app.state.agent_execution = True, ExecutionStatus()
        self.app.state.scheduled_task_run_repo = self.times
        self.start_gateway()

    def start_gateway(self, **options) -> ScheduledTaskService:
        self.gateways += 1
        manager = self.app.state.run_manager = RunManager(store=self.runs)

        async def launch(body, thread_id, request, *, idempotency_key, require_existing_thread, work_attempt):
            if self.refusals:
                raise self.refusals[0]
            assert request.state.run_origin == make_origin("schedule")
            self.launched.append(idempotency_key)
            metadata = {"agent_work_id": work_attempt.work_id, "agent_work_attempt_id": work_attempt.attempt_id, "agent_instance_id": self.instance.id}
            return await manager.create_or_reject(thread_id, body.assistant_id, user_id="alice", idempotency_key=idempotency_key, metadata=metadata)

        async def chat(**kwargs):
            self.chats.append(kwargs["metadata"]["scheduled_task_id"])
            return {"run_id": f"run-{len(self.chats)}", "thread_id": kwargs["thread_id"]}

        self.monkeypatch.setattr("app.gateway.services.start_run", launch)
        self.worker = SynthWorker(self.app)
        options = {"max_concurrent_runs": 1, "launch_run": chat, "workers": [self.worker], **options}
        self.scheduler = ScheduledTaskService(task_repo=self.tasks, task_run_repo=self.times, poll_interval_seconds=60, lease_seconds=120, **options)
        return self.scheduler

    async def give(self, task_id="weekly", *, instance=None, details=None, **changes):
        values = dict(
            user_id="alice",
            thread_id=None,
            context_mode=SYNTH_CONTEXT_MODE,
            assistant_id=None,
            title=task_id,
            prompt="Write the weekly report",
            schedule_type="cron",
            schedule_spec=WEEKLY,
            timezone="UTC",
            next_run_at=datetime.now(UTC) - timedelta(minutes=1),
        )
        given = None
        if changes.get("context_mode", SYNTH_CONTEXT_MODE) == SYNTH_CONTEXT_MODE:
            given = NewTaskDetails(**{"given_by": "alice", "instance_id": (instance or self.instance).id, "own_name": False, "open_to_everyone": self.opens, **(details or {})})
        return await self.tasks.create(task_id=task_id, details=given, **values | changes)

    async def once(self, task_id="once", **changes):
        due = datetime.now(UTC) - timedelta(minutes=1)
        return await self.give(task_id, schedule_type="once", schedule_spec={"run_at": due.isoformat()}, next_run_at=due, **changes)

    async def write(self, table, *where, **values):
        async with self.sf() as session, session.begin():
            await session.execute(update(table).where(*where).values(**values))

    async def come_due(self, task_id="weekly"):
        await self.write(ScheduledTaskRow, ScheduledTaskRow.id == task_id, next_run_at=datetime.now(UTC) - timedelta(minutes=1))

    async def poll(self, times=1):
        for _ in range(times):
            await self.scheduler.run_once(now=datetime.now(UTC))

    async def leases_run_out(self):
        past = datetime.now(UTC) - timedelta(minutes=5)
        await self.write(ScheduledTaskRunRow, ScheduledTaskRunRow.lease_owner.is_not(None), lease_expires_at=past)
        await self.write(ScheduledTaskRow, ScheduledTaskRow.lease_owner.is_not(None), lease_expires_at=past)

    async def start_again_after_the_end(self) -> list[str]:
        """The process is gone. The next one first ends its runs and settles the attempts without one, as the host does; returns these."""
        await self.leases_run_out()
        for run in self.runs._runs.values():
            run["status"] = "error"
        never_begun = AgentWorkAttemptRow.settled_at.is_(None), AgentWorkAttemptRow.run_id.is_(None)
        lost = [attempt.id for attempt in await self.rows(AgentWorkAttemptRow, *never_begun)]
        await self.write(AgentWorkAttemptRow, *never_begun, status="failed", contained_reason="run-never-started", settled_at=datetime.now(UTC))
        self.start_gateway()
        return lost

    async def settle(self, status="succeeded", **values):
        """The work ends, as the synth's own records say it: with a result when it succeeded."""
        async with self.sf() as session, session.begin():
            for attempt in list(await session.scalars(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.settled_at.is_(None)))):
                row = await session.get(AgentWorkRow, attempt.work_id)
                row.revision += 1
                attempt.status, attempt.settled_at = status, datetime.now(UTC)
                for name, value in values.items():
                    setattr(attempt, name, value)
                stood = "completed" if status == "succeeded" else row.status
                told = {"actor_id": "synth", "actor_kind": "nonhuman", "action": "attempt_settled", "request": {"attempt_id": attempt.id}, "result": {"status": stood}}
                session.add(AgentWorkEventRow(id=operation(), instance_id=row.instance_id, work_id=row.id, operation_id=operation(), revision=row.revision, assignment_revision=row.assignment_revision, **told))

    async def rows(self, table, *where):
        async with self.sf() as session:
            return list(await session.scalars(select(table).where(*where)))

    async def task(self, task_id="weekly"):
        return (await self.rows(ScheduledTaskRow, ScheduledTaskRow.id == task_id))[0]

    async def history(self, task_id="weekly"):
        async with self.sf() as session:
            query = select(ScheduledTaskRunRow, ScheduledTaskPieceRow).join(ScheduledTaskPieceRow, ScheduledTaskPieceRow.occurrence_id == ScheduledTaskRunRow.id)
            return [tuple(row) for row in await session.execute(query.where(ScheduledTaskRunRow.task_id == task_id).order_by(ScheduledTaskRunRow.created_at))]

    async def made(self):
        """Every assignment but the one that was there before."""
        return await self.rows(AgentWorkRow, AgentWorkRow.id != self.other["id"])

    async def nothing_is_left(self):
        assert await self.made() == []
        assert await self.rows(AgentWorkEventRow, AgentWorkEventRow.work_id != self.other["id"]) == []
        assert [row.work_id for row in await self.rows(AgentConversationRow)] == [self.other["id"]]
        assert [row.thread_id for row in await self.rows(ThreadMetaRow)] == [self.admitted.thread_id]


@pytest_asyncio.fixture
async def company(execution, monkeypatch):
    _service, _admitted, _row, sf = execution
    async with sf.kw["bind"].begin() as connection:
        for model in (ScheduledTaskRow, ScheduledTaskRunRow, ScheduledTaskDetailsRow, ScheduledTaskPieceRow, ScheduledTaskEventRow, RunChangeClockRow):
            await connection.run_sync(lambda sync, table=model.__table__: table.create(sync, checkfirst=True))
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)

    async def allowed(*_needed, **_config):
        return frozenset()

    monkeypatch.setattr(module, "require", allowed)
    return Company(execution, monkeypatch)


@pytest.fixture
def open_tasks(company):
    """For what a colleague is shown, or told that only the owner may."""
    company.opens = True


# ── Ended between any two commits ─────────────────────────────────────────


def _before(target, name):
    def cut(monkeypatch):
        async def gone(*_args, **_kwargs):
            raise Killed

        monkeypatch.setattr(target(), name, gone)

    return cut


def _after(target, name):
    def cut(monkeypatch):
        whole = getattr(target(), name)

        async def then_gone(*args, **kwargs):
            await whole(*args, **kwargs)
            raise Killed

        monkeypatch.setattr(target(), name, then_gone)

    return cut


def _services():
    from app.gateway import services

    return services


def _conversations():
    from deerflow.agent_instances.conversations import AgentConversations

    return AgentConversations


CUTS = {
    "the task is taken": _before(lambda: ScheduledTaskRunRepository, "create"),
    "the time is in the queue": _after(lambda: ScheduledTaskRunRepository, "create"),
    "the time is claimed": _after(lambda: ScheduledTaskRunRepository, "claim_queued_run"),
    "the assignment is made": _after(lambda: AgentWork, "delegate"),
    "its conversation is made": _after(_conversations, "assignment"),
    "the attempt is written": _before(_services, "start_run"),
    "the run exists": _after(_services, "start_run"),
    "the attempt names the run": _after(lambda: WorkExecution, "observe_run"),
    "the start is answered": _before(lambda: ScheduledTaskService, "_record_launched_run"),
    "the time says it works": _before(lambda: ScheduledTaskRepository, "update_after_launch"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("cut", CUTS)
async def test_a_second_time_makes_one_piece_and_one_run_wherever_the_process_ends(company, monkeypatch, cut):
    await company.give()
    await company.poll()
    await company.settle()
    await company.poll()
    assert [time.status for time, _ in await company.history()] == ["success"]

    await company.come_due()
    with monkeypatch.context() as patched:
        CUTS[cut](patched)
        with pytest.raises(Killed):
            await company.poll()

    lost = await company.start_again_after_the_end()
    await company.poll(3)

    first, second = await company.history()
    assert (second[0].status, second[0].run_id is not None) == ("running", True)
    assert len(await company.made()) == 2 and first[1].work_id != second[1].work_id
    # A start nobody finished is settled as never begun, and made again.
    assert len(lost) == (cut in {"the attempt is written", "the run exists"})
    attempts = await company.rows(AgentWorkAttemptRow, AgentWorkAttemptRow.id.not_in(lost))
    assert sorted(attempt.work_id for attempt in attempts) == sorted((first[1].work_id, second[1].work_id))
    assert len({attempt.run_id for attempt in attempts}) == 2 and None not in {attempt.run_id for attempt in attempts}
    assert len(company.runs._runs) == 2 + (cut == "the run exists")
    assert second[0].run_id == next(attempt.run_id for attempt in attempts if attempt.work_id == second[1].work_id)
    assert (second[0].thread_id, second[0].lease_owner) == (next(attempt.thread_id for attempt in attempts if attempt.work_id == second[1].work_id), None)
    task = await company.task()
    assert (task.status, task.run_count, task.lease_owner) == ("enabled", 2, None)
    assert task.next_run_at.replace(tzinfo=UTC) > datetime.now(UTC)

    # The place is free again: the assistant's own task gets it.
    await company.settle()
    await company.give("mine", context_mode=RUN)
    await company.poll(2)
    assert [time.status for time, _ in await company.history()] == ["success", "success"]
    assert company.chats == ["mine"]


@pytest.mark.asyncio
@pytest.mark.parametrize("cut", ["the time is claimed", "the assignment is made", "its conversation is made", "the attempt is written", "the run exists"])
async def test_a_one_time_task_survives_the_same(company, monkeypatch, cut):
    await company.once()
    with monkeypatch.context() as patched:
        CUTS[cut](patched)
        with pytest.raises(Killed):
            await company.poll()
    await company.start_again_after_the_end()
    await company.poll(2)

    ((time, piece),) = await company.history("once")
    assert (time.status, len(await company.made()), piece.repeats) == ("running", 1, False)
    task = await company.task("once")
    assert (task.status, task.next_run_at) == ("completed", None)


@pytest.mark.asyncio
async def test_two_gateways_that_start_the_same_time_make_one_piece(company):
    await company.give()
    first = company.scheduler
    worker, whole = company.worker, company.worker.start
    reached, go_on = asyncio.Event(), asyncio.Event()

    async def slow(*args, **kwargs):
        reached.set()
        await go_on.wait()
        return await whole(*args, **kwargs)

    worker.start = slow
    late = asyncio.create_task(first.run_once(now=datetime.now(UTC)))
    await reached.wait()
    await company.leases_run_out()
    company.start_gateway()
    await company.poll()
    go_on.set()
    await late

    ((time, _piece),) = await company.history()
    assert (time.status, len(await company.made()), len(await company.rows(AgentWorkAttemptRow)), len(company.runs._runs)) == ("running", 1, 1, 1)


@pytest.mark.asyncio
async def test_a_claim_that_was_taken_over_neither_makes_starts_nor_takes_back(company, monkeypatch):
    await company.give()
    with monkeypatch.context() as patched:
        CUTS["the assignment is made"](patched)
        with pytest.raises(Killed):
            await company.poll()
    ((time, _piece),) = await company.history()
    old = ScheduledLaunchClaim(time.id, time.lease_owner, time.attempt_count)
    await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.id == time.id, attempt_count=time.attempt_count + 1)
    pieces = company.worker._pieces()

    with pytest.raises(ClaimLost):
        await pieces.next_start(old, owner_id="alice")
    with pytest.raises(ClaimLost):
        await pieces.discard(time.id, claim=old)
    assert len(await company.made()) == 1
    async with company.sf() as session:
        with pytest.raises(ClaimLost):
            await pieces.start_admission(old, owner_id="alice")(session)
    # Without its assignment the old claim cannot make another one either.
    assert await pieces.discard(time.id, claim=ScheduledLaunchClaim(time.id, time.lease_owner, time.attempt_count + 1))
    with pytest.raises(ClaimLost):
        await pieces.make(old, owner_id="alice")
    await company.nothing_is_left()


# ── An attempt that is not settled keeps its time ─────────────────────────


async def _worker_binds(company):
    """The worker of a run writes its id to the attempt before it does anything."""
    for run in company.runs._runs.values():
        await company.write(AgentWorkAttemptRow, AgentWorkAttemptRow.id == run["metadata"]["agent_work_attempt_id"], run_id=run["run_id"], status="running")


async def _ends_as_its_work(company):
    await _worker_binds(company)
    await company.poll()
    ((time, _piece),) = await company.history()
    (attempt,) = await company.rows(AgentWorkAttemptRow)
    assert (time.status, time.error, time.run_id, await company.times.count_active_runs()) == ("running", None, attempt.run_id, 1)
    assert (await company.task()).run_count == 1
    await company.settle()
    await company.poll()
    ((time, _piece),) = await company.history()
    assert (time.status, time.error, len(company.runs._runs), await company.times.count_active_runs()) == ("success", None, 1, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("lost", ["the answer", "the answer and the next look"])
async def test_a_database_error_after_the_launch_does_not_end_the_time(company, monkeypatch, lost):
    whole, failed = WorkExecution.observe_run, []

    async def observe(self, *args, **kwargs):
        if not failed:
            failed.append(True)
            raise OperationalError("begin", {}, Exception("connection was closed"))
        return await whole(self, *args, **kwargs)

    async def unknown(*_args):
        raise OperationalError("begin", {}, Exception("connection was closed"))

    monkeypatch.setattr(WorkExecution, "observe_run", observe)
    await company.give()
    with monkeypatch.context() as patched:
        if lost == "the answer and the next look":
            patched.setattr(TimedPieces, "run_of", unknown)
        await company.poll()
    ((time, _piece),) = await company.history()
    assert (time.status, time.error, time.lease_owner, await company.times.count_active_runs()) == ("running", None, None, 1)
    await company.poll()
    assert len(company.launched) == 1
    await _ends_as_its_work(company)


@pytest.mark.asyncio
@pytest.mark.parametrize("refusal", [ResidentBusy("Analyst"), ResidentFilesFull("Analyst")], ids=["that waits", "that ends"])
async def test_a_refusal_after_the_attempt_was_written_waits_for_the_attempt(company, monkeypatch, refusal):
    await company.give()
    company.refusals.append(refusal)
    await company.poll()
    ((time, _piece),) = await company.history()
    assert (time.status, await company.times.count_active_runs()) == ("running", 1)

    company.refusals.clear()
    await company.settle("failed", contained_reason="run-never-started")
    await company.poll()
    ((time, piece),) = await company.history()
    assert (time.status, piece.starts, len(company.launched)) == ("running", 1, 1)


@pytest.mark.asyncio
async def test_an_attempt_that_was_stopped_before_its_run_is_not_started_again(company):
    await company.give()
    company.refusals.append(ResidentBusy("Analyst"))
    await company.poll()
    company.refusals.clear()
    await company.settle("cancelled")
    await company.poll(2)
    ((time, _piece),) = await company.history()
    assert (time.finished_at is not None, len(company.launched), len(await company.rows(AgentWorkAttemptRow))) == (True, 0, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["nothing", "off", "withdrawn", "owner", "account off", "the wait is over"])
async def test_a_launch_that_outlasts_its_lease_keeps_its_time(company, monkeypatch, change):
    launch, reached, go_on = services.start_run, asyncio.Event(), asyncio.Event()

    async def slow(*args, **kwargs):
        if not reached.is_set():
            reached.set()
            await go_on.wait()
        return await launch(*args, **kwargs)

    monkeypatch.setattr(services, "start_run", slow)
    await company.give()
    late = asyncio.create_task(company.poll())
    await reached.wait()
    await company.leases_run_out()
    if change == "account off":

        async def off(*_needed):
            raise AccessOff()

        monkeypatch.setattr(module, "require", off)
    elif change == "the wait is over":
        await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.task_id == "weekly", created_at=datetime.now(UTC) - timedelta(days=1))
    elif change != "nothing":
        values = {"off": {"status": "paused"}, "withdrawn": {"status": "cancelled"}, "owner": {"user_id": "bob"}}[change]
        await company.write(ScheduledTaskRow, ScheduledTaskRow.id == "weekly", **values)
    other = ScheduledTaskService(task_repo=company.tasks, task_run_repo=company.times, poll_interval_seconds=60, lease_seconds=120, max_concurrent_runs=1, launch_run=None, workers=[SynthWorker(company.app)])
    seen = []
    for _ in range(2):
        await other.run_once(now=datetime.now(UTC))
        ((time, _piece),) = await company.history()
        seen.append((time.status, time.error, await company.times.count_active_runs()))
    go_on.set()
    await late
    assert seen == [("running", None, 1)] * 2
    await _ends_as_its_work(company)
    assert (await company.task()).status == {"off": "paused", "withdrawn": "cancelled"}.get(change, "enabled")


@pytest.mark.asyncio
async def test_a_look_during_a_start_leaves_it_to_whoever_starts(company, monkeypatch):
    await company.give()
    whole, seen = AgentWork.delegate, []

    async def looked_at_first(self, **kwargs):
        before = (await company.history())[0][0]
        await company.worker._pieces().recover(now=datetime.now(UTC))
        after = (await company.history())[0][0]
        seen.append((after.status, after.lease_owner == before.lease_owner is not None, after.attempt_count))
        return await whole(self, **kwargs)

    monkeypatch.setattr(AgentWork, "delegate", looked_at_first)
    await company.poll()
    assert seen == [("launching", True, 1)]
    ((time, _piece),) = await company.history()
    assert (time.status, len(company.launched)) == ("running", 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("looked_at", [False, True])
async def test_a_start_that_was_lost_before_its_run_is_made_again_at_most_twice(company, monkeypatch, looked_at):
    await company.give()
    for lost in range(3):
        with monkeypatch.context() as patched:
            CUTS["the attempt is written"](patched)
            with pytest.raises(Killed):
                await company.poll()
        await company.leases_run_out()
        if looked_at:
            await company.worker._pieces().recover(now=datetime.now(UTC))
            assert [time.status for time, _ in await company.history()] == ["running"]
        await company.settle("failed", contained_reason="run-never-started")
        company.start_gateway()
        if lost < 2:
            assert len(await company.rows(AgentWorkAttemptRow)) == lost + 1
    await company.poll()

    ((time, piece),) = await company.history()
    assert (time.status, time.error, piece.starts, len(company.runs._runs)) == ("failed", "run-never-started", 2, 0)
    assert len(await company.rows(AgentWorkAttemptRow)) == 3 and len(await company.made()) == 1
    task = await company.task()
    assert (task.status, task.next_run_at.replace(tzinfo=UTC) > datetime.now(UTC)) == ("enabled", True)


@pytest.mark.asyncio
async def test_the_real_admission_takes_the_start_as_a_schedules(company, monkeypatch):
    """Everything above stands in for the run; here the Gateway admits it itself."""
    runner = AsyncMock()
    monkeypatch.setattr(services, "start_run", START_RUN)
    monkeypatch.setattr(services, "run_agent", runner)
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *_args: lambda **_kwargs: None)
    monkeypatch.setattr(services, "resolve_trusted_internal_owner_for_attribution", AsyncMock(return_value=USER))
    from deerflow.agent_instances.work_contract import WordsFrom
    from deerflow.runtime import result_history as history

    source = history.Contribution(frozenset([history.Read("first", "dispatch", "connection", "private-tool")]), True)
    await company.give("original", context_mode=RUN, next_run_at=None, instruction_material=source)
    await company.give(words_from=WordsFrom(task_id="original"))
    async with gateway(company.execution) as request:
        for name, value in vars(request.app.state).items():
            setattr(company.app.state, name, value)
        await company.poll()
        ((time, piece),) = await company.history()
        (attempt,) = await company.rows(AgentWorkAttemptRow)
        assert (time.status, time.error, time.run_id, time.thread_id) == ("running", None, attempt.run_id, attempt.thread_id)
        (run,) = await company.rows(RunRow)
        assert (run.run_id, origin_kind_of(run.metadata_json), "scheduled_task_id" in run.metadata_json) == (attempt.run_id, "schedule", False)
        assert attempt.work_id == piece.work_id
        await asyncio.gather(*(record.task for record in company.app.state.run_manager._runs.values() if record.task is not None))
        runner.assert_awaited_once()
        record = runner.await_args.args[2]
        payload = runner.await_args.kwargs["graph_input"]
        assert "private-tool" not in str(payload) + str(record.metadata)
        received = history.History("activation")
        history.notification(received, getattr(record, "_notification_source", None), payload)
        assert received.reads == source.reads and received.unknown


# ── No room ───────────────────────────────────────────────────────────────


def _no_room(company, monkeypatch, *refusals):
    """Refuse where the synth's place is taken: before any attempt."""
    waiting = list(refusals)
    whole = WorkExecution.reserve

    async def reserve(self, **kwargs):
        if waiting:
            raise waiting.pop(0)
        return await whole(self, **kwargs)

    monkeypatch.setattr(WorkExecution, "reserve", reserve)


@pytest.mark.asyncio
@pytest.mark.parametrize("schedule", ["weekly", "once"])
async def test_without_room_the_piece_is_taken_back_and_the_words_are_read_again(company, monkeypatch, schedule):
    await (company.give() if schedule == "weekly" else company.once())
    _no_room(company, monkeypatch, ResidentBusy("Analyst"))
    await company.poll()

    ((time, piece),) = await company.history(schedule)
    assert (time.status, time.error, time.lease_owner, piece.work_id, piece.activation_id) == ("queued", "busy", None, None, None)
    assert (await company.task(schedule)).status == "enabled"
    await company.nothing_is_left()

    await company.tasks.update(schedule, user_id="alice", updates={"prompt": "Write it on one page"}, kinds=SYNTH)
    await company.poll()
    (made,) = await company.made()
    assert made.objective == "Write it on one page"
    assert [time.status for time, _ in await company.history(schedule)] == ["running"]


@pytest.mark.asyncio
async def test_changed_words_during_the_start_are_read_again_and_too_many_changes_end_it(company, monkeypatch):
    await company.give()
    whole, changes = AgentWork.delegate, [1]

    async def delegate(self, **kwargs):
        if changes:
            changes.pop()
            await company.tasks.update("weekly", user_id="alice", updates={"prompt": f"Version {len(changes)}"}, kinds=SYNTH)
        return await whole(self, **kwargs)

    monkeypatch.setattr(AgentWork, "delegate", delegate)
    await company.poll()
    (made,) = await company.made()
    assert made.objective == "Version 0"

    await company.settle()
    await company.come_due()
    changes.extend([1, 1, 1, 1])
    await company.poll(2)
    assert [(time.status, time.error) for time, _ in await company.history()] == [("success", None), ("failed", "task-changed")]
    assert len(await company.made()) == 1


@pytest.mark.asyncio
async def test_a_time_that_waited_too_long_leaves_nothing_behind(company, monkeypatch):
    await company.give()
    with monkeypatch.context() as patched:
        CUTS["its conversation is made"](patched)
        with pytest.raises(Killed):
            await company.poll()
    assert len(await company.made()) == 1
    # The piece is not started, so nobody meets it.
    work = company.service.work
    for page in (
        await work.list(actor=ALICE, instance_id=company.instance.id),
        (await work.list_state(actor=ALICE, instance_id=company.instance.id, state="unfinished"))["work"],
        (await work.list_page(actor=ALICE, instance_id=company.instance.id))["items"],
    ):
        assert [record["id"] for record in page] == [company.other["id"]]

    before = (await company.task()).next_run_at
    await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.task_id == "weekly", created_at=datetime.now(UTC) - timedelta(days=1))
    await company.leases_run_out()
    company.start_gateway()
    await company.poll(2)

    ((time, piece),) = await company.history()
    assert (time.status, piece.work_id) == ("failed", None)
    await company.nothing_is_left()
    assert ((await company.task()).status, (await company.task()).next_run_at) == ("enabled", before)


# ── A busy synth ──────────────────────────────────────────────────────────


class Residents:
    """Who has room, as the registry in memory says it."""

    def __init__(self) -> None:
        self.busy = set()

    def require_room(self, instance, *, work):
        if instance.id in self.busy:
            raise ResidentRunLimit(instance.name)


@pytest.mark.asyncio
async def test_scheduled_preflight_and_launch_use_sandbox_claims(company, registry, monkeypatch):
    residents, _, records, _ = registry(max_runs_per_synth_sandbox=1)
    monkeypatch.setattr(company.service.agents, "residents", residents)
    running(records, "chat", company.instance)
    residents.claim_use(company.instance, "tool")
    await company.give()
    await company.poll()
    assert not company.launched and await company.worker.preflight()
    residents.release_use(company.instance.home_id, "tool")
    assert not await company.worker.preflight()
    await company.poll()
    (promise,) = residents.reservations.values()
    assert company.launched == ["agent-work:" + promise.attempt_id]
    with pytest.raises(ResidentRunLimit):
        residents.claim_use(company.instance, "chat")


@pytest.mark.asyncio
async def test_a_busy_synth_holds_up_neither_the_others_nor_its_own_count_of_tries(company, monkeypatch):
    snapshot = DefinitionSnapshot.capture(owner_id="alice", config={"name": "reporter"}, soul="Write.")
    idle = await create(company.service.agents, name="Reporter", snapshot=snapshot)
    residents = Residents()
    monkeypatch.setattr(company.service.agents, "residents", residents, raising=False)
    residents.busy.add(company.instance.id)
    company.start_gateway(max_concurrent_runs=3)
    for number in range(17):
        await company.give(f"busy-{number}")
    await company.poll(6)
    started = []

    async def start(task, occurrence, *, now, claim):
        started.append(task["id"])
        return {"run_id": f"run-of-{task['id']}", "thread_id": occurrence["thread_id"]}

    company.worker.start = start
    # Both stand in the queue behind more busy times than one batch holds.
    for name, changes in (("idle", {"instance": idle}), ("mine", {"context_mode": RUN})):
        await company.give(name, **changes, next_run_at=datetime.now(UTC) + timedelta(days=1))
        await company.times.create(run_record_id=name, task_id=name, thread_id=f"thread-{name}", scheduled_for=datetime.now(UTC), trigger="scheduled", status="queued")
    await company.poll()

    assert (started, company.chats) == (["idle"], ["mine"])
    assert {(time.status, time.attempt_count) for number in range(17) for time, _ in await company.history(f"busy-{number}")} == {("queued", 0)}


# ── Review ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_only_a_repeating_piece_goes_without_the_review_its_brief_asks_for(company):
    await company.give()
    await company.once()
    company.start_gateway(max_concurrent_runs=2)
    await company.poll(2)
    pieces = {task: (await company.history(task))[0][1].work_id for task in ("weekly", "once")}
    rows = {row.id: row for row in await company.made()}
    assert {task: rows[work_id].review_required for task, work_id in pieces.items()} == {"weekly": False, "once": True}


@pytest.mark.asyncio
async def test_a_repeating_piece_stays_without_review_after_its_brief_changed(company):
    await company.give()
    await company.poll()
    await company.settle("failed")
    ((_time, piece),) = await company.history()
    work = company.service.work
    row = await work.get(actor=ALICE, instance_id=company.instance.id, work_id=piece.work_id)
    done = await work.command(actor=ALICE, instance_id=company.instance.id, work_id=row["id"], request=command(row, "reconcile_mandate", note="It still fits"))
    assert done["review_required"] is False
    other = await work.get(actor=ALICE, instance_id=company.instance.id, work_id=company.other["id"])
    assert (await work.command(actor=ALICE, instance_id=company.instance.id, work_id=other["id"], request=command(other, "reconcile_mandate", note="It still fits")))["review_required"] is True


@pytest.mark.asyncio
async def test_whether_a_piece_repeats_is_said_when_it_is_made_and_not_when_it_was_due(company, monkeypatch):
    await company.give()
    _no_room(company, monkeypatch, ResidentBusy("Analyst"))
    await company.poll()
    run_at = datetime.now(UTC) + timedelta(hours=1)
    await company.tasks.update("weekly", user_id="alice", updates={"schedule_type": "once", "schedule_spec": {"run_at": run_at.isoformat()}}, kinds=SYNTH)
    await company.poll()
    ((_time, piece),) = await company.history()
    (made,) = await company.made()
    assert (piece.repeats, made.review_required) == (False, True)


# ── Who may, and what ends it ─────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "status", "reason"),
    [(AccessOff(), "failed", "account-off"), (CeilingRefused(), "failed", "ceiling"), (AuthorityUnavailable(), "queued", "authority-unavailable")],
    ids=["account off", "role lost", "cannot be read"],
)
async def test_the_owners_rights_are_asked_at_every_start(company, monkeypatch, answer, status, reason):
    await company.give()

    async def require(*needed):
        assert needed == ("alice", "agents:write", "runs:create")
        raise answer

    monkeypatch.setattr(module, "require", require)
    await company.poll()
    ((time, _piece),) = await company.history()
    assert (time.status, time.error) == (status, reason)
    await company.nothing_is_left()
    assert (await company.task()).status == "enabled"


@pytest.mark.asyncio
@pytest.mark.parametrize("refusal", [ResidentFilesFull("Analyst"), Refusal("Not today", reason="made-up")])
async def test_a_refusal_that_waiting_does_not_settle_ends_the_time(company, monkeypatch, refusal):
    await company.once()
    _no_room(company, monkeypatch, refusal)
    await company.poll(2)
    ((time, _piece),) = await company.history("once")
    assert (time.status, time.error, (await company.task("once")).status) == ("failed", refusal.reason, "failed")
    await company.nothing_is_left()


@pytest.mark.asyncio
@pytest.mark.parametrize("moment", ["the assignment is made", "the attempt is written"])
@pytest.mark.parametrize("change", ["owner", "off", "withdrawn"])
async def test_whoever_changes_the_task_first_wins_over_a_start_in_flight(company, monkeypatch, moment, change):
    await company.give()
    target, name = {"the assignment is made": (AgentWork, "delegate"), "the attempt is written": (WorkExecution, "reserve")}[moment]
    whole = getattr(target, name)

    async def changed_first(self, **kwargs):
        if change == "owner":
            await company.write(ScheduledTaskRow, ScheduledTaskRow.id == "weekly", user_id="bob")
        else:
            await company.write(ScheduledTaskRow, ScheduledTaskRow.id == "weekly", status="paused" if change == "off" else "cancelled")
        return await whole(self, **kwargs)

    monkeypatch.setattr(target, name, changed_first)
    await company.poll(2)

    ((time, _piece),) = await company.history()
    assert (time.status, time.error) == ("failed", "not-owner" if change == "owner" else "task-off")
    await company.nothing_is_left()
    assert (await company.task()).status == {"owner": "enabled", "off": "paused", "withdrawn": "cancelled"}[change]


@pytest.mark.asyncio
@pytest.mark.parametrize("moment", ["the assignment is made", "the attempt is written"])
async def test_a_start_ends_when_the_synth_is_handed_over_during_it(company, monkeypatch, moment):
    """The giver may still use the synth, but its tasks go on only as its owner."""
    shared = await create(company.service.agents, name="Reporter", shared_with=BOB)
    await company.give(instance=shared)
    target, name = {"the assignment is made": (AgentWork, "delegate"), "the attempt is written": (WorkExecution, "reserve")}[moment]
    whole = getattr(target, name)

    async def handed_over_first(self, **kwargs):
        await hand_over(company.service.agents, actor=ALICE, instance_id=shared.id, operation_id=operation(), owner_id="bob")
        return await whole(self, **kwargs)

    monkeypatch.setattr(target, name, handed_over_first)
    await company.poll()

    ((time, _piece),) = await company.history()
    assert (time.status, time.error) == ("interrupted", "owner-changed")
    assert company.launched == []
    company.start_gateway()
    await company.poll()
    await company.nothing_is_left()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["owner", "off", "withdrawn", "refused"])
async def test_once_the_run_exists_the_time_follows_it(company, monkeypatch, change):
    await company.give()
    whole = module.activate_work

    async def changed_afterwards(*args, **kwargs):
        answer = await whole(*args, **kwargs)
        if change == "refused":
            raise AgentDenied("The synth cannot be read any more")
        changes = {"owner": {"user_id": "bob"}, "off": {"status": "paused"}, "withdrawn": {"status": "cancelled"}}[change]
        await company.write(ScheduledTaskRow, ScheduledTaskRow.id == "weekly", **changes)
        return answer

    monkeypatch.setattr(module, "activate_work", changed_afterwards)
    await company.poll(2)
    ((time, _piece),) = await company.history()
    (attempt,) = await company.rows(AgentWorkAttemptRow)
    assert attempt.run_id is not None
    assert (time.status, time.error, time.run_id, time.thread_id) == ("running", None, attempt.run_id, attempt.thread_id)
    task = await company.task()
    assert (task.status, task.run_count) == ({"off": "paused", "withdrawn": "cancelled"}.get(change, "enabled"), 1)

    await company.settle()
    await company.poll()
    ((time, _piece),) = await company.history()
    assert (time.status, time.run_id) == ("success", attempt.run_id)


# ── Dates that move ───────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("way", ["it starts", "it cannot start", "it waits too long"])
async def test_a_one_time_task_that_got_a_new_date_while_it_waited_comes_again(company, monkeypatch, way):
    await company.once()
    refusals = [ResidentBusy("Analyst")] + ([ResidentFilesFull("Analyst")] if way == "it cannot start" else [])
    _no_room(company, monkeypatch, *refusals)
    await company.poll()
    assert [time.status for time, _ in await company.history("once")] == ["queued"]

    later = datetime.now(UTC) + timedelta(hours=1)
    moved = {"schedule_spec": {"run_at": later.isoformat()}, "next_run_at": later}
    await company.tasks.update("once", user_id="alice", updates=moved, kinds=SYNTH)
    if way == "it waits too long":
        await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.task_id == "once", created_at=datetime.now(UTC) - timedelta(days=1))
    await company.poll()

    expected = "running" if way == "it starts" else "failed"
    assert [time.status for time, _ in await company.history("once")] == [expected]
    task = await company.task("once")
    assert (task.status, task.next_run_at.replace(tzinfo=UTC)) == ("enabled", later)

    await company.settle()
    await company.poll()
    now = datetime.now(UTC)
    await company.write(ScheduledTaskRow, ScheduledTaskRow.id == "once", schedule_spec={"run_at": now.isoformat()}, next_run_at=now)
    await company.poll()
    assert sorted(time.status for time, _ in await company.history("once")) == sorted(["running", "success" if way == "it starts" else "failed"])
    assert (await company.task("once")).status == "completed"


@pytest.mark.asyncio
async def test_a_new_date_during_the_start_is_kept_when_the_start_fails(company, monkeypatch):
    await company.once()
    later = datetime.now(UTC) + timedelta(hours=1)
    whole = WorkExecution.reserve

    async def reserve(self, **kwargs):
        moved = {"schedule_spec": {"run_at": later.isoformat()}, "next_run_at": later}
        await company.tasks.update("once", user_id="alice", updates=moved, kinds=SYNTH)
        raise ResidentFilesFull("Analyst")

    with monkeypatch.context() as patched:
        patched.setattr(WorkExecution, "reserve", reserve)
        await company.poll()
    assert WorkExecution.reserve is whole
    task = await company.task("once")
    assert (task.status, task.next_run_at.replace(tzinfo=UTC)) == ("enabled", later)


@pytest.mark.asyncio
async def test_a_schedule_that_cannot_be_computed_is_the_reason_that_stays(company):
    await company.give()
    await company.write(ScheduledTaskRow, ScheduledTaskRow.id == "weekly", schedule_spec={"cron": "never"})
    await company.poll(2)
    ((time, _piece),) = await company.history()
    task = await company.task()
    assert (time.status, time.error) == ("failed", "schedule-invalid")
    assert (task.status, task.next_run_at, task.last_error.startswith(UNSCHEDULABLE_ERROR_PREFIX)) == ("paused", None, True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("zone", "due", "then"),
    [
        ("Europe/Berlin", "2026-10-19T07:00", "2026-10-26T08:00"),
        ("Europe/Berlin", "2027-03-22T08:00", "2027-03-29T07:00"),
        ("America/New_York", "2026-10-26T13:00", "2026-11-02T14:00"),
        ("America/New_York", "2027-03-08T14:00", "2027-03-15T13:00"),
    ],
)
async def test_nine_o_clock_stays_nine_o_clock_when_the_clocks_change(company, zone, due, then):
    due, then = (datetime.fromisoformat(value).replace(tzinfo=UTC) for value in (due, then))
    # The dates above are Mondays.
    await company.give(schedule_spec={"cron": "0 9 * * 1"}, timezone=zone, next_run_at=due)
    await company.times.create(run_record_id="monday", task_id="weekly", thread_id="t", scheduled_for=due + timedelta(seconds=4), trigger="scheduled", status="queued")
    ((_time, piece),) = await company.history()
    assert (piece.due_at.replace(tzinfo=UTC), (await company.task()).next_run_at.replace(tzinfo=UTC)) == (due, then)


# ── Files ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(("place", "reason"), [("its own", "source-missing"), ("nobody's", "source-not-shared")])
async def test_a_file_that_is_missing(company, place, reason):
    space_id = company.instance.home_id if place == "its own" else operation()
    await company.give(details={"sources": [{"kind": "space_file", "space_id": space_id, "path": "library/gone.txt"}]})
    await company.poll(2)
    ((time, _piece),) = await company.history()
    assert (time.status, time.error) == ("failed", reason)
    await company.nothing_is_left()


@pytest.mark.asyncio
@pytest.mark.parametrize(("settled", "ended"), [("succeeded", "success"), ("cancelled", "failed"), ("failed", "failed"), ("uncertain", "running")])
async def test_a_time_holds_its_place_until_its_attempt_is_settled(company, settled, ended):
    await company.give()
    await company.poll(2)
    ((time, _piece),) = await company.history()
    assert time.status == "running"
    if settled == "uncertain":
        await company.write(AgentWorkAttemptRow, AgentWorkAttemptRow.settled_at.is_(None), status="uncertain")
    else:
        await company.settle(settled)
    await company.poll()
    ((time, _piece),) = await company.history()
    assert (time.status, time.finished_at is None) == (ended, ended == "running")


@pytest.mark.asyncio
async def test_a_date_that_comes_while_a_time_waits_is_not_lost(company, monkeypatch):
    """The next date moves when a time enters the queue, never when it leaves it."""
    await company.give()
    _no_room(company, monkeypatch, ResidentBusy("Analyst"))
    await company.poll()
    await company.come_due()
    await company.poll()
    assert [time.status for time, _ in await company.history()] == ["running", "skipped"]
    await company.settle()
    await company.poll()
    assert [time.status for time, _ in await company.history()] == ["success", "skipped"]


@pytest.mark.asyncio
async def test_a_damaged_time_does_not_stop_the_others(company):
    await company.give()
    await company.poll()
    await company.settle()
    whole = company.worker._pieces().__class__._follow

    async def follow(self, occurrence_id, **options):
        if occurrence_id == "broken":
            raise RuntimeError("damaged")
        return await whole(self, occurrence_id, **options)

    company.monkeypatch.setattr(company.worker._pieces().__class__, "_follow", follow)
    await company.give("other", next_run_at=datetime.now(UTC) + timedelta(days=1))
    await company.times.create(run_record_id="broken", task_id="other", thread_id="t", scheduled_for=datetime.now(UTC) - timedelta(days=1), trigger="scheduled", status="queued")
    await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.id == "broken", status="running")
    await company.poll()
    assert [time.status for time, _ in await company.history()] == ["success"]
