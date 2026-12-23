"""Tasks that a synth does at set times. They are built in parts, and no setting opens them before the last one.

Read ``SYNTH_TASKS_READY`` through this module at the moment of use, never by
name at import. Closed, every released answer and text stays as it was; until
then ``GET /api/features`` says nothing of them.
"""

from datetime import UTC, datetime

from sqlalchemy import or_, select, true

from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow, HumanInputResponseRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import Held, ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ACTIVE_RUN_STATUSES

SYNTH_TASKS_READY = False


def listed():
    """Leaves an assignment made for a set time out of every list until it was started: it can still be taken back."""
    if not SYNTH_TASKS_READY:
        return true()
    for_a_time = select(ScheduledTaskPieceRow.occurrence_id).where(ScheduledTaskPieceRow.work_id == AgentWorkRow.id).correlate(AgentWorkRow).exists()
    started = select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.work_id == AgentWorkRow.id).correlate(AgentWorkRow).exists()
    return or_(~for_a_time, started)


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


async def newest(session, task_id: str) -> str | None:
    """The assignment a task made last, once it was started."""
    piece, time = ScheduledTaskPieceRow, ScheduledTaskRunRow
    started = select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.work_id == piece.work_id).exists()
    return await session.scalar(select(piece.work_id).join(time, time.id == piece.occurrence_id).where(piece.task_id == task_id, started).order_by(time.occurrence_seq.desc()).limit(1))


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
