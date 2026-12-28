"""When the time of a synth's task comes and nothing starts.

The last assignment may be unfinished, or somebody paused the synth. A task
that comes again then leaves this time out for good. One with a single date
ends, as does any whose file is gone.
"""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import select
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_storage_spaces_attachments import ContainedProvider
from test_synth_worker import CUTS, SYNTH_CONTEXT_MODE, Killed, _no_room
from test_synth_worker import company as company
from test_timed_piece_ends import QUESTION, RESULT
from test_timed_piece_ends import works as works
from test_work_execution import execution as execution

from app.gateway.storage_spaces import ExecutionStatus
from app.gateway.synth_worker import SynthWorker
from app.gateway.work_execution import activate_work
from app.scheduler import ScheduledTaskService
from app.telegram_bots.authority import internal_request
from deerflow.agent_instances.contract import AgentDenied, ResidentBusy
from deerflow.agent_instances.human_input import HumanInput
from deerflow.agent_instances.human_input_contract import Respond
from deerflow.agent_instances.lifecycle import InstanceLifecycle
from deerflow.agent_instances.work import AgentWork
from deerflow.agent_instances.work_execution import WorkExecution
from deerflow.agent_instances.work_execution_contract import ActivateWork
from deerflow.features.resources import StorageFeatureLinkRow
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.spaces.files import SpaceBackingRow
from deerflow.persistence.spaces.lifecycle import SpaceAttachmentRow
from deerflow.runtime.run_origin import make_origin
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.spaces.attachments import ResourceMount, SpaceAttachments
from deerflow.spaces.contract import Custody, MutationMode, Permission
from deerflow.spaces.service import SpaceOperationPending


async def status_of(company, status):
    await company.write(AgentInstanceRow, AgentInstanceRow.id == company.instance.id, status=status)


async def storage(company, on):
    """What a restart with the storage of synths off, and on again, leaves of the Gateway."""
    company.app.state.storage_spaces_enabled = on
    company.app.state.agent_instances = company.service.agents if on else None


async def question_of(work):
    (row,) = await work.company.rows(HumanInputRequestRow, HumanInputRequestRow.work_id == work.scope.work_id, HumanInputRequestRow.state != "closed")
    return row


async def answer(work, disposition="supplied"):
    row = await question_of(work)
    body = Respond(operation_id=operation(), expected_request_revision=row.request_revision, expected_assignment_revision=row.assignment_revision, disposition=disposition, text="The last one")
    await HumanInput(work.company.service.work).respond(actor=ALICE, request_id=row.id, request=body)


async def resume(work):
    company, current = work.company, await work.now()
    company.runs = MemoryRunStore()
    company.start_gateway()
    body = ActivateWork(operation_id=operation(), expected_revision=current["revision"], expected_assignment_revision=current["assignment_revision"])
    request = internal_request(company.app, "alice")
    request.state.run_origin = make_origin("schedule")
    await activate_work(request, instance_id=company.instance.id, work_id=work.scope.work_id, body=body)


async def edit(company, works):
    await works[0].order("edit", objective="Write it on one page")


# What the first time leaves behind, and what frees the next one.


async def _asks(company, works, **changes):
    await works[0].report(**QUESTION | changes)
    await works[0].end()


async def _asked_and_answered(company, works):
    await _asks(company, works)
    await answer(works[0])


async def _asked_and_not_known(company, works):
    await _asks(company, works)
    await answer(works[0], "cannot_provide")


async def _asked_and_decided(company, works):
    await _asks(company, works, purpose="decision")
    row, current = await question_of(works[0]), await works[0].now()
    basis = {"id": row.id, "revision": row.revision, "request_revision": row.request_revision, "response_ids": []}
    await works[0].order("decide", note="Take the first", blocker_id=current["blocker"]["id"], blocker_revision=current["blocker"]["revision"], request_basis=basis)


async def _changes_wanted(company, works):
    await company.write(AgentWorkRow, AgentWorkRow.id == works[0].scope.work_id, review_required=True)
    await works[0].report(**RESULT)
    await works[0].end()
    await works[0].order("changes_requested", note="Shorter")


async def _resumed(company, works):
    await works[0].end("error")
    await company.poll()
    await resume(works[0])


async def _done(company, works):
    await works[0].report(**RESULT)
    await works[0].end()


async def _synth_paused(company, works):
    await _done(company, works)
    await status_of(company, "suspended")


async def _provider_paused(company, works):
    await _done(company, works)
    await company.poll()
    await storage(company, False)


async def _resumed_ends(company, works):
    await works[1].end("error")


async def _synth_resumed(company, works):
    await status_of(company, "active")


async def _provider_back(company, works):
    await storage(company, True)


HOLDS = {
    "it is worked on again": (_resumed, "working", _resumed_ends),
    "it asks": (_asks, "question", edit),
    "it was answered and nobody resumed it": (_asked_and_answered, "answered", edit),
    "it was answered with not knowing": (_asked_and_not_known, "answered", edit),
    "it was decided and nobody resumed it": (_asked_and_decided, "answered", edit),
    "changes were asked for": (_changes_wanted, "changes", edit),
    "the synth is paused": (_synth_paused, "synth_paused", _synth_resumed),
    "the provider paused all synths": (_provider_paused, "provider_paused", _provider_back),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", HOLDS)
async def test_a_time_is_skipped_while_its_reason_holds_and_not_afterwards(company, works, case):
    before, reason, free = HOLDS[case]
    await company.give()
    await company.poll()
    await before(company, works)
    await company.poll()
    started = len(company.launched)

    for count in (1, 2):
        await company.come_due()
        (due,) = {(await company.task()).next_run_at}
        await company.poll(2)
        first, (time, piece) = await company.history()
        assert first[0].status in {"success", "failed"}
        assert (time.status, time.error, piece.outcome, piece.skipped, piece.work_id) == ("skipped", reason, reason, count, None)
        assert (piece.last_at == due, piece.first_at == due) == (True, count == 1)
        assert (time.finished_at is not None, time.lease_owner, time.run_id) == (True, None, None)
        assert piece.held_by == (None if reason.endswith("paused") else works[0].scope.work_id)
        assert (piece.held_on is None) == reason.endswith("paused")
        task = await company.task()
        assert (task.status, task.lease_owner, task.next_run_at.replace(tzinfo=UTC) > datetime.now(UTC)) == ("enabled", None, True)
    assert len(company.launched) == started

    await free(company, works)
    await company.come_due()
    await company.poll()
    assert [time.status for time, _ in await company.history()][1:] == ["skipped", "running"]
    assert len(company.launched) == started + 1


@pytest.mark.asyncio
@pytest.mark.parametrize("end", ["error", "interrupted"])
async def test_a_piece_that_failed_or_was_stopped_holds_nothing_back(company, works, end):
    await company.give()
    await company.poll()
    await works[0].end(end)
    await company.come_due()
    await company.poll()
    assert [time.status for time, _ in await company.history()] == ["failed", "running"]


@pytest.mark.asyncio
async def test_a_piece_resumed_after_its_answer_that_failed_holds_nothing_back(company, works):
    await company.give()
    await company.poll()
    await _asked_and_answered(company, works)
    await company.poll()
    await resume(works[0])
    await works[1].end("error")
    await company.come_due()
    await company.poll()
    assert [time.status for time, _ in await company.history()] == ["success", "running"]


@pytest.mark.asyncio
async def test_skips_over_one_question_are_counted_together_and_those_over_the_next_apart(company, works):
    await company.give()
    await company.poll()
    await _asks(company, works)
    await company.poll()
    dues = []
    for _ in range(10):
        await company.come_due()
        dues.append((await company.task()).next_run_at)
        await company.poll()
    _first, (_time, piece) = await company.history()
    assert (piece.skipped, piece.first_at, piece.last_at, piece.due_at) == (10, dues[0], dues[-1], dues[0])

    await answer(works[0])
    await resume(works[0])
    basis = await question_of(works[0])
    async with company.sf() as session:
        replies = await HumanInput(company.service.work)._response_ids(session, basis.id)
    again = {"id": basis.id, "revision": basis.revision, "request_revision": basis.request_revision, "response_ids": replies}
    await works[1].report(**QUESTION | {"action": "revise_input", "statement": "And which year?", "request_basis": again})
    await works[1].end()
    await company.come_due()
    await company.poll()
    skips = [(piece.outcome, piece.skipped, piece.held_by) for time, piece in await company.history() if time.status == "skipped"]
    assert skips == [("question", 10, works[0].scope.work_id), ("question", 1, works[0].scope.work_id)]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["the synth is paused", "the provider paused all synths"])
@pytest.mark.parametrize("moment", ["its time comes", "it leaves the queue"])
async def test_a_task_for_one_time_is_not_skipped_but_ends(company, monkeypatch, case, moment):
    await company.once()
    if moment == "it leaves the queue":
        _no_room(company, monkeypatch, ResidentBusy("Analyst"))
        await company.poll()
        assert [time.status for time, _ in await company.history("once")] == ["queued"]
    await (status_of(company, "suspended") if case == "the synth is paused" else storage(company, False))
    await company.poll(2)
    ((time, piece),) = await company.history("once")
    reason = "synth_paused" if case == "the synth is paused" else "provider_paused"
    assert (time.status, time.error, piece.outcome, piece.skipped) == ("failed", reason, "synth_paused", 0)
    task = await company.task("once")
    assert (task.status, task.next_run_at, task.last_error, task.lease_owner) == ("failed", None, reason, None)
    assert company.launched == []


@pytest.mark.asyncio
async def test_a_task_for_one_time_does_not_wait_for_work_that_did_not_finish(company, works):
    """Nothing would follow it, so only a pause or a question keeps it back. ``test_timed_task_dates`` has the rest."""
    await company.once()
    await company.poll()
    await works[0].end("error")
    await company.poll()
    now = datetime.now(UTC)
    await company.write(ScheduledTaskRow, status="enabled", next_run_at=now, schedule_spec={"run_at": now.isoformat()})
    await company.poll()
    assert [time.status for time, _ in await company.history("once")] == ["failed", "running"]


# ── Two moments ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("skipped_before", [False, True])
@pytest.mark.parametrize("case", ["changes", "synth_paused", "provider_paused"])
async def test_what_came_up_while_a_time_waited_skips_it(company, works, monkeypatch, case, skipped_before):
    await company.give()
    await company.poll()
    await company.write(AgentWorkRow, AgentWorkRow.id == works[0].scope.work_id, review_required=True)
    await _done(company, works)
    await company.poll()

    async def comes_up():
        if case == "changes":
            await works[0].order("changes_requested", note="Shorter")
        elif case == "synth_paused":
            await status_of(company, "suspended")
        else:
            await storage(company, False)

    if skipped_before and case != "changes":
        await comes_up()
        await company.come_due()
        await company.poll()
        await status_of(company, "active")
        await storage(company, True)

    _no_room(company, monkeypatch, ResidentBusy("Analyst"))
    await company.come_due()
    due = (await company.task()).next_run_at
    await company.poll()
    assert [time.status for time, _ in await company.history()][-1] == "queued"
    await comes_up()
    await company.poll(2)

    _first, (time, piece) = await company.history()
    count = 2 if skipped_before and case != "changes" else 1
    assert (time.status, piece.outcome, piece.skipped, piece.last_at, piece.work_id) == ("skipped", case, count, due, None)
    assert len(await company.made()) == 1
    task = await company.task()
    assert (task.status, task.next_run_at.replace(tzinfo=UTC) > datetime.now(UTC)) == ("enabled", True)


@pytest.mark.asyncio
@pytest.mark.parametrize(("target", "name"), [(AgentWork, "delegate"), (WorkExecution, "reserve")])
@pytest.mark.parametrize("schedule", ["weekly", "once"])
async def test_a_synth_paused_during_the_start_is_the_reason(company, monkeypatch, target, name, schedule):
    await (company.give() if schedule == "weekly" else company.once())
    whole = getattr(target, name)

    async def paused_first(self, **kwargs):
        await status_of(company, "suspended")
        return await whole(self, **kwargs)

    monkeypatch.setattr(target, name, paused_first)
    await company.poll(2)
    ((time, piece),) = await company.history(schedule)
    assert (time.status, piece.outcome) == ("skipped" if schedule == "weekly" else "failed", "synth_paused")
    await company.nothing_is_left()


@pytest.mark.asyncio
async def test_a_synth_paused_once_its_attempt_is_written_does_not_keep_the_time_waiting(company, monkeypatch):
    """That start began, so once it is settled it failed: it is not skipped and not tried for hours."""
    await company.give()

    async def paused_first(*_args, **_kwargs):
        await status_of(company, "suspended")
        raise AgentDenied("Agent instance is not active")

    monkeypatch.setattr("app.gateway.services.start_run", paused_first)
    await company.poll()
    ((time, piece),) = await company.history()
    assert (time.status, piece.outcome) == ("running", None)
    await company.settle("failed", contained_reason="run-never-started")
    await company.poll()
    ((time, piece),) = await company.history()
    assert (time.status, piece.outcome, piece.work_id is not None) == ("failed", "error", True)


@pytest.mark.asyncio
async def test_changes_asked_for_during_the_start_skip_the_time(company, works, monkeypatch):
    await company.give()
    await company.poll()
    await company.write(AgentWorkRow, AgentWorkRow.id == works[0].scope.work_id, review_required=True)
    await _done(company, works)
    await company.poll()
    whole = AgentWork.delegate

    async def changes_first(self, **kwargs):
        monkeypatch.setattr(AgentWork, "delegate", whole)
        await works[0].order("changes_requested", note="Shorter")
        return await whole(self, **kwargs)

    monkeypatch.setattr(AgentWork, "delegate", changes_first)
    await company.come_due()
    await company.poll(2)
    _first, (time, piece) = await company.history()
    assert (time.status, piece.outcome, len(await company.made())) == ("skipped", "changes", 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("before", ["waits", "is worked on"])
async def test_a_time_that_meets_the_one_before_is_skipped_as_working(company, works, monkeypatch, before):
    await company.give()
    if before == "waits":
        _no_room(company, monkeypatch, *[ResidentBusy("Analyst")] * 2)
    await company.poll()
    await company.come_due()
    await company.poll()
    (first, _), (time, piece) = await company.history()
    assert (first.status, time.status, piece.outcome) == ("queued" if before == "waits" else "running", "skipped", "working")
    await company.poll()
    assert [time.status for time, _ in await company.history()] == ["running", "skipped"]
    await _done(company, works)
    await company.poll(2)
    assert [time.status for time, _ in await company.history()] == ["success", "skipped"]


@pytest.mark.asyncio
async def test_two_gateways_that_see_the_same_time_skip_it_once(company, works):
    await company.give()
    await company.poll()
    await _asks(company, works)
    await company.poll()
    await company.come_due()
    other = ScheduledTaskService(task_repo=company.tasks, task_run_repo=company.times, poll_interval_seconds=60, lease_seconds=120, max_concurrent_runs=1, launch_run=None, workers=[SynthWorker(company.app)])
    await asyncio.gather(company.poll(), other.run_once(now=datetime.now(UTC)))
    await company.poll()
    _first, (time, piece) = await company.history()
    assert (time.status, piece.skipped) == ("skipped", 1)
    assert (await company.task()).next_run_at.replace(tzinfo=UTC) > datetime.now(UTC)


@pytest.mark.asyncio
async def test_a_start_by_hand_that_is_skipped_has_a_record_of_its_own(company, monkeypatch):
    """It says who pressed it, so it is not counted with the times."""
    await company.give()
    await status_of(company, "suspended")
    await company.poll()
    await status_of(company, "active")
    _no_room(company, monkeypatch, ResidentBusy("Analyst"))
    await company.scheduler.dispatch_task(await company.tasks.get("weekly", user_id="alice", kinds={SYNTH_CONTEXT_MODE}), now=datetime.now(UTC), trigger="manual")
    await status_of(company, "suspended")
    await company.poll()
    await company.come_due()
    await company.poll()
    assert [(time.status, piece.skipped, piece.pressed_by) for time, piece in await company.history()] == [("skipped", 1, None), ("skipped", 1, "alice"), ("skipped", 1, None)]


@pytest.mark.asyncio
async def test_three_dates_missed_while_the_server_was_down_are_one_late_piece(company):
    # A day of the weekly schedule, four weeks before the one three days ahead: three dates have passed since.
    due = datetime.now(UTC).replace(hour=9, minute=0, second=0, microsecond=0) - timedelta(days=25)
    await company.give(next_run_at=due)
    await company.poll(2)
    ((time, piece),) = await company.history()
    assert (time.status, piece.due_at.replace(tzinfo=UTC), piece.skipped) == ("running", due, 0)
    assert datetime.now(UTC) < (await company.task()).next_run_at.replace(tzinfo=UTC) <= datetime.now(UTC) + timedelta(days=7)


@pytest.mark.asyncio
async def test_a_fault_of_the_storage_is_no_pause(company):
    await company.give()
    company.app.state.agent_execution = ExecutionStatus(storage_reason="missing")
    company.app.state.agent_instances = None
    await company.poll(2)
    assert [time.status for time, _ in await company.history()] == ["queued"]
    company.app.state.agent_execution = ExecutionStatus()
    company.app.state.agent_instances = company.service.agents
    await company.poll()
    assert [time.status for time, _ in await company.history()] == ["running"]


# ── The storage of synths is turned off while something works or waits ─────


async def restarted(company, *, storage_on):
    """The switch is read when the Gateway starts, so no run of the one before is left."""
    company.runs = MemoryRunStore()
    await storage(company, storage_on)
    company.start_gateway()
    await company.leases_run_out()


@pytest.mark.asyncio
@pytest.mark.parametrize("schedule", ["weekly", "once"])
async def test_a_working_time_ends_with_its_reason_and_gives_its_place_back(company, works, schedule):
    await (company.give() if schedule == "weekly" else company.once())
    await company.poll()
    await restarted(company, storage_on=False)
    await company.give("a chat", context_mode="fresh_thread_per_run")
    await company.poll()

    ((time, piece),) = await company.history(schedule)
    assert (time.status, time.error, piece.outcome) == ("failed", "provider_paused", "paused")
    assert (time.finished_at is not None, time.run_id is not None, time.lease_owner) == (True, True, None)
    assert company.chats == ["a chat"]

    await restarted(company, storage_on=True)
    await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.task_id == "a chat", status="success")
    await works[0].contain()
    await company.poll(3)
    assert len(company.launched) == len(await company.made()) == 1
    ((time, piece),) = await company.history(schedule)
    assert (time.status, time.error, piece.outcome) == ("failed", "provider_paused", "paused")
    if schedule == "weekly":
        await company.come_due()
        await company.poll()
        assert [time.status for time, _ in await company.history()] == ["failed", "running"]
        assert len(company.launched) == len(await company.made()) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("schedule", ["weekly", "once"])
@pytest.mark.parametrize("cut", ["the time is claimed", "the assignment is made", "its conversation is made", "the attempt is written", "the run exists", "the start is answered"])
async def test_a_start_the_switch_came_into_ends_and_is_not_made_later(company, schedule, cut):
    await (company.give() if schedule == "weekly" else company.once())
    with company.monkeypatch.context() as patched:
        CUTS[cut](patched)
        with pytest.raises(Killed):
            await company.poll()
    started = len(company.launched)
    began = await company.rows(AgentWorkAttemptRow) != []
    await restarted(company, storage_on=False)
    await company.poll(3)

    ((time, piece),) = await company.history(schedule)
    if began:
        assert (time.status, time.error, piece.outcome) == ("failed", "provider_paused", "paused")
    elif schedule == "weekly":
        assert (time.status, time.error, piece.outcome) == ("skipped", "provider_paused", "provider_paused")
    else:
        assert (time.status, time.error, piece.outcome) == ("failed", "provider_paused", "synth_paused")
        assert (await company.task("once")).status == "failed"
    if not began:
        await company.nothing_is_left()

    await restarted(company, storage_on=True)
    await company.poll(3)
    assert len(company.launched) == started and len(await company.history(schedule)) == 1


@pytest.mark.asyncio
async def test_work_that_had_ended_before_the_switch_ends_as_it_did(company, works):
    await company.give()
    await company.poll()
    await _done(company, works)
    await restarted(company, storage_on=False)
    await company.poll()
    ((time, piece),) = await company.history()
    assert (time.status, time.error, piece.outcome) == ("success", None, "result")


# ── The place is taken ────────────────────────────────────────────────────


async def pause(company):
    """As its owner does it, with everything that closes."""
    async with company.sf.kw["bind"].begin() as connection:
        for model in (AgentLifecycleRow, SpaceAttachmentRow):
            await connection.run_sync(model.__table__.create, checkfirst=True)
    synth, files = company.instance, company.service.agents.files
    home = await files.registry.get(actor=synth.principal, space_id=synth.home_id)
    await SpaceAttachments(files, ContainedProvider()).attach(actor=synth.principal, incarnation=operation(), resources=[ResourceMount(home.id, home.generation, "home", writable=True)])
    done = await InstanceLifecycle(company.service.agents).change(actor=ALICE, instance_id=synth.id, expected_generation=synth.generation, operation_id=operation(), action="suspend")
    assert done["complete"]


@pytest.mark.asyncio
@pytest.mark.parametrize("schedule", ["weekly", "once"])
async def test_a_time_whose_synth_was_paused_while_no_place_was_free_ends_for_that(company, schedule):
    await company.give("first", instance=await create(company.service.agents, name="Reporter"))
    await company.poll()
    await (company.give() if schedule == "weekly" else company.once())
    await company.poll()
    assert [time.status for time, _ in await company.history(schedule)] == ["queued"]
    await pause(company)
    await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.task_id == schedule, created_at=datetime.now(UTC) - timedelta(days=1))
    await company.poll()
    assert [time.status for time, _ in await company.history("first")] == ["running"]
    ((time, piece),) = await company.history(schedule)
    assert (time.status, time.error, piece.outcome) == ("skipped" if schedule == "weekly" else "failed", "synth_paused", "synth_paused")


@pytest.mark.asyncio
async def test_a_time_that_only_waited_too_long_still_says_so(company):
    await company.give("first", instance=await create(company.service.agents, name="Reporter"))
    await company.poll()
    await company.give()
    await company.poll()
    await company.write(ScheduledTaskRunRow, ScheduledTaskRunRow.task_id == "weekly", created_at=datetime.now(UTC) - timedelta(days=1))
    await company.poll()
    ((time, piece),) = await company.history()
    assert (time.status, piece.outcome) == ("failed", "waited_too_long")


@pytest.mark.asyncio
async def test_a_synth_really_paused_during_its_work_ends_the_time_as_paused(company, works):
    await company.give()
    await company.poll()
    execution = await works[0].execution()
    await pause(company)
    await works[0].end("interrupted", execution=execution)
    await company.come_due()
    await company.poll()
    first, second = await company.history()
    assert (first[0].status, first[1].outcome) == ("failed", "paused")
    assert (second[0].status, second[1].outcome) == ("skipped", "synth_paused")


# ── The work before has ended, but nobody read it yet ─────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("ends", ["with a result", "with a question"])
async def test_a_time_does_not_wait_for_work_that_has_ended_unread(company, works, ends):
    await company.give()
    await company.poll()
    whole = company.worker.recover

    async def ended_right_after(**options):
        await whole(**options)
        company.worker.recover = whole
        await (_done if ends == "with a result" else _asks)(company, works)

    company.worker.recover = ended_right_after
    await company.come_due()
    await company.poll(2)
    (first, before), (time, piece) = await company.history()
    assert (first.status, before.outcome) == ("success", "result" if ends == "with a result" else "question")
    assert first.finished_at is not None and first.run_id is not None
    assert (time.status, piece.outcome) == (("running", None) if ends == "with a result" else ("skipped", "question"))


# ── Files ─────────────────────────────────────────────────────────────────


async def folder_of(company, space_id):
    async with company.sf() as session:
        slot = await session.scalar(select(SpaceBackingRow.slot_id).where(SpaceBackingRow.space_id == space_id))
    return company.service.agents.files.catalog.verified[slot].data_path


async def shared_space(company):
    files = company.service.agents.files
    shared = await files.create(actor=ALICE, name="Company files", custody=Custody.company(), mode=MutationMode.NATIVE)
    await files.registry.set_grant(actor=ALICE, space_id=shared.id, expected_generation=shared.generation, subject=BOB, permissions=Permission.READ, acknowledge_existing_data=True)
    async with company.sf() as session, session.begin():
        session.add(StorageFeatureLinkRow(namespace="hm.company-space", key="company", space_id=shared.id))
    return shared.id


def source(space_id, path):
    return {"kind": "space_file", "space_id": space_id, "path": path}


@pytest.mark.asyncio
async def test_a_missing_file_is_named_and_nothing_is_made(company):
    home = company.instance.home_id
    library = await folder_of(company, home) / "library"
    library.mkdir(exist_ok=True)
    (library / "prices.txt").write_text("1")
    await company.give(details={"sources": [source(home, "library/prices.txt"), source(home, "library/old/rates.txt")]})
    await company.poll()
    ((time, piece),) = await company.history()
    assert (time.status, time.error, piece.outcome, piece.detail) == ("failed", "source-missing", "could_not_start", {"code": "source-missing", "file": "rates.txt"})
    await company.nothing_is_left()
    task = await company.task()
    assert (task.status, task.next_run_at.replace(tzinfo=UTC) > datetime.now(UTC)) == ("enabled", True)

    (library / "old").mkdir()
    (library / "old" / "rates.txt").write_text("2")
    await company.come_due()
    await company.poll()
    assert [time.status for time, _ in await company.history()] == ["failed", "running"]


@pytest.mark.asyncio
async def test_a_file_missing_in_company_shared_is_named_too(company):
    shared = await shared_space(company)
    folder = await folder_of(company, shared) / "shared"
    folder.mkdir()
    await company.give(details={"sources": [source(shared, "shared/terms.txt")]})
    await company.poll()
    ((time, piece),) = await company.history()
    assert (time.status, piece.detail) == ("failed", {"code": "source-missing", "file": "terms.txt"})
    (folder / "terms.txt").write_text("net 30")
    await company.come_due()
    await company.poll()
    assert [time.status for time, _ in await company.history()] == ["failed", "running"]


@pytest.mark.asyncio
async def test_files_that_cannot_be_looked_at_now_make_the_time_wait(company, monkeypatch):
    files, home = company.service.agents.files, company.instance.home_id
    whole, busy = files.entry_stat, True

    async def entry_stat(**kwargs):
        if busy:
            raise SpaceOperationPending("A file operation has an unconfirmed outcome", cause="workflow")
        return await whole(**kwargs)

    monkeypatch.setattr(files, "entry_stat", entry_stat)
    library = await folder_of(company, home) / "library"
    library.mkdir(exist_ok=True)
    (library / "prices.txt").write_text("1")
    await company.give(details={"sources": [source(home, "library/prices.txt")]})
    await company.poll()
    assert [(time.status, time.error) for time, _ in await company.history()] == [("queued", "storage-busy")]
    busy = False
    await company.poll()
    assert [time.status for time, _ in await company.history()] == ["running"]


@pytest.mark.asyncio
async def test_a_refusal_keeps_its_code_beside_the_time(company):
    await company.give(details={"sources": [source(operation(), "library/gone.txt")]})
    await company.poll()
    ((time, piece),) = await company.history()
    assert (time.error, piece.detail) == ("source-not-shared", {"code": "source-not-shared"})
    assert await company.rows(RunRow) == [] and await company.rows(ScheduledTaskRunRow, ScheduledTaskRunRow.status == "queued") == []
