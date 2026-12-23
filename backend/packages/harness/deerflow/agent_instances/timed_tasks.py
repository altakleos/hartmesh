"""Tasks that a synth does at set times. They are built in parts, and no setting opens them before the last one.

Read ``SYNTH_TASKS_READY`` through this module at the moment of use, never by
name at import. Closed, every released answer and text stays as it was; until
then ``GET /api/features`` says nothing of them.
"""

from sqlalchemy import or_, select, true

from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow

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


async def took_too_long(session, attempt: AgentWorkAttemptRow) -> bool:
    """Whether this attempt reached the time limit of its task. A resumed one has another identity and no limit."""
    if not SYNTH_TASKS_READY:
        return False
    piece = ScheduledTaskPieceRow
    limit = select(piece.limit_at).where(piece.work_id == attempt.work_id, piece.activation_id == attempt.activation_id)
    return await session.scalar(limit) is not None
