"""Tasks that a synth does at set times.

``SYNTH_TASKS_READY`` opens them, and no setting does. Read it through this
module at the moment of use, never by name at import. Closed, nothing makes,
starts or shows them, and ``GET /api/features`` says nothing of them. What is
stored stays.
"""

from datetime import UTC, datetime

from sqlalchemy import Text, and_, cast, delete, exists, or_, select, true, update
from sqlalchemy.orm import aliased

from deerflow.agent_instances.contract import Refusal
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow, HumanInputResponseRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.scheduled_task_details.model import NEW_OWNER, NO_OWNER, Held, ScheduledTaskActRow, ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ACTIVE_RUN_STATUSES, TERMINAL_TASK_STATUSES, ScheduledTaskRow
from deerflow.runtime.run_origin import origin_kind_of

SYNTH_TASKS_READY = True

# States in which work waits for "Resume", which the date of a one-time task does as well.
GOES_ON = frozenset({"answered", "changes"})


def made_for_a_time():
    return select(ScheduledTaskPieceRow.occurrence_id).where(ScheduledTaskPieceRow.work_id == AgentWorkRow.id).correlate(AgentWorkRow).exists()


def listed():
    """Leaves an assignment made for a set time out of every list until it was started: it can still be taken back."""
    if not SYNTH_TASKS_READY:
        return true()
    started = select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.work_id == AgentWorkRow.id).correlate(AgentWorkRow).exists()
    return or_(~made_for_a_time(), started)


async def goes_without_review(session, work_id: str) -> bool:
    """Whether an assignment was made by a task that comes again: that holds for its whole life."""
    return SYNTH_TASKS_READY and await session.scalar(select(ScheduledTaskPieceRow.repeats).where(ScheduledTaskPieceRow.work_id == work_id)) is True


async def settles(session, attempt: AgentWorkAttemptRow, synth: AgentInstanceRow) -> bool:
    """Whether the attempt being settled reached the time limit of its task.

    Also keeps beside the time that the synth was paused or changed meanwhile:
    only now that is known, a later look would see what came afterwards. The
    row is locked, so a limit being written is waited for. An attempt somebody
    resumed has another identity and nothing here.
    """
    if not SYNTH_TASKS_READY or attempt.run_id is None:
        return False
    piece = ScheduledTaskPieceRow
    row = await session.scalar(select(piece).where(piece.work_id == attempt.work_id, piece.activation_id == attempt.activation_id).with_for_update().execution_options(populate_existing=True))
    if row is None:
        return False
    if (synth.generation, synth.definition_revision) != (attempt.instance_generation, attempt.definition_revision):
        row.outcome = "paused"
    return row.limit_at is not None


async def note_end(session, attempt: AgentWorkAttemptRow) -> None:
    """Keep beside the time when its work ended, also that of an attempt somebody resumed."""
    if SYNTH_TASKS_READY:
        piece = ScheduledTaskPieceRow
        await session.execute(update(piece).where(piece.work_id == attempt.work_id).values(ended_at=attempt.settled_at))


async def newest(session, task_id: str) -> str | None:
    """The assignment a task made last, once it was started."""
    piece, time = ScheduledTaskPieceRow, ScheduledTaskRunRow
    started = select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.work_id == piece.work_id).exists()
    return await session.scalar(select(piece.work_id).join(time, time.id == piece.occurrence_id).where(piece.task_id == task_id, started).order_by(time.occurrence_seq.desc()).limit(1))


async def made_by(session, work_id: str) -> dict | None:
    """The task an assignment belongs to, and its time once another one came after it."""
    piece = ScheduledTaskPieceRow
    found = (await session.execute(select(piece.task_id, piece.occurrence_id).where(piece.work_id == work_id))).one_or_none() if SYNTH_TASKS_READY else None
    return found and {"id": found.task_id, "time": found.occurrence_id if await newest(session, found.task_id) != work_id else None}


async def started_by_schedule(session, attempt: AgentWorkAttemptRow) -> bool:
    """Whether a time that came began this attempt, and not a person who pressed something."""
    time, piece = ScheduledTaskRunRow, ScheduledTaskPieceRow
    its_time = select(time.trigger).join(piece, piece.occurrence_id == time.id).where(piece.work_id == attempt.work_id, piece.activation_id == attempt.activation_id)
    trigger = await session.scalar(its_time) if SYNTH_TASKS_READY else "manual"
    if trigger is not None:
        return trigger != "manual"
    # A date that goes on with answered work leaves no time behind (``use_up_date``), but the run says it.
    run = await session.get(RunRow, attempt.run_id) if attempt.run_id is not None else None
    return run is not None and origin_kind_of(run.metadata_json) == "schedule"


async def last_made(session, task_id: str) -> str | None:
    """The same, also if it was not started yet: then it is about to be."""
    piece, time = ScheduledTaskPieceRow, ScheduledTaskRunRow
    return await session.scalar(select(piece.work_id).join(time, time.id == piece.occurrence_id).where(piece.task_id == task_id, piece.work_id.is_not(None)).order_by(time.occurrence_seq.desc()).limit(1))


async def require_newest(session, work_id: str, *, starts: str | None = None, changes: bool = False) -> bool:
    """Whether a task made this assignment; then nobody goes on with it once there is a later one or the task was withdrawn.

    Call it under the synth's row, as every start and every change of an
    assignment does. ``starts`` is the start being asked for: the task's own
    needs nothing of this. ``changes``: somebody asks for changes to its result.
    """
    if not SYNTH_TASKS_READY:
        return False
    piece = ScheduledTaskPieceRow
    found = await session.execute(select(piece.task_id, piece.activation_id, ScheduledTaskRow.status).join(ScheduledTaskRow, ScheduledTaskRow.id == piece.task_id).where(piece.work_id == work_id))
    task_id, own_start, status = found.one_or_none() or (None, None, None)
    if task_id is None or (starts is not None and starts == own_start):
        return False
    if status == "cancelled":
        raise task_withdrawn()
    if starts and (steps := session.info.get("final_steps")):
        task = await session.get(ScheduledTaskRow, task_id, with_for_update=True, populate_existing=True)
        if await steps.held(session, task, datetime.now(UTC)):
            raise Refusal("The task still waits for a person.", reason="piece-waits", because="question")
    # A repeating task skips the time if this piece waits for a person by
    # then. A task for one time goes on with what waits for "Resume", and else makes its next piece.
    time, last = ScheduledTaskRunRow, await last_made(session, task_id)
    coming = select(time.id).join(piece, piece.occurrence_id == time.id).join(ScheduledTaskRow, ScheduledTaskRow.id == time.task_id)
    if await session.scalar(coming.where(time.task_id == task_id, ScheduledTaskRow.schedule_type == "once", piece.work_id.is_(None), time.status.in_(("queued", "launching"))).limit(1)):
        if last not in await _goes_on(session, [last]):
            raise Refusal("The task is about to run again. Wait for the new result.", reason="piece-working")
    if last != work_id:
        because, told = await _stands(session, last) if changes else ("made", "The task has run again since, so nobody works on this earlier one any more.")
        raise Refusal(told, reason="newer-piece", because=because)
    return True


_SINCE = {
    "result": "A newer result has come since. Ask for changes to that one.",
    "done": "A newer result has come since. Reopen that one if it has to change.",
    "working": "The task has run again since and is being worked on. Wait for the new result.",
    "question": "The task has run again since and asks a question. Answer that one first.",
    "resume": "The task has run again since and waits for “Resume”. Go on with the newer one.",
    "stopped": "The task has run again since and was stopped. Run it again if you still need a result.",
    "unfinished": "The task has run again since and did not finish. Resume that one, or run the task again.",
}


async def _stands(session, work_id: str) -> tuple[str, str]:
    """How the newest piece stands, for somebody who asks for changes to an earlier one."""
    from deerflow.agent_instances.timed_task_views import _pieces

    beside = await session.scalar(select(ScheduledTaskPieceRow).where(ScheduledTaskPieceRow.work_id == work_id))
    piece = (await _pieces(session, [work_id]))[work_id]
    state = piece.state(beside) if piece.attempt is not None else "working"
    if state == "result" and not beside.repeats:
        # Nobody has to review it any more, so it takes no changes.
        state = "done"
    known = {"review": "result", "answered": "resume", "changes": "resume", "changed": "resume"}.get(state, state)
    because = known if known in _SINCE else "unfinished"
    return because, _SINCE[because]


async def gone_on(session, work_ids) -> set[str]:
    """Those of these assignments that ``require_newest`` refuses to go on with."""
    if not SYNTH_TASKS_READY or not work_ids:
        return set()
    piece, time, task = ScheduledTaskPieceRow, ScheduledTaskRunRow, ScheduledTaskRow
    later, its_time = aliased(piece), aliased(time)
    newer = exists().where(later.task_id == piece.task_id, its_time.id == later.occurrence_id, its_time.occurrence_seq > time.occurrence_seq)
    over = or_(task.status == "cancelled", newer.where(later.work_id.is_not(None)))
    comes = and_(task.schedule_type == "once", newer.where(its_time.status.in_(("queued", "launching"))))
    query = select(piece.work_id, over).join(time, time.id == piece.occurrence_id).join(task, task.id == piece.task_id)
    found = (await session.execute(query.where(piece.work_id.in_(work_ids), or_(over, comes)))).tuples().all()
    return {work_id for work_id, _over in found} - await _goes_on(session, [work_id for work_id, is_over in found if not is_over])


async def _goes_on(session, work_ids) -> set[str]:
    """Those of these assignments that wait for "Resume": the time of a one-time task resumes such a one, if it is its newest."""
    from deerflow.agent_instances.timed_task_views import _pieces

    return {work_id for work_id, piece in (await _pieces(session, work_ids)).items() if piece.attempt is not None and piece.state(None) in GOES_ON}


async def use_up_date(session, work_id: str) -> None:
    """Work that waits for "Resume" is resumed, by its owner or by the date of its one-time task: then the date is done.

    Call it in the transaction that writes the start, before that is written.
    A time that has come already leaves nothing behind, for no other work
    comes of it; whoever is starting it finds that its claim is gone. A date
    the task was given after that one had come is still to come and stays.
    """
    if not SYNTH_TASKS_READY or work_id not in await _goes_on(session, [work_id]):
        return
    time, piece = ScheduledTaskRunRow, ScheduledTaskPieceRow
    task_id = select(piece.task_id).where(piece.work_id == work_id).scalar_subquery()
    task = await session.scalar(select(ScheduledTaskRow).where(ScheduledTaskRow.id == task_id).with_for_update().execution_options(populate_existing=True))
    if task is None or task.schedule_type != "once":
        return
    coming = select(time, piece).join(piece, piece.occurrence_id == time.id).where(time.task_id == task.id, time.status.in_(("queued", "launching")), piece.work_id.is_(None))
    came = (await session.execute(coming.with_for_update().execution_options(populate_existing=True))).all()
    for row, beside in came:
        await session.delete(beside)
        await session.flush()
        await session.delete(row)
    if came and task.next_run_at is not None:
        return
    # Without its lease a poll that has just taken the task lets go of it.
    task.next_run_at = task.lease_owner = task.lease_expires_at = None
    task.status, task.updated_at = "completed", datetime.now(UTC)


def task_withdrawn() -> Refusal:
    return Refusal("The task was withdrawn, so it does not run any more.", reason="task-withdrawn")


async def holds_back(session, task_id: str, *, besides: str | None = None) -> Held | None:
    """Why a time of this task may not start now, if there is a reason. ``besides`` is that time.

    The synth and the latest assignment decide it.
    The synth's row is locked first: whoever pauses it or changes an
    assignment comes before or after, so call this before the task is locked.
    """
    from deerflow.agent_instances.timed_pieces import TimedPieces
    from deerflow.agent_instances.work import UNRESOLVED

    details, time, piece = ScheduledTaskDetailsRow, ScheduledTaskRunRow, ScheduledTaskPieceRow
    instance_id = select(details.instance_id).where(details.task_id == task_id).scalar_subquery()
    synth = await session.scalar(select(AgentInstanceRow).where(AgentInstanceRow.id == instance_id).with_for_update().execution_options(populate_existing=True))
    if synth is None or synth.status != "active":
        return Held("synth_paused")
    if steps := session.info.get("final_steps"):
        task = await session.get(ScheduledTaskRow, task_id, with_for_update=True, populate_existing=True)
        if task and await steps.held(session, task, datetime.now(UTC), assignment=True):
            return Held("question", await last_made(session, task_id))
    active = select(piece.work_id, time.id).join(time, time.id == piece.occurrence_id).where(piece.task_id == task_id, time.id != (besides or ""), time.status.in_(ACTIVE_RUN_STATUSES))
    before = (await session.execute(active.limit(1))).one_or_none()
    if before is not None and before.work_id is not None:
        # Its work can have ended since the last look at it: then it holds nothing back.
        await TimedPieces.read(session, before.id, now=datetime.now(UTC))
        await session.flush()
        before = (await session.execute(active.limit(1))).one_or_none()
    work_id = before.work_id if before is not None else await newest(session, task_id)
    attempt = select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.work_id == work_id, AgentWorkAttemptRow.status.in_(UNRESOLVED)).limit(1)
    working = await session.scalar(attempt) if work_id is not None else None
    if before is not None or working is not None:
        return Held("working", work_id, working)
    if work_id is None or await session.scalar(select(AgentWorkRow.status).where(AgentWorkRow.id == work_id)) not in {"open", "blocked"}:
        return None

    event, question, reply = AgentWorkEventRow, HumanInputRequestRow, HumanInputResponseRow

    async def last(*actions):
        found = await session.execute(select(event.revision, event.id, event.action).where(event.work_id == work_id, event.action.in_(actions)).order_by(event.revision.desc()).limit(1))
        return found.one_or_none() or (0, None, None)

    asked = (await session.execute(select(question.id, question.state).where(question.work_id == work_id, question.state != "closed", question.purpose != "review"))).one_or_none()
    if asked is not None:
        answer = await session.scalar(select(reply.id).where(reply.request_id == asked.id).order_by(reply.created_at.desc(), reply.id.desc()).limit(1))
        if answer is not None and (await last("human_response"))[0] > (await last("activate"))[0]:
            return Held("answered", work_id, answer)
        return Held("question", work_id, asked.id) if asked.state == "pending" else None
    _revision, event_id, action = await last("activate", "decide", "changes_requested", "edit", "reopen", "reconcile_mandate")
    reason = {"decide": "answered", "changes_requested": "changes"}.get(action)
    return Held(reason, work_id, event_id) if reason is not None else None


# ── Handing over, leaving, putting away ───────────────────────────────────
#
# Each runs in the transaction that changes the synth, which holds the synth's
# row: a time that enters the queue or a start comes wholly before or after.
# None of it asks ``SYNTH_TASKS_READY``: a task made while that was open has to
# leave with its synth or its person after it was closed again.
#
# Each first locks every task it will touch, in one pass by id. What stands
# beside a task, then its times and what these were for come only after that.


async def _lock_tasks(session, *which) -> list[ScheduledTaskRow]:
    tasks = select(ScheduledTaskRow).where(or_(*which)).order_by(ScheduledTaskRow.id).with_for_update()
    return list(await session.scalars(tasks.execution_options(populate_existing=True)))


def _of_synths(instance_ids):
    return ScheduledTaskRow.id.in_(select(ScheduledTaskDetailsRow.task_id).where(ScheduledTaskDetailsRow.instance_id.in_(instance_ids)))


def _naming(user_id: str):
    """The tasks, whoever has them, that say this person's id somewhere beside them."""
    details, piece, act = ScheduledTaskDetailsRow, ScheduledTaskPieceRow, ScheduledTaskActRow
    beside = select(details.task_id).where(or_(details.given_by == user_id, details.previous_owner == user_id, details.withdrawn_by == user_id, details.opened_by == user_id))
    pressed = select(piece.task_id).where(piece.pressed_by == user_id)
    acts = select(act.task_id).where(or_(act.actor_id == user_id, _in_an_act(user_id)))
    return or_(*(ScheduledTaskRow.id.in_(found) for found in (beside, pressed, acts)))


async def _not_begun(session, task_ids) -> set[str]:
    """Those of these locked tasks that have an assignment made for an open time and no run of it yet.

    Not one that had a result before and is only run again by hand: that is as finished as it was.
    """
    time, piece, attempt, earlier = ScheduledTaskRunRow, ScheduledTaskPieceRow, AgentWorkAttemptRow, aliased(ScheduledTaskPieceRow)
    runs = exists().where(attempt.work_id == piece.work_id, attempt.activation_id == piece.activation_id, attempt.run_id.is_not(None))
    again = and_(time.trigger == "manual", exists().where(earlier.task_id == time.task_id, earlier.outcome == "result"))
    made = select(time.task_id).join(piece, piece.occurrence_id == time.id).where(time.task_id.in_(task_ids), time.status.in_(ACTIVE_RUN_STATUSES), piece.work_id.is_not(None), ~runs, ~again)
    return set(await session.scalars(made))


async def end_what_waits(session, task_ids, *, now, error: str) -> None:
    """End the times of these locked tasks that wait or are being started. What already works is left alone."""
    from deerflow.agent_instances.work import UNRESOLVED

    time, piece, attempt = ScheduledTaskRunRow, ScheduledTaskPieceRow, AgentWorkAttemptRow
    under_way = exists().where(attempt.work_id == piece.work_id, attempt.activation_id == piece.activation_id, or_(attempt.run_id.is_not(None), attempt.status.in_(UNRESOLVED)))
    waiting = select(time, piece).join(piece, piece.occurrence_id == time.id).where(time.task_id.in_(task_ids), time.status.in_(("queued", "launching")), ~under_way).order_by(time.id).with_for_update()
    for row, beside in (await session.execute(waiting.execution_options(populate_existing=True))).all():
        # The claim of a start in flight ends with the status, and what it made is taken back.
        row.status, row.error, row.finished_at, row.lease_owner, row.lease_expires_at = "interrupted", error, now, None, None
        beside.outcome = "stopped"


async def pass_on(session, instance_id: str, owner_id: str | None, *, now) -> None:
    """Give the synth's tasks to its new owner, or to nobody, paused for that person to look at.

    What a time of the owner before had not begun by now never begins: what
    waits ends here, and a start whose run nobody knows of yet ends in
    ``TimedPieces.read`` if it turns out to be lost.
    """
    nobody = "synth:" + instance_id
    tasks = await _lock_tasks(session, _of_synths([instance_id]))
    not_begun = await _not_begun(session, [task.id for task in tasks])
    for task in tasks:
        details = await session.get(ScheduledTaskDetailsRow, task.id, with_for_update=True, populate_existing=True)
        details.previous_owner = task.user_id if owner_id is not None and task.user_id != nobody else None
        details.results_from = now
        task.user_id, task.updated_at = owner_id or nobody, now
        # A task for one time counts as done as soon as its assignment is made.
        if task.status not in TERMINAL_TASK_STATUSES or (task.status == "completed" and task.id in not_begun):
            task.status, task.lease_owner, task.lease_expires_at = "paused", None, None
            if task.schedule_type != "once":
                task.next_run_at = None
            details.off_reason, details.off_at = NEW_OWNER if owner_id is not None else NO_OWNER, now
    await session.flush()
    await end_what_waits(session, [task.id for task in tasks], now=now, error="owner-changed")
    await session.flush()


async def owner_away(session, instance_ids, user_ids, *, now) -> None:
    """Note that these synths have no owner now, because the accounts of these people are off.

    Turning the accounts off holds the tasks themselves, right after this and with
    everything else these people have at set times: all of it is locked here.
    """
    theirs = ScheduledTaskRow.user_id.in_(user_ids) & ScheduledTaskRow.status.not_in(TERMINAL_TASK_STATUSES)
    locked = [task.id for task in await _lock_tasks(session, _of_synths(instance_ids), theirs) if task.status not in TERMINAL_TASK_STATUSES]
    details = ScheduledTaskDetailsRow
    noted = update(details).where(details.instance_id.in_(instance_ids), details.off_reason.is_(None), details.task_id.in_(locked))
    await session.execute(noted.values(off_reason=NO_OWNER, off_at=now))


async def owner_back(session, user_ids) -> None:
    """Take that note away again where one of these people is the synth's owner."""
    details, synth = ScheduledTaskDetailsRow, AgentInstanceRow
    noted = select(details.task_id).join(synth, synth.id == details.instance_id).where(synth.owner_id.in_(user_ids), details.off_reason == NO_OWNER)
    locked = await _lock_tasks(session, ScheduledTaskRow.id.in_(list(await session.scalars(noted))))
    await session.execute(update(details).where(details.task_id.in_([task.id for task in locked])).values(off_reason=None, off_at=None))


async def forget(session, instance_ids, *, person: str | None = None, others=()) -> None:
    """Remove the tasks of deleted synths with their times. The assignments these made stay as every other.

    When a ``person`` leaves, what they had stays with the ``others``: ``pass_on``
    and ``forget_person`` come next, and find their tasks locked with these.
    """
    also = [_of_synths(others), _naming(person)] if person is not None else []
    await _lock_tasks(session, _of_synths(instance_ids), *also)
    task_ids = list(await session.scalars(select(ScheduledTaskDetailsRow.task_id).where(ScheduledTaskDetailsRow.instance_id.in_(instance_ids))))
    if steps := session.info.get("final_steps"):
        await steps.remove(session, task_ids)
    await session.execute(delete(ScheduledTaskRunRow).where(ScheduledTaskRunRow.task_id.in_(task_ids)))
    await session.execute(delete(ScheduledTaskRow).where(ScheduledTaskRow.id.in_(task_ids)))


async def forget_person(session, user_id: str) -> None:
    """Take a deleted person's id out of what stands beside the tasks that stay."""
    details, piece = ScheduledTaskDetailsRow, ScheduledTaskPieceRow
    await _lock_tasks(session, _naming(user_id))
    for column in (details.given_by, details.previous_owner, details.withdrawn_by):
        await session.execute(update(details).where(column == user_id).values({column: None}))
    await session.execute(update(details).where(details.opened_by == user_id).values(opened_by=None, opened_key=None, opened_at=None))
    pressed = select(piece.occurrence_id).where(piece.pressed_by == user_id).order_by(piece.occurrence_id).with_for_update()
    await session.execute(update(piece).where(piece.occurrence_id.in_(list(await session.scalars(pressed)))).values(pressed_by=None))
    act = ScheduledTaskActRow
    await session.execute(delete(act).where(act.actor_id == user_id))
    # What a colleague did stays with its answer, which can name this person.
    for row in await session.scalars(select(act).where(_in_an_act(user_id)).order_by(act.instance_id, act.operation_id)):
        row.request, row.result = _without(user_id, row.request), _without(user_id, row.result)
    await session.flush()


def _in_an_act(user_id: str):
    return or_(*(cast(column, Text).contains(user_id, autoescape=True) for column in (ScheduledTaskActRow.request, ScheduledTaskActRow.result)))


def _without(user_id: str, said):
    """The same request or answer with nothing where it had this id."""
    if isinstance(said, dict):
        return {key: _without(user_id, value) for key, value in said.items()}
    if isinstance(said, list):
        return [_without(user_id, value) for value in said]
    return None if said == user_id else said
