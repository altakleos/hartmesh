"""A task for one time gets a new date while its work waits for a person.

With an answer or a wish for changes there, the date resumes that work, as the
owner's own "Resume" would. Without the answer the work goes on waiting.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from _storage_spaces_test_support import BOB, operation
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_synth_worker import CUTS, Killed, _no_room
from test_synth_worker import company as company
from test_telegram_task_times import queued
from test_telegram_task_times import telegram as telegram
from test_timed_piece_ends import QUESTION
from test_timed_piece_ends import works as works
from test_timed_piece_skips import answer, resume, status_of, storage
from test_timed_task_acts import TASKS, ahead, said, when
from test_timed_task_acts import act as act
from test_timed_task_acts import ask as ask
from test_timed_task_attention import _new_process, reports
from test_timed_task_attention import waits as waits
from test_timed_task_changes import _changes, _decides, held_open, second_waits_for_first
from test_timed_task_owners import give_to, shared, state
from test_timed_task_views import read as read
from test_work_execution import execution as execution

from app.gateway.work_execution import activate_work
from app.telegram_bots.authority import AccessOff, internal_request
from app.telegram_bots.task_time_notices import render_time
from deerflow.agent_instances.contract import AgentConflict, ResidentBusy
from deerflow.agent_instances.timed_pieces import TimedPieces, starts_again
from deerflow.agent_instances.work_execution import WorkExecution
from deerflow.agent_instances.work_execution_contract import ActivateWork
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.runtime.run_origin import make_origin

pytestmark = pytest.mark.asyncio


async def _asked(work, **changes):
    await work.report(**QUESTION | changes)
    await work.end()


async def _answered(work):
    await _asked(work)
    await answer(work)


async def _not_known(work):
    await _asked(work)
    await answer(work, "cannot_provide")


async def _decided(work):
    await _asked(work, purpose="decision")
    await _decides(work)


READY = {"answered": _answered, "not known": _not_known, "decided": _decided, "changes": _changes}


async def date_comes(company):
    """The new date its owner gave the task is here."""
    now = datetime.now(UTC)
    await company.write(ScheduledTaskRow, ScheduledTaskRow.id == "once", status="enabled", next_run_at=now, schedule_spec={"run_at": now.isoformat()})


async def ready(company, works, way="answered"):
    """The work of the first time waits for "Resume"."""
    await company.once()
    await company.poll()
    await READY[way](works[0])
    await company.poll()
    assert len(await company.history("once")) == 1
    await _new_process(company)


async def attempts(company):
    return await company.rows(AgentWorkAttemptRow, AgentWorkAttemptRow.work_id.in_([row.id for row in await company.made()]))


async def went_on_once(company, works):
    """The first work has a second attempt, the task no other work, no other time and no date."""
    (only,) = await company.made()
    assert only.id == works[0].scope.work_id
    assert len(await attempts(company)) == 2 and [work.scope.work_id for work in works] == [only.id] * 2
    assert len(await company.history("once")) == 1
    task = await company.task("once")
    assert (task.status, task.next_run_at, task.last_error, task.lease_owner) == ("completed", None, None, None)


# ── The date does what "Resume" does ──────────────────────────────────────


@pytest.mark.parametrize("way", READY)
async def test_the_date_resumes_the_work_that_waits_for_it(company, works, read, waits, way):
    await ready(company, works, way)
    await date_comes(company)
    await company.poll()
    await went_on_once(company, works)
    assert works[1].thread_id == works[0].thread_id
    assert (await read(f"{TASKS}/once"))["state"] == "working"
    await works[1].report(action="progress", statement="Going on")
    if way == "changes":
        assert (await works[1].scope.context(await works[1].execution()))["changes_requested"]["note"] == "Longer"
    if way in {"decided", "changes"}:
        await reports(works[1], statement="The second report")
    else:
        await works[1].end("error")
    await company.poll(2)
    task = await read(f"{TASKS}/once")
    # A question nobody could answer stays open, as after "Resume".
    assert task["state"] == {"answered": "error", "not known": "question"}.get(way, "review")
    assert len(await company.history("once")) == 1 and len(works) == 2


async def test_the_owner_sees_the_date_until_it_comes_and_none_after(company, works, act, read):
    await ready(company, works)
    assert (await act("change", "once", **when(ahead(days=2)))).status_code == 200
    before = await read(f"{TASKS}/once")
    assert (before["state"], before["next_run_at"] is not None) == ("answered", True)
    await date_comes(company)
    await company.poll()
    after = await read(f"{TASKS}/once")
    assert (after["state"], after["next_run_at"], after["status"]) == ("working", None, "completed")


async def test_after_a_hand_over_the_date_resumes_nothing_until_the_new_owner_says_so(company, works, act):
    company.instance = await shared(company)
    await ready(company, works)
    assert (await act("change", "once", **when(ahead(days=2)))).status_code == 200
    await give_to(company, company.instance, "bob")
    now = datetime.now(UTC)
    await company.write(ScheduledTaskRow, ScheduledTaskRow.id == "once", next_run_at=now, schedule_spec={"run_at": now.isoformat()})
    await company.poll(2)
    assert await state(company, "once") == ("bob", "paused", "new_owner", "alice")
    assert len(works) == len(await attempts(company)) == 1
    assert (await act("change", "once", by=BOB, **when(ahead(days=2)))).status_code == 200
    resumed = await act("resume", "once", by=BOB)
    assert resumed.status_code == 200, resumed.text
    assert (await company.task("once")).status == "enabled"
    await date_comes(company)
    await company.poll()
    await went_on_once(company, works)
    assert sorted(attempt.requester_id for attempt in await attempts(company)) == ["alice", "bob"]


async def test_a_repeating_task_skips_its_time_as_before(company, works):
    await company.give()
    await company.poll()
    await _answered(works[0])
    await _new_process(company)
    await company.come_due()
    await company.poll()
    _first, (time, piece) = await company.history()
    assert (time.status, piece.outcome, len(works)) == ("skipped", "answered", 1)
    await resume(works[0])
    assert (await company.task()).next_run_at is not None, "its next date stays"


async def test_words_changed_after_the_answer_are_the_ones_worked_on(company, works, act):
    """New words close the question, so nothing waits for "Resume" any more and the date starts the task anew."""
    await ready(company, works)
    assert (await act("change", "once", objective="Write it on one page", **when(ahead(days=2)))).status_code == 200
    await date_comes(company)
    await company.poll()
    assert len(await company.made()) == 2
    assert (await works[1].now())["objective"] == "Write it on one page"


# ── "Resume" before the date, or with it ──────────────────────────────────


@pytest.mark.parametrize("way", READY)
async def test_resume_before_the_date_leaves_no_date(company, works, act, way):
    await ready(company, works, way)
    assert (await act("change", "once", **when(ahead(days=2)))).status_code == 200
    assert (await company.task("once")).next_run_at is not None
    await resume(works[0])
    await went_on_once(company, works)


async def test_resume_of_work_that_did_not_finish_keeps_the_date(company, works, act):
    """Nobody answered anything there: the date was meant for another run."""
    await company.once()
    await company.poll()
    await works[0].end("error")
    await company.poll()
    assert (await act("change", "once", **when(ahead(days=2)))).status_code == 200
    await resume(works[0])
    assert (await company.task("once")).next_run_at is not None


@pytest.mark.parametrize("moment", ["it waits", "it is being started"])
async def test_resume_takes_the_place_of_a_time_that_has_come(company, works, monkeypatch, moment):
    await ready(company, works)
    await date_comes(company)
    _no_room(company, monkeypatch, ResidentBusy("Analyst"))
    await company.poll()
    (_first, (time, _piece)) = await company.history("once")
    assert time.status == "queued"
    if moment == "it is being started":
        await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.id == time.id, status="launching", lease_owner="somebody", lease_expires_at=datetime.now(UTC) + timedelta(minutes=2))
    await resume(works[0])
    await went_on_once(company, works)
    await company.leases_run_out()
    await company.poll(2)
    await went_on_once(company, works)


async def test_the_date_and_resume_at_once_with_the_date_first(company, works, monkeypatch):
    await ready(company, works)
    await date_comes(company)
    reached, go_on = held_open(monkeypatch, "activate")
    current = await works[0].now()

    async def pressed():
        body = ActivateWork(operation_id=operation(), expected_revision=current["revision"], expected_assignment_revision=current["assignment_revision"])
        request = internal_request(company.app, "alice")
        request.state.run_origin = make_origin("schedule")
        await activate_work(request, instance_id=company.instance.id, work_id=works[0].scope.work_id, body=body)

    polled, refused = await second_waits_for_first(reached, go_on, company.poll(), pressed())
    assert polled is None and isinstance(refused, AgentConflict) and refused.reason == "work-changed"
    await went_on_once(company, works)


async def test_the_date_and_resume_at_once_with_resume_first(company, works, monkeypatch):
    await ready(company, works)
    await date_comes(company)
    reached, go_on = held_open(monkeypatch, "activate")
    # ``resume`` begins a new process: its poll is the one that comes second.
    resumed = asyncio.create_task(resume(works[0]))
    await asyncio.wait_for(reached.wait(), 10)
    polled = asyncio.create_task(company.poll())
    # It waits for the task or passes over it, as the database does with a locked one.
    await asyncio.sleep(0.3)
    go_on.set()
    assert await asyncio.gather(resumed, polled, return_exceptions=True) == [None, None]
    await company.poll()
    await went_on_once(company, works)


async def test_two_gateways_resume_it_once(company, works):
    await ready(company, works)
    await date_comes(company)
    first, second = company.scheduler, company.start_gateway()
    await asyncio.gather(*(gateway.run_once(now=datetime.now(UTC)) for gateway in (first, second)))
    await company.poll()
    await went_on_once(company, works)


# ── The question is still open ────────────────────────────────────────────


async def test_without_an_answer_the_work_goes_on_waiting_and_the_owner_is_told(company, works, telegram, read, waits):
    await company.once()
    await company.poll()
    await _asked(works[0])
    await company.poll()
    await _new_process(company)
    await date_comes(company)
    await company.poll(2)
    _first, (time, piece) = await company.history("once")
    assert (time.status, piece.outcome, piece.held_by, piece.skipped, piece.work_id) == ("skipped", "question", works[0].scope.work_id, 1, None)
    task = await company.task("once")
    assert (task.status, task.next_run_at, task.last_error) == ("completed", None, None)
    assert (len(works), (await read(f"{TASKS}/once"))["state"], await waits()) == (1, "question", [("request", None)])

    (row,) = await queued(telegram)
    assert row.payload["task_time"] == time.id
    text = await told(company, telegram, row)
    assert text == f'Skipped: "once"\n{company.instance.name} is still waiting for your answer from today.'

    # The answer goes on with it, when somebody resumes it.
    await answer(works[0])
    await company.poll()
    assert len(works) == 1
    await resume(works[0])
    assert len(works) == 2


async def told(company, telegram, row):
    await telegram.settings.update("alice", timezone="UTC")
    services = SimpleNamespace(settings=telegram.settings, links=SimpleNamespace(session_factory=company.sf))
    return await render_time(services, telegram.link, row.parts[0]["source_ref"], now=datetime.now(UTC), plain=True)


# ── It cannot go on now ───────────────────────────────────────────────────


async def test_without_room_it_waits_and_goes_on_later(company, works, monkeypatch, read):
    await ready(company, works)
    before = await works[0].now()
    await date_comes(company)
    _no_room(company, monkeypatch, ResidentBusy("Analyst"), ResidentBusy("Analyst"))
    await company.poll(2)
    (_first, (time, piece)) = await company.history("once")
    assert (time.status, piece.work_id, await works[0].now()) == ("queued", None, before)
    assert (await read(f"{TASKS}/once"))["state"] == "answered"
    await company.poll()
    await went_on_once(company, works)


async def test_the_answer_can_be_taken_further_while_it_waits_for_room(company, works, monkeypatch, read):
    """It is this very work that goes on, so what is said to it now is not said in vain."""
    await ready(company, works)
    await date_comes(company)
    _no_room(company, monkeypatch, ResidentBusy("Analyst"))
    await company.poll()
    assert (await read("/api/attention?view=answered"))["entries"][0]["request"]["can_answer"] is True
    await answer(works[0])
    await company.poll()
    await went_on_once(company, works)


@pytest.mark.parametrize("act_on_it", ["answers again", "cancels it"])
async def test_what_the_owner_does_during_the_start_is_looked_at_again(company, works, monkeypatch, act_on_it):
    await ready(company, works)
    await date_comes(company)
    whole, looked = TimedPieces.goes_on, []

    async def then_changed(self, claim, **kwargs):
        start = await whole(self, claim, **kwargs)
        if not looked:
            looked.append(start)
            await (answer(works[0]) if act_on_it == "answers again" else works[0].order("cancel"))
        return start

    monkeypatch.setattr(TimedPieces, "goes_on", then_changed)
    await company.poll()
    assert [time.status for time, _ in await company.history("once")] == ["success", "queued"] and len(works) == 1
    await company.poll()
    if act_on_it == "answers again":
        await went_on_once(company, works)
    else:
        # Nothing waits for "Resume" there any more, so the date is that of a new run.
        assert [work.scope.work_id == works[0].scope.work_id for work in works] == [True, False]


@pytest.mark.parametrize("moment", [(TimedPieces, "goes_on"), (WorkExecution, "reserve")], ids=["it was looked up", "it is written"])
async def test_new_words_during_the_start_are_worked_on_by_a_new_run(company, works, act, monkeypatch, moment):
    """They close the question, so there is nothing to resume any more: the time looks again and starts anew."""
    await ready(company, works)
    await date_comes(company)
    where, step = moment
    whole, said_now = getattr(where, step), []

    async def and_words(self, *args, **kwargs):
        async def new_words():
            said_now.append((await act("change", "once", objective="Write it on one page")).status_code)

        if step == "reserve" and not said_now:
            await new_words()
        found = await whole(self, *args, **kwargs)
        if not said_now:
            await new_words()
        return found

    monkeypatch.setattr(where, step, and_words)
    await company.poll()
    assert said_now == [200]
    assert [time.status for time, _ in await company.history("once")] == ["success", "queued"] and len(works) == 1
    await company.poll()
    assert len(await company.made()) == len(works) == 2
    assert (await works[1].now())["objective"] == "Write it on one page"
    task = await company.task("once")
    assert (task.status, task.next_run_at, task.last_error) == ("completed", None, None)


@pytest.mark.parametrize("moment", ["it waits", "it is being started", "Resume comes first"])
async def test_a_later_date_given_meanwhile_is_kept(company, works, act, read, monkeypatch, moment):
    """The resumed work uses up the date that was due, and no other."""
    await ready(company, works, "changes")
    await date_comes(company)
    later = ahead(days=2)

    async def new_date():
        assert (await act("change", "once", **when(later))).status_code == 200

    if moment == "it is being started":
        whole, given = TimedPieces.goes_on, []

        async def and_date(self, claim, **kwargs):
            start = await whole(self, claim, **kwargs)
            if not given:
                given.append(start)
                await new_date()
            return start

        monkeypatch.setattr(TimedPieces, "goes_on", and_date)
        await company.poll()
    else:
        _no_room(company, monkeypatch, ResidentBusy("Analyst"))
        await company.poll()
        await new_date()
        await (company.poll() if moment == "it waits" else resume(works[0]))
    task = await company.task("once")
    assert (task.status, task.next_run_at is not None, task.last_error, task.lease_owner) == ("enabled", True, None, None)
    assert len(await company.history("once")) == 1 and len(works) == 2
    seen = await read(f"{TASKS}/once")
    assert seen["state"] == "working" and seen["next_run_at"] is not None

    # It comes, too, and makes the next run of the task.
    await reports(works[1], statement="The second report")
    await company.poll()
    await _new_process(company)
    await date_comes(company)
    await company.poll()
    assert len(await company.made()) == 2 and len(works) == 3
    task = await company.task("once")
    assert (task.status, task.next_run_at) == ("completed", None)


async def test_every_place_taken_is_waited_out(company, works):
    await ready(company, works)
    await company.give("first", instance=await create(company.service.agents, name="Reporter"))
    await company.poll()
    await date_comes(company)
    await company.poll()
    assert [time.status for time, _ in await company.history("once")] == ["success", "queued"]
    await works[1].end("error")
    await company.poll(2)
    assert [work.scope.work_id for work in works[2:]] == [works[0].scope.work_id]


async def test_one_that_waited_too_long_ends_with_a_word_and_leaves_the_work(company, works, telegram, monkeypatch, read):
    await ready(company, works)
    before = await works[0].now()
    await date_comes(company)
    _no_room(company, monkeypatch, ResidentBusy("Analyst"))
    await company.poll()
    await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.status == "queued", created_at=datetime.now(UTC) - timedelta(days=1))
    await company.poll()
    ((time, piece),) = [found for found in await company.history("once") if found[1].work_id is None]
    assert (time.status, piece.outcome) == ("failed", "waited_too_long")
    assert [row.payload["task_time"] for row in await queued(telegram)] == [time.id]
    assert (await works[0].now(), (await read(f"{TASKS}/once"))["state"]) == (before, "answered")
    await resume(works[0])
    assert len(works) == 2


@pytest.mark.parametrize("case", ["the synth is paused", "the provider paused all synths", "account off"])
async def test_what_is_off_starts_nothing_and_leaves_the_work(company, works, telegram, monkeypatch, case):
    await ready(company, works)
    before = await works[0].now()
    await date_comes(company)
    if case == "account off":

        async def off(*_args, **_kwargs):
            raise AccessOff()

        monkeypatch.setattr("app.gateway.synth_worker.require", off)
    else:
        await (status_of(company, "suspended") if case == "the synth is paused" else storage(company, False))
    await company.poll(2)
    (_first, (time, piece)) = await company.history("once")
    reason, outcome = {"the synth is paused": ("synth_paused", "synth_paused"), "account off": ("account-off", "could_not_start")}.get(case, ("provider_paused", "synth_paused"))
    assert (time.status, time.error, piece.outcome, piece.work_id) == ("failed", reason, outcome, None)
    task = await company.task("once")
    assert (task.status, task.next_run_at) == ("failed", None)
    assert [row.payload["task_time"] for row in await queued(telegram)] == [time.id]
    await storage(company, True)
    assert (await works[0].now(), len(works), len(await attempts(company))) == (before, 1, 1)


async def test_a_start_that_is_lost_is_found_as_work_that_did_not_finish(company, works, waits, read):
    """As after "Resume": the attempt says it, for the time left with it."""
    await ready(company, works)
    await date_comes(company)
    with company.monkeypatch.context() as patched:
        CUTS["the attempt is written"](patched)
        with pytest.raises(Killed):
            await company.poll()
    # The host settles it, and what it writes is what Telegram tells the owner from.
    (lost,) = await works[0].contain("run-never-started")
    async with company.sf() as session:
        attempt = await session.get(AgentWorkAttemptRow, lost)
        assert (attempt.contained_reason, await starts_again(session, attempt)) == ("run-never-started", False)
    (event,) = await company.rows(AgentWorkEventRow, AgentWorkEventRow.action == "attempt_contained")
    assert event.request["attempt_id"] == lost
    await company.leases_run_out()
    company.start_gateway()
    await company.poll(2)
    assert len(await attempts(company)) == 2 and len(await company.history("once")) == 1
    assert (await read(f"{TASKS}/once"))["state"] == "error"
    await resume(works[0])
    (only,) = await company.made()
    assert only.id == works[-1].scope.work_id


async def test_run_now_still_refuses_while_the_work_waits(company, works, act):
    await ready(company, works)
    assert said(await act("run", "once")) == (409, "piece-waits")
