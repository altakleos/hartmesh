"""How old words are that a form took over from a task, an assignment or a conversation.

The request only names where the words came from. The host takes the age from
its own records.
"""

from datetime import UTC, datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from deerflow.access import conversations as conversations_access
from deerflow.access import schedules as schedules_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances.conversations import AgentConversations
from deerflow.agent_instances.work_contract import WordsFrom
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow
from deerflow.persistence.scheduled_tasks.model import SYNTH_CONTEXT_MODE, ScheduledTaskRow
from deerflow.persistence.scheduled_tasks.sql import written_with_the_task
from deerflow.persistence.thread_meta.beginning import OLD, conversation_began
from deerflow.persistence.thread_meta.model import ThreadMetaRow


async def words_since(session: AsyncSession, given: WordsFrom, user_id: str, words: str, done: str | None, *, copy_to: ScheduledTaskRow | None = None) -> tuple[datetime | None, datetime | None]:
    """From when the words and "done when" count; None is from the time of writing.

    A text that is the source's keeps its age; the form trims what it sends, so
    both sides are compared trimmed. A text that the request names as unaltered
    and that the source does not show so (it changed, or is gone, or is not for
    this person to see) counts as old. A conversation holds no text to compare
    with, so what is named unaltered is as old as it.
    """
    if given.thread_id is not None:
        began = await _conversation(session, given.thread_id, user_id) if given.unaltered else None
        return tuple(began if text and name in given.unaltered else None for name, text in (("words", words), ("done", done)))
    if given.task_id is not None:
        source = await _task(session, given.task_id, user_id, copy_to)
    else:
        source = await _assignment(session, given, user_id)

    def counts(name, text, theirs, since):
        if not text:
            return None
        if theirs and text.strip() == theirs.strip():
            return since
        return OLD if name in given.unaltered else None

    return tuple(counts(name, text, *found) for name, text, found in zip(("words", "done"), (words, done), source or ((None, None), (None, None)), strict=True))


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


async def _conversation(session, thread_id, user_id) -> datetime:
    """When it began, if this person may read it; otherwise old."""
    own = and_(~AgentConversations._bound(ThreadMetaRow.thread_id), conversations_access.owned_by(ThreadMetaRow, user_id))
    return await conversation_began(session, thread_id, or_(own, ThreadMetaRow.thread_id.in_(AgentConversations.readable_threads(user_id))))


async def _task(session, task_id, user_id, copy_to):
    row = await session.get(ScheduledTaskRow, task_id)
    if row is None:
        return None
    if row.context_mode == SYNTH_CONTEXT_MODE:
        if not await task_access.may_read_task(session, task_id, user_id):
            return None
    elif not schedules_access.owned_by(row, user_id):
        return None
    if copy_to is not None and row.prompt.strip() == copy_to.prompt.strip():
        from deerflow.scheduler.instruction_sources import copy_prompt

        await copy_prompt(session, row, copy_to)
    details = await session.get(ScheduledTaskDetailsRow, task_id)

    async def since(moment):
        if not written_with_the_task(moment, row.created_at):
            return _aware(moment)
        made = _aware(row.created_at)
        return made if row.origin_thread_id is None else min(made, await conversation_began(session, row.origin_thread_id))

    done = details.done_when if details is not None else None
    return (row.prompt, await since(row.prompt_changed_at)), (done, await since(row.done_when_changed_at) if done else None)


async def _assignment(session, given, user_id):
    if not await task_access.may_read(session, given.work_id, user_id):
        return None
    row = await session.get(AgentWorkRow, given.work_id)
    if not given.suggestion:
        since, _kind = await AgentConversations._words_of(session, row.instance_id, row.id)
        return (row.objective, since), (row.success_criteria, since)
    query = select(AgentWorkEventRow).where(AgentWorkEventRow.work_id == row.id, AgentWorkEventRow.action == "suggest", AgentWorkEventRow.actor_kind == "nonhuman")
    event = await session.scalar(query.order_by(AgentWorkEventRow.revision.desc()).limit(1))
    if event is None:
        return None
    # The words came out of the conversation that the synth worked in.
    attempt = await session.get(AgentWorkAttemptRow, event.request.get("attempt_id"))
    began = OLD if attempt is None or attempt.thread_id is None else await conversation_began(session, attempt.thread_id)
    return (event.request["statement"], began), (None, None)
