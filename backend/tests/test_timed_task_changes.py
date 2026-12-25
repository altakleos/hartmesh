"""Asking for changes to what a task at set times reported, although nobody has to review it."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_synth_worker import _no_room
from test_synth_worker import company as company
from test_synth_worker import open_tasks as open_tasks
from test_timed_piece_ends import QUESTION
from test_timed_piece_ends import works as works
from test_timed_piece_skips import answer, question_of, resume
from test_timed_task_acts import STRANGER, TASKS, ahead, said, when
from test_timed_task_acts import act as act
from test_timed_task_acts import ask as ask
from test_timed_task_attention import _new_process, next_time, reports
from test_timed_task_attention import opened as opened
from test_timed_task_attention import waits as waits
from test_timed_task_owners import give_to
from test_timed_task_views import read as read
from test_work_execution import execution as execution

from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import Refusal, ResidentBusy
from deerflow.agent_instances.human_input import HumanInput
from deerflow.agent_instances.human_input_contract import CreateRequest
from deerflow.agent_instances.work import AgentWork
from deerflow.persistence.agent_instances.human_input import HumanInputResponseRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import Held
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("open_tasks")]
NEWER = "A newer result has come since. Ask for changes to that one."
WORKING = "The task has run again since and is being worked on. Wait for the new result."
AGAIN = "The task is about to run again. Wait for the new result."


@pytest.fixture
def wish(company, ask):
    """Ask for changes to a piece as the page does."""

    async def asked(work, *, by=ALICE, **changes):
        (row,) = await company.rows(AgentWorkRow, AgentWorkRow.id == work.scope.work_id)
        body = {"operation_id": operation(), "action": "changes_requested", "note": "Shorter", "expected_revision": row.revision, "expected_assignment_revision": row.assignment_revision}
        return await ask("POST", f"{address(company, work)}/commands", by=by, **body | changes)

    return asked


def address(company, work):
    return f"/api/agent-instances/{company.instance.id}/work/{work.scope.work_id}"


async def reported(company, works, read, number=0):
    """Every report in the history of a piece, newest first."""
    said = []
    for event in (await read(address(company, works[number]) + "/history"))["events"]:
        outcome = event["record"]["outcome"]
        if outcome is not None and outcome["statement"] not in said:
            said.append(outcome["statement"])
    return said


async def one_result(company, works):
    await company.give()
    await company.poll()
    await reports(works[0], statement="The first report")
    await company.poll()


async def test_the_newest_result_is_worked_on_again_and_reports_anew(company, works, read, waits, opened, wish):
    await one_result(company, works)
    first = (await read(f"{TASKS}/weekly"))["key"]
    await opened(first)

    answered = await wish(works[0])
    assert answered.status_code == 200, answered.text
    assert (answered.json()["status"], answered.json()["outcome"]) == ("open", None)
    task = await read(f"{TASKS}/weekly")
    assert (task["state"], task["waits_for"], await waits()) == ("changes", "alice", [])
    assert await reported(company, works, read) == ["The first report"]

    # Twice the time comes while nobody resumes it: one skip, counted.
    for _ in range(2):
        await company.come_due()
        await company.poll()
    _first, (time, beside) = await company.history()
    assert (time.status, beside.outcome, beside.skipped, beside.held_by) == ("skipped", "changes", 2, works[0].scope.work_id)

    await resume(works[0])
    assert works[1].scope.work_id == works[0].scope.work_id and works[1].thread_id == works[0].thread_id
    await works[1].report(action="progress", statement="Shortening it")
    context = await works[1].scope.context(await works[1].execution())
    assert context["changes_requested"]["note"] == "Shorter"
    assert (await read(f"{TASKS}/weekly"))["state"] == "working"
    assert await reported(company, works, read) == ["The first report"], "it can be read while the synth works"
    await company.come_due()
    await company.poll()
    assert [piece.outcome for _, piece in (await company.history())[1:]] == ["changes", "working"]

    await reports(works[1], statement="The second report")
    task = await read(f"{TASKS}/weekly")
    assert (task["state"], task["piece"]["outcome"]["statement"], task["piece"]["review_required"]) == ("result", "The second report", False)
    assert task["key"] != first and await waits() == [("result", "result")]
    assert await reported(company, works, read) == ["The second report", "The first report"]
    # The task goes on as ever.
    await next_time(company)
    assert len(await company.made()) == 2


async def test_the_same_request_again_gets_its_first_answer(company, works, wish):
    await one_result(company, works)
    (row,) = await company.rows(AgentWorkRow, AgentWorkRow.id == works[0].scope.work_id)
    same = {"operation_id": operation(), "expected_revision": row.revision, "expected_assignment_revision": row.assignment_revision}
    first, second = await wish(works[0], **same), await wish(works[0], **same)
    assert (first.status_code, second.status_code, second.json()["revision"]) == (200, 200, first.json()["revision"])


# ── Who, and which ────────────────────────────────────────────────────────


async def test_only_the_present_owner_asks(company, works, wish):
    await one_result(company, works)
    assert said(await wish(works[0], by=BOB)) == (403, "not-giver")
    assert (await wish(works[0], by=STRANGER)).status_code == 404
    await give_to(company, company.instance, "bob")
    assert (await wish(works[0])).status_code in {403, 404}
    assert (await works[0].company.rows(AgentWorkRow, AgentWorkRow.id == works[0].scope.work_id))[0].status == "completed"
    assert (await wish(works[0], by=BOB)).status_code == 200


async def test_older_results_are_only_for_reading(company, works, read, wish):
    await one_result(company, works)
    await next_time(company)
    # The next piece is worked on, and then has its own result.
    for told in (WORKING, NEWER):
        refused = await wish(works[0])
        assert said(refused) == (409, "newer-piece") and refused.json()["detail"] == told
        await company.poll()
        if (await works[1].now())["status"] == "open":
            await reports(works[1])
    assert await reported(company, works, read) == ["The first report"]
    assert (await wish(works[1])).status_code == 200


async def _asked(work, **changes):
    await work.report(**QUESTION | changes)
    await work.end()


async def _answered(work):
    await _asked(work)
    await answer(work)


async def _changes(work):
    await reports(work)
    await work.order("changes_requested", note="Longer")


async def _failed(work):
    await work.end("error")


async def _stopped(work):
    await work.order("stop")
    await work.end("interrupted")


async def _cancelled(work):
    await _failed(work)
    await work.order("cancel")


WAITS_FOR_RESUME = "The task has run again since and waits for “Resume”. Go on with the newer one."
FAILED = "The task has run again since and did not finish. Resume that one, or run the task again."
STOPPED = "The task has run again since and was stopped. Run it again if you still need a result."
SINCE = {
    "it asks": (_asked, "question", "The task has run again since and asks a question. Answer that one first."),
    "it was answered": (_answered, "resume", WAITS_FOR_RESUME),
    "changes are wanted": (_changes, "resume", WAITS_FOR_RESUME),
    "it failed": (_failed, "unfinished", FAILED),
    "it was stopped": (_stopped, "stopped", STOPPED),
    "it was closed": (_cancelled, "stopped", STOPPED),
}


@pytest.mark.parametrize("since", SINCE)
async def test_the_refusal_says_how_the_newer_piece_stands(company, works, wish, since):
    happens, because, told = SINCE[since]
    await one_result(company, works)
    await next_time(company)
    await happens(works[1])
    for _ in range(2):
        refused = (await wish(works[0])).json()
        assert (refused["reason"], refused["because"], refused["detail"]) == ("newer-piece", because, told)
        await company.poll()


async def test_a_newer_result_that_takes_no_changes_is_to_be_reopened(company, works, act, wish):
    await company.once()
    await company.poll()
    await reports(works[0])
    await company.poll()
    assert (await act("run", "once")).status_code == 200
    await company.poll()
    await company.write(AgentWorkRow, AgentWorkRow.id == works[1].scope.work_id, review_required=False)
    await reports(works[1])
    refused = (await wish(works[0])).json()
    assert (refused["because"], refused["detail"]) == ("done", "A newer result has come since. Reopen that one if it has to change.")


@pytest.mark.parametrize("second", ["reported", "failed"])
async def test_a_piece_about_to_run_comes_before_what_the_newer_one_did(company, works, act, wish, monkeypatch, second):
    await company.once()
    await company.poll()
    await reports(works[0])
    await company.poll()
    assert (await act("run", "once")).status_code == 200
    await company.poll()
    await (reports(works[1]) if second == "reported" else _failed(works[1]))
    await company.poll()
    now = datetime.now(UTC)
    await company.write(ScheduledTaskRow, status="enabled", next_run_at=now, schedule_spec={"run_at": now.isoformat()})
    _no_room(company, monkeypatch, ResidentBusy("Analyst"))
    await company.poll()
    assert [time.status for time, _ in await company.history("once")][2:] == ["queued"]
    refused = await wish(works[0])
    assert (said(refused), refused.json()["detail"]) == ((409, "piece-working"), AGAIN)


async def _decides(work):
    row, current = await question_of(work), await work.now()
    basis = {"id": row.id, "revision": row.revision, "request_revision": row.request_revision, "response_ids": []}
    await work.order("decide", note="Take the first", blocker_id=current["blocker"]["id"], blocker_revision=current["blocker"]["revision"], request_basis=basis)


async def _asks_itself(work):
    """The owner writes a question of their own to the piece."""
    current = await work.now()
    words = dict(purpose="information", question="Which?", reason="Unknown", expected_response="A name")
    body = CreateRequest(operation_id=operation(), expected_work_revision=current["revision"], expected_assignment_revision=current["assignment_revision"], **words)
    await HumanInput(work.company.service.work).create(actor=ALICE, instance_id=work.company.instance.id, work_id=work.scope.work_id, request=body)


@pytest.mark.parametrize("moment", ["it waits", "it is being started", "it was made"])
@pytest.mark.parametrize("way", ["answer", "not known", "decide", "ask"])
async def test_nothing_is_taken_for_a_piece_nobody_can_resume(company, works, waits, monkeypatch, way, moment):
    """No time starts while a question is open. Should one have started all the same, an answer is refused, not lost."""
    monkeypatch.setattr(Held, "ends", lambda self, *, repeats: False)
    await company.once()
    await company.poll()
    if way == "ask":
        await works[0].end("error")
    else:
        await _asked(works[0], purpose="decision" if way == "decide" else "information")
    await company.poll()
    asks = [("request", None)] if way != "ask" else [("unfinished", "error")]
    assert await waits() == asks
    # It got a new date meanwhile, and that has come.
    now = datetime.now(UTC)
    await company.write(ScheduledTaskRow, status="enabled", next_run_at=now, schedule_spec={"run_at": now.isoformat()})
    if moment != "it was made":
        _no_room(company, monkeypatch, ResidentBusy("Analyst"))
    await company.poll()
    (_first, (time, beside)) = await company.history("once")
    assert (time.status, beside.work_id is None) == (("running", False) if moment == "it was made" else ("queued", True))
    if moment == "it is being started":
        await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.id == time.id, status="launching")
    before, events = await works[0].now(), len(await company.rows(HumanInputResponseRow))
    do = {"answer": answer, "not known": lambda work: answer(work, "cannot_provide"), "decide": _decides, "ask": _asks_itself}[way]
    with pytest.raises(Refusal) as refused:
        await do(works[0])
    gone = ("newer-piece", "The task has run again since, so nobody works on this earlier one any more.")
    assert (refused.value.reason, str(refused.value)) == (gone if moment == "it was made" else ("piece-working", AGAIN))
    assert (await works[0].now(), len(await company.rows(HumanInputResponseRow))) == (before, events)
    # A question that takes no answer does not wait for one.
    if way != "ask":
        assert await waits() == []
        request_id = (await question_of(works[0])).id
        read = await HumanInput(company.service.work).get(actor=ALICE, request_id=request_id)
        assert (read["can_answer"], read["can_decide"]) == (False, False)
    if moment == "it waits":
        # Given up before it made anything, it leaves this piece the newest.
        await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.id == time.id, status="failed")
        await do(works[0])


async def test_a_withdrawn_task_takes_no_changes(company, works, act, wish):
    await one_result(company, works)
    assert (await act("withdraw")).status_code == 200
    assert said(await wish(works[0])) == (409, "task-withdrawn")


@pytest.mark.parametrize("moment", ["it waits", "it is being started"])
@pytest.mark.parametrize("way", ["changes_requested", "reopen", "edit", "resume"])
async def test_a_task_for_one_time_that_runs_again_keeps_its_earlier_piece_as_it_is(company, works, act, monkeypatch, way, moment):
    """Its next piece starts whatever this one waits for, and then nobody could go on with this one."""
    await company.once()
    await company.poll()
    if way in {"changes_requested", "reopen"}:
        await reports(works[0])
    else:
        await works[0].end("error")
    await company.poll()
    if way == "reopen":
        await works[0].order("cancel")
    assert (await act("run", "once")).status_code == 200
    if moment == "it is being started":
        await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.status == "queued", status="launching")
    before = await works[0].now()
    fields = {"changes_requested": {"note": "Shorter"}, "reopen": {"note": "Once more"}, "edit": {"objective": "Write it on one page"}}.get(way, {})

    async def go_on():
        await (resume(works[0]) if way == "resume" else works[0].order(way, **fields))

    with pytest.raises(Refusal) as refused:
        await go_on()
    assert (refused.value.reason, str(refused.value)) == ("piece-working", AGAIN)
    assert await works[0].now() == before

    # Given up before it made anything, it leaves this piece the newest.
    await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.status.in_(("queued", "launching")), status="failed")
    await go_on()


async def test_new_words_reach_the_piece_that_is_about_to_run_and_no_earlier_one(company, works, act):
    await company.once()
    await company.poll()
    await works[0].end("error")
    await company.poll()
    assert (await act("run", "once")).status_code == 200
    changed = await act("change", "once", objective="Write it on one page")
    assert changed.status_code == 200, changed.text
    await company.poll()
    assert (await works[0].now())["objective"] != "Write it on one page"
    assert (await works[1].now())["objective"] == "Write it on one page"


async def test_the_next_result_of_a_task_for_one_time_takes_the_changes(company, works, act, wish):
    await company.once()
    await company.poll()
    await reports(works[0])
    await company.poll()
    assert (await act("run", "once")).status_code == 200
    assert said(await wish(works[0])) == (409, "piece-working")
    await company.poll()
    await reports(works[1])
    assert (await wish(works[1])).status_code == 200
    await resume(works[1])
    assert works[2].scope.work_id == works[1].scope.work_id


@pytest.mark.parametrize("first", ["the answer", "the new date"])
async def test_an_answer_and_a_new_date_go_on_together_in_either_order(company, works, act, read, waits, first):
    await company.once()
    await company.poll()
    await _asked(works[0])
    await company.poll()

    async def new_date():
        assert (await act("change", "once", **when(ahead(days=2)))).status_code == 200

    for step in (lambda: answer(works[0]), new_date) if first == "the answer" else (new_date, lambda: answer(works[0])):
        await step()
    assert (await read("/api/attention?view=answered"))["counts"] == {"pending": 0, "answered": 1}
    assert await waits(by=BOB) == []
    assert (await read("/api/attention?view=answered", by=BOB))["entries"] == []
    past = datetime.now(UTC) - timedelta(minutes=1)
    await company.write(ScheduledTaskRow, ScheduledTaskRow.id == "once", next_run_at=past, schedule_spec={"run_at": past.isoformat()})
    await _new_process(company)
    await company.poll(2)
    assert [work.scope.work_id for work in works] == [works[0].scope.work_id] * 2


@pytest.mark.parametrize("case", ["a task for one time", "an assignment without a time", "closed"])
async def test_every_other_result_without_a_review_refuses_as_before(company, works, wish, monkeypatch, case):
    if case == "a task for one time":
        await company.once()
        await company.poll()
        await company.write(AgentWorkRow, AgentWorkRow.id == works[0].scope.work_id, review_required=False)
        await reports(works[0])
    else:
        await one_result(company, works)
        if case == "closed":
            monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
        else:
            from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow

            await company.write(ScheduledTaskPieceRow, work_id=None)
    refused = await wish(works[0])
    assert (refused.status_code, refused.json()["detail"]) == (409, "This transition is unavailable for the current Work state")
    (row,) = await company.rows(AgentWorkRow, AgentWorkRow.id == works[0].scope.work_id)
    assert (row.status, row.review_state, row.outcome["statement"] != "") == ("completed", "reported", True)


# ── At the moment of the next time ────────────────────────────────────────


def held_open(monkeypatch, action):
    """Stops the transaction that writes this act just before its commit."""
    reached, go_on, whole = asyncio.Event(), asyncio.Event(), AgentWork._event

    async def written(self, session, actor, row, request, done):
        snapshot = await whole(self, session, actor, row, request, done)
        if done == action and not reached.is_set():
            reached.set()
            await go_on.wait()
        return snapshot

    monkeypatch.setattr(AgentWork, "_event", written)
    return reached, go_on


async def second_waits_for_first(reached, go_on, first, second):
    first = asyncio.create_task(first)
    await asyncio.wait_for(reached.wait(), 10)
    second = asyncio.create_task(second)
    await asyncio.sleep(0.3)
    assert not second.done()
    go_on.set()
    return await asyncio.gather(first, second, return_exceptions=True)


@pytest.mark.parametrize("moment", ["it comes due", "it leaves the queue"])
async def test_changes_asked_for_first_skip_the_time(company, works, monkeypatch, moment):
    await one_result(company, works)
    if moment == "it leaves the queue":
        _no_room(company, monkeypatch, ResidentBusy("Analyst"))
        await company.come_due()
        await company.poll()
        assert [time.status for time, _ in await company.history()] == ["success", "queued"]
    else:
        await company.come_due()
    reached, go_on = held_open(monkeypatch, "changes_requested")
    asked, polled = await second_waits_for_first(reached, go_on, works[0].order("changes_requested", note="Shorter"), company.poll())
    assert (asked, polled) == (None, None)
    await company.poll()
    _first, (time, piece) = await company.history()
    assert (time.status, piece.outcome, piece.skipped, piece.work_id) == ("skipped", "changes", 1, None)
    (only,) = await company.made()
    assert (only.id, only.status) == (works[0].scope.work_id, "open")


async def test_a_piece_made_first_refuses_the_changes(company, works, monkeypatch):
    await one_result(company, works)
    await company.come_due()
    company.runs = type(company.runs)()
    company.start_gateway()
    reached, go_on = held_open(monkeypatch, "delegate")
    polled, refused = await second_waits_for_first(reached, go_on, company.poll(), works[0].order("changes_requested", note="Shorter"))
    assert polled is None and isinstance(refused, Refusal) and (refused.reason, str(refused)) == ("newer-piece", WORKING)
    assert [(time.status, piece.outcome) for time, piece in await company.history()] == [("success", "result"), ("running", None)]
    assert sorted(piece.status for piece in await company.made()) == ["completed", "open"]
