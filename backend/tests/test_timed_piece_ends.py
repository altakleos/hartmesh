"""How a time of a synth's task ends, and what happens when it takes too long.

The end is read from the synth's own records on every poll. Here the work ends
as it does in the worker of a run: through ``WorkExecution``.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from _storage_spaces_test_support import ALICE, BOB, operation
from pydantic import ValidationError
from test_agent_instances import instances as instances
from test_agent_work_records import command
from test_agent_work_records import work as work
from test_synth_worker import CUTS, RUN, Killed, _no_room
from test_synth_worker import company as company
from test_work_execution import execution as execution
from test_work_execution import run_record

from app.gateway.synth_worker import SynthWorker
from app.gateway.work_execution import activate_work
from app.telegram_bots.authority import internal_request
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import ResidentBusy, ResidentFilesFull
from deerflow.agent_instances.conversations import AgentConversations
from deerflow.agent_instances.ownership import hand_over
from deerflow.agent_instances.timed_pieces import TimedPieces
from deerflow.agent_instances.work_execution import WorkExecution
from deerflow.agent_instances.work_execution_contract import ActivateWork, ReportWork
from deerflow.config.scheduler_config import SchedulerConfig
from deerflow.mcp.service_questions import unattended_stop_reason
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.runtime.run_origin import make_origin
from deerflow.runtime.runs.store.memory import MemoryRunStore

LIMIT = 600
QUESTION = dict(action="request_input", statement="Which week?", purpose="information", reason="The task does not say", expected_response="A date")
RESULT = dict(action="outcome", statement="The report is written.")


class Work:
    """The work on one piece, seen from the run that does it."""

    def __init__(self, company, scope, thread_id) -> None:
        self.company, self.scope, self.thread_id = company, scope, thread_id

    async def execution(self):
        return await AgentConversations(self.company.service.agents).execution(actor=ALICE, thread_id=self.thread_id, work=self.scope)

    async def now(self):
        return await self.company.service.work.get(actor=ALICE, instance_id=self.company.instance.id, work_id=self.scope.work_id)

    async def report(self, **report):
        execution = await self.execution()
        (attempt,) = await self.company.rows(AgentWorkAttemptRow, AgentWorkAttemptRow.id == self.scope.attempt_id)
        run = SimpleNamespace(**vars(run_record(execution, self.scope, status="running")) | {"run_id": attempt.run_id})
        await self.scope.bind(execution, run, execution.thread_incarnation)
        current = (await self.scope.context(execution))["work"]
        await self.scope.report(execution, ReportWork(operation_id=operation(), expected_revision=current["revision"], **report))

    async def order(self, action, **fields):
        current = await self.now()
        if action == "stop":
            fields["attempt_id"] = self.scope.attempt_id
        await self.company.service.work.command(actor=ALICE, instance_id=self.company.instance.id, work_id=self.scope.work_id, request=command(current, action, **fields), can_stop=True)

    async def end(self, status="success", *, settled=True, execution=None, **record):
        (attempt,) = await self.company.rows(AgentWorkAttemptRow, AgentWorkAttemptRow.id == self.scope.attempt_id)
        run = SimpleNamespace(run_id=attempt.run_id, thread_id=attempt.thread_id, user_id="alice", status=status, ownership_lost=False, stop_reason=None)
        vars(run).update(record)
        return await self.scope.finish(execution or await self.execution(), run, settled=settled)

    async def contain(self, reason="run-orphaned"):
        return await self.company.service.settle_contained(instance_id=self.company.instance.id, host_id="this-host", reason=reason, attachment_id=None, unstarted_after=0, live_run_ids=frozenset())


@pytest.fixture
def works(company, monkeypatch):
    """The work of every start, in order."""
    from app.gateway import services

    started, whole = [], services.start_run

    async def launch(body, thread_id, request, **kwargs):
        started.append(Work(company, kwargs["work_attempt"], thread_id))
        return await whole(body, thread_id, request, **kwargs)

    monkeypatch.setattr("app.gateway.services.start_run", launch)
    start_gateway = company.start_gateway

    def again(**options):
        service = start_gateway(**options)
        nonlocal whole
        whole = services.start_run
        monkeypatch.setattr("app.gateway.services.start_run", launch)
        return service

    company.start_gateway = again
    return started


def limited(company, seconds=LIMIT):
    """A Gateway that lets a time work so long, and the runs it asked to stop."""
    asked = []
    company.start_gateway()
    company.worker = SynthWorker(company.app, limit_seconds=seconds)
    company.scheduler._workers = tuple(company.worker if isinstance(worker, SynthWorker) else worker for worker in company.scheduler._workers)

    async def stop(run_id):
        asked.append(run_id)

    company.worker.stop = stop
    return asked


async def began(company, ago):
    await company.write(AgentWorkAttemptRow, AgentWorkAttemptRow.settled_at.is_(None), created_at=datetime.now(UTC) - timedelta(seconds=ago))


async def ended(company, task="weekly"):
    time, piece = (await company.history(task))[-1]
    return time.status, piece.outcome


# ── What the synth's records say, and how the time ends ───────────────────


async def _result(work):
    await work.report(**RESULT)
    await work.end()


async def _result_after_a_service_asked(work):
    await work.report(**RESULT)
    await work.end(stop_reason=unattended_stop_reason("Notes"))


async def _question(work):
    await work.report(**QUESTION)
    await work.end()


async def _question_then_error(work):
    await work.report(**QUESTION)
    await work.end("error")


async def _question_then_restart(work):
    await work.report(**QUESTION)
    await work.contain()


async def _stopped(work):
    await work.order("stop")
    await work.end("interrupted", execution=await work.execution())


async def _changed(work):
    execution = await work.execution()
    await work.order("edit", objective="Write it on one page")
    await work.end("interrupted", execution=execution)


async def _withdrawn(work):
    execution = await work.execution()
    await work.order("cancel")
    await work.end("interrupted", execution=execution)


async def _paused(work):
    execution = await work.execution()
    await work.company.write(AgentInstanceRow, AgentInstanceRow.id == work.company.instance.id, generation=AgentInstanceRow.generation + 1)
    await work.end("interrupted", execution=execution)


async def _paused_and_settled_by_the_host(work):
    await work.company.write(AgentInstanceRow, AgentInstanceRow.id == work.company.instance.id, generation=AgentInstanceRow.generation + 1)
    await work.contain()


async def _nothing_said(work):
    await work.end()


async def _model_error(work):
    await work.end("error")


async def _host_ended_the_run(work):
    await work.end("interrupted")


async def _gateway_gone(work):
    await work.contain()


ENDS = {
    "a result": (_result, "success", "result"),
    "a result after a service asked for approval": (_result_after_a_service_asked, "success", "result"),
    "a question": (_question, "success", "question"),
    "a question before an error": (_question_then_error, "success", "question"),
    "a question before a restart": (_question_then_restart, "success", "question"),
    "stopped by a person": (_stopped, "interrupted", "stopped"),
    "changed by a person": (_changed, "interrupted", "stopped"),
    "withdrawn by a person": (_withdrawn, "interrupted", "stopped"),
    "the synth was paused": (_paused, "failed", "paused"),
    "the synth was paused and the host settled it": (_paused_and_settled_by_the_host, "failed", "paused"),
    "no word about a result": (_nothing_said, "failed", "no_report"),
    "an error": (_model_error, "failed", "error"),
    "ended by the host": (_host_ended_the_run, "failed", "error"),
    "the Gateway was gone": (_gateway_gone, "failed", "error"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ENDS)
async def test_a_time_ends_as_its_work_did(company, works, case):
    end, status, outcome = ENDS[case]
    await company.give()
    await company.poll()
    assert await ended(company) == ("running", None)
    await end(works[0])
    await company.poll()
    assert await ended(company) == (status, outcome)
    ((time, _piece),) = await company.history()
    assert (time.error is None) == (status == "success")
    task = await company.task()
    assert (task.status, task.next_run_at is not None) == ("enabled", True)


@pytest.mark.asyncio
async def test_a_result_that_waits_for_review_is_a_result(company, works):
    await company.once()
    await company.poll()
    await _result(works[0])
    assert (await works[0].now())["status"] == "submitted"
    await company.poll()
    assert await ended(company, "once") == ("success", "result")


@pytest.mark.asyncio
@pytest.mark.parametrize("opened", [False, True])
async def test_work_goes_on_when_the_synth_is_handed_over(company, works, opened):
    """It was started for the owner before, who may still use the synth but reads the task no more if it is closed."""
    await company.give(details={"open_to_everyone": opened})
    await company.poll()
    await hand_over(company.service.agents, actor=ALICE, instance_id=company.instance.id, operation_id=operation(), owner_id="bob")
    await _result(works[0])
    await company.poll()
    assert await ended(company) == ("success", "result")
    record = await company.service.work.get(actor=BOB, instance_id=company.instance.id, work_id=works[0].scope.work_id)
    assert (record["status"], record["outcome"]["statement"]) == ("completed", RESULT["statement"])


@pytest.mark.asyncio
async def test_what_a_person_does_afterwards_does_not_change_how_it_ended(company, works):
    """A poll can come late: after a longer pause of the Gateway, too."""
    await company.give()
    await company.poll()
    await _result(works[0])
    await works[0].order("reopen", note="Once more")
    await company.poll()
    assert await ended(company) == ("success", "result")


@pytest.mark.asyncio
@pytest.mark.parametrize("end", [_model_error, _host_ended_the_run, _gateway_gone])
async def test_a_synth_paused_afterwards_does_not_change_how_it_ended(company, works, end):
    await company.give()
    await company.poll()
    await end(works[0])
    await company.write(AgentInstanceRow, AgentInstanceRow.id == company.instance.id, generation=AgentInstanceRow.generation + 1, status="suspended")
    await company.poll()
    assert await ended(company) == ("failed", "error")


@pytest.mark.asyncio
async def test_a_synth_that_was_paused_and_is_back_was_paused_all_the_same(company, works):
    await company.give()
    await company.poll()
    (before,) = await company.rows(AgentInstanceRow, AgentInstanceRow.id == company.instance.id)
    await _paused(works[0])
    await company.write(AgentInstanceRow, AgentInstanceRow.id == company.instance.id, generation=before.generation)
    await company.poll()
    assert await ended(company) == ("failed", "paused")


@pytest.mark.asyncio
async def test_a_question_frees_the_place_for_another_task(company, works):
    await company.give()
    await company.poll()
    await company.give("mine", context_mode=RUN)
    await company.poll()
    assert company.chats == []
    await _question(works[0])
    await company.poll()
    assert company.chats == ["mine"]
    assert await ended(company) == ("success", "question")


@pytest.mark.asyncio
async def test_an_uncertain_end_keeps_the_place_until_it_is_settled(company, works):
    await company.give()
    await company.poll()
    await works[0].end("interrupted", settled=False)
    await company.give("mine", context_mode=RUN)
    await company.poll(2)
    assert (await ended(company), company.chats) == (("running", None), [])
    await works[0].contain()
    await company.poll()
    assert (await ended(company), company.chats) == (("failed", "error"), ["mine"])


@pytest.mark.asyncio
async def test_a_time_that_never_started_says_why(company, monkeypatch):
    await company.give()
    _no_room(company, monkeypatch, ResidentFilesFull("Analyst"), ResidentBusy("Analyst"))
    await company.poll()
    assert await ended(company) == ("failed", "could_not_start")

    await company.come_due()
    await company.poll()
    assert await ended(company) == ("queued", None)
    await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.status == "queued", created_at=datetime.now(UTC) - timedelta(days=1))
    await company.poll()
    assert {(time.status, piece.outcome) for time, piece in await company.history()} == {("failed", "could_not_start"), ("failed", "waited_too_long")}


@pytest.mark.asyncio
async def test_starts_that_were_all_lost_are_an_error_of_the_work(company, monkeypatch):
    await company.give()
    for _ in range(3):
        with monkeypatch.context() as patched:
            CUTS["the attempt is written"](patched)
            with pytest.raises(Killed):
                await company.poll()
        await company.settle("failed", contained_reason="run-never-started")
        await company.leases_run_out()
        company.start_gateway()
    await company.poll()
    assert await ended(company) == ("failed", "error")


# ── The time limit ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_past_its_limit_the_work_is_stopped_and_the_time_says_so(company, works):
    """The host stops it: nobody's right to cancel a run is asked."""
    await company.give()
    await company.poll()
    asked = limited(company)
    await began(company, LIMIT - 60)
    await company.poll()
    assert (asked, (await company.history())[0][1].limit_at) == ([], None)

    await began(company, LIMIT + 1)
    await company.poll()
    ((time, piece),) = await company.history()
    assert (asked, time.status, piece.limit_seconds) == ([time.run_id], "running", LIMIT)
    assert piece.limit_at is not None

    assert await works[0].end("interrupted") == "failed"
    (attempt,) = await company.rows(AgentWorkAttemptRow)
    assert (attempt.status, attempt.contained_reason) == ("failed", "time-limit")
    await company.poll()
    assert await ended(company) == ("failed", "time_limit")


@pytest.mark.asyncio
async def test_the_stop_is_asked_for_four_times_and_the_place_stays_taken(company, works, monkeypatch):
    await company.give()
    await company.poll()
    asked = limited(company)

    async def stop(run_id):
        asked.append(run_id)
        raise RuntimeError("nobody answers")

    company.worker.stop = stop
    await began(company, LIMIT + 1)
    start = datetime.now(UTC)
    seen = []
    for seconds in (0, 3, 6, 15, 22, 30, 53, 120, 3600):
        await company.scheduler.run_once(now=start + timedelta(seconds=seconds))
        seen.append(len(asked))
    assert seen == [1, 1, 2, 2, 3, 3, 4, 4, 4]
    assert await ended(company) == ("running", None)


@pytest.mark.asyncio
async def test_without_a_limit_and_after_a_stop_nothing_is_limited(company, works):
    await company.give()
    await company.poll()
    await began(company, 90_000)
    await company.poll()
    assert (await company.history())[0][1].limit_at is None

    asked = limited(company)
    await works[0].order("stop")
    await company.poll()
    assert (asked, (await company.history())[0][1].limit_at) == ([], None)


@pytest.mark.asyncio
async def test_a_start_whose_run_never_came_does_not_use_up_the_limit_of_the_next(company, works):
    await company.give()
    company.refusals.append(ResidentBusy("Analyst"))
    await company.poll()
    company.refusals.clear()
    asked = limited(company)
    await began(company, LIMIT + 1)
    await company.poll()
    ((time, piece),) = await company.history()
    assert (asked, time.status, piece.limit_at) == ([], "running", None)

    await company.settle("failed", contained_reason="run-never-started")
    await company.poll(2)
    ((time, piece),) = await company.history()
    assert (asked, time.status, piece.starts, piece.limit_at, len(company.launched)) == ([], "running", 1, None, 1)


@pytest.mark.asyncio
async def test_a_run_that_is_over_is_not_too_late_because_its_end_is_not_written_yet(company, works):
    await company.give()
    await company.poll()
    await works[0].report(**RESULT)
    asked = limited(company)
    await began(company, LIMIT + 1)
    ((time, _piece),) = await company.history()
    async with company.sf() as session, session.begin():
        session.add(RunRow(run_id=time.run_id, thread_id=time.thread_id, user_id="alice", status="success"))
    await company.poll()
    await works[0].end()
    await company.poll()
    assert (asked, await ended(company)) == ([], ("success", "result"))


@pytest.mark.asyncio
async def test_a_result_that_was_there_first_wins(company, works):
    await company.give()
    await company.poll()
    asked = limited(company)
    await began(company, LIMIT + 1)
    await _result(works[0])
    await company.poll()
    assert (asked, await ended(company)) == ([], ("success", "result"))


@pytest.mark.asyncio
@pytest.mark.parametrize("cut", ["before the stop", "after the stop"])
async def test_the_limit_is_known_wherever_the_process_ends(company, works, cut):
    await company.give()
    await company.poll()
    asked = limited(company)

    async def stop(run_id):
        if cut == "after the stop":
            asked.append(run_id)
        raise Killed

    company.worker.stop = stop
    await began(company, LIMIT + 1)
    with pytest.raises(Killed):
        await company.poll()
    assert await ended(company) == ("running", None)

    company.start_gateway()
    await works[0].contain()
    (attempt,) = await company.rows(AgentWorkAttemptRow)
    assert attempt.contained_reason == "time-limit"
    (event,) = await company.rows(AgentWorkEventRow, AgentWorkEventRow.action == "attempt_contained")
    assert event.request["reason"] == "time-limit"
    await company.poll()
    assert await ended(company) == ("failed", "time_limit")


@pytest.mark.asyncio
async def test_a_piece_that_is_resumed_has_no_limit(company, works):
    await company.give()
    await company.poll()
    asked = limited(company)
    await began(company, LIMIT + 1)
    await company.poll()
    await works[0].end("interrupted")
    await company.poll()
    assert len(asked) == 1

    company.runs = MemoryRunStore()
    asked = limited(company)
    current = await works[0].now()
    body = ActivateWork(operation_id=operation(), expected_revision=current["revision"], expected_assignment_revision=current["assignment_revision"])
    request = internal_request(company.app, "alice")
    request.state.run_origin = make_origin("schedule")
    await activate_work(request, instance_id=company.instance.id, work_id=works[0].scope.work_id, body=body)
    await began(company, 90_000)
    await company.poll()
    assert asked == []
    assert await works[1].end("error") == "failed"
    second = (await company.rows(AgentWorkAttemptRow, AgentWorkAttemptRow.id == works[1].scope.attempt_id))[0]
    assert second.contained_reason is None
    assert await ended(company) == ("failed", "time_limit")


@pytest.mark.asyncio
async def test_the_limit_and_the_end_do_not_cross(company, works):
    """Whichever commits first decides; the other one sees it."""
    await company.give()
    await company.poll()
    limited(company)
    await works[0].report(**RESULT)
    await began(company, LIMIT + 1)
    await asyncio.gather(company.poll(), works[0].end())
    await company.poll()
    (attempt,) = await company.rows(AgentWorkAttemptRow)
    ((time, piece),) = await company.history()
    if piece.limit_at is None:
        assert (attempt.status, piece.outcome, time.status) == ("succeeded", "result", "success")
    else:
        assert (attempt.contained_reason, piece.outcome, time.status) == ("time-limit", "time_limit", "failed")


@pytest.mark.asyncio
async def test_an_end_that_comes_while_the_limit_is_written_waits_for_it(company, works, monkeypatch):
    """The limit is decided on an attempt that still works: its end must not commit in between."""
    await company.give()
    await company.poll()
    limited(company)
    await began(company, LIMIT + 1)
    looked, go_on = asyncio.Event(), asyncio.Event()

    async def still_works(_session, _attempt):
        looked.set()
        await go_on.wait()
        return False

    monkeypatch.setattr(TimedPieces, "_run_is_over", staticmethod(still_works))
    poll = asyncio.create_task(company.poll())
    await looked.wait()
    end = asyncio.create_task(works[0].end("error"))
    await asyncio.sleep(0.3)
    go_on.set()
    await asyncio.gather(poll, end)
    await company.poll()
    (attempt,) = await company.rows(AgentWorkAttemptRow)
    assert (attempt.contained_reason, await ended(company)) == ("time-limit", ("failed", "time_limit"))


@pytest.mark.asyncio
async def test_a_limit_that_comes_while_the_end_is_written_is_too_late(company, works, monkeypatch):
    await company.give()
    await company.poll()
    asked = limited(company)
    await works[0].report(**RESULT)
    await began(company, LIMIT + 1)
    decided, go_on, whole = asyncio.Event(), asyncio.Event(), WorkExecution._event

    async def slow(self, *args, **kwargs):
        decided.set()
        await go_on.wait()
        return await whole(self, *args, **kwargs)

    monkeypatch.setattr(WorkExecution, "_event", slow)
    end = asyncio.create_task(works[0].end())
    await decided.wait()
    poll = asyncio.create_task(company.poll())
    await asyncio.sleep(0.3)
    go_on.set()
    await asyncio.gather(poll, end)
    await company.poll()
    ((_time, piece),) = await company.history()
    assert (asked, piece.limit_at, await ended(company)) == ([], None, ("success", "result"))


@pytest.mark.asyncio
async def test_with_the_gate_closed_the_end_of_work_asks_nothing_about_tasks(company, works, monkeypatch):
    await company.give()
    await company.poll()
    await company.write(ScheduledTaskPieceRow, limit_at=datetime.now(UTC))
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    await works[0].end("interrupted")
    (attempt,) = await company.rows(AgentWorkAttemptRow)
    assert (attempt.status, attempt.contained_reason) == ("cancelled", None)


def test_the_setting_is_beside_the_assistants_and_leaves_it_alone():
    assert SchedulerConfig().synth_max_run_seconds is None
    config = SchedulerConfig(synth_max_run_seconds=3600)
    assert (config.synth_max_run_seconds, config.max_run_seconds) == (3600, None)
    for wrong in (299, 86_401, True):
        with pytest.raises(ValidationError):
            SchedulerConfig(synth_max_run_seconds=wrong)
    example = yaml.safe_load((Path(__file__).parents[2] / "config.example.yaml").read_text(encoding="utf-8"))
    assert "synth_max_run_seconds" not in example["scheduler"]
    # The scheduler's own limit fails a time at once: a synth's is never under it.
    assert SynthWorker.max_run_seconds is None
