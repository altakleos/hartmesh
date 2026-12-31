"""What a reader is to the task a message is about, read in the same statement as the message's source.

With access to a synth nobody reads every task of it yet, and its owner has not
every task in hand: ``task_access`` decides both. So a source query gets one
more column for each task it reads. A task that its reader may not read takes
the whole message away, as if the access to the synth were gone. For any other
the relation to the task stands where the one to the synth stood, as
``in-hand/owner`` or ``reads/shared``: ``agent_access.manages`` refuses such a
value, so that nobody takes whoever owns the synth for whoever has the task.

Until scheduled tasks are ready no query changes, and the synth's owner has
every task of it in hand.
"""

from sqlalchemy import and_, case, func, inspect, or_, select

from app.telegram_bots.producer import SourceEnded
from app.telegram_bots.statement_aliases import aliased
from deerflow.access import synths as agent_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentDenied
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramOutboxRow
from deerflow.persistence.user.directory import reads_as_address
from deerflow.persistence.user.model import UserRow


class TaskUnread(AgentDenied, SourceEnded):
    """The reader may not read the task, at least not any more: a refusal to whoever asks, and the end of a message, which nothing tries again."""

    def __init__(self):
        super().__init__("Task is unavailable", reason="denied")


# The alias of an assignment that a message names without being about it.
BESIDE = "task_beside"
_NO_TASK, _UNREAD = "", "unread"
# Rows that name their task, for a source that does not read the assignment itself.
_NAMES_A_TASK = (HumanInputRequestRow, TelegramOutboxRow, TelegramActRow)


def _relation(work_id, user_id):
    """``work_id`` is a column of the query, or a value. ``AgentWorkRow`` itself cannot be named again within the query, so there the rule is written out."""
    if work_id is AgentWorkRow.id:
        held = case((AgentWorkRow.instance_id == AgentInstanceRow.id, task_access.relation(user_id)), else_=None)
    else:
        held = task_access.relation(user_id, work_id)
    found = func.coalesce(held, _UNREAD)
    return found if isinstance(work_id, str) else case((work_id.is_(None), _NO_TASK), else_=found)


def with_relations(query, user_id, *, work_id=None):
    """The query, with a column for each task whose rows it reads. ``work_id`` is one that it does not read."""
    if not timed_tasks.SYNTH_TASKS_READY:
        return query
    if work_id is not None:
        query = query.add_columns(_relation(work_id, user_id))
    rows = [found["entity"] for found in query.column_descriptions if found["entity"] is not None and found["expr"] is found["entity"]]
    works = [row for row in rows if inspect(row).mapper.class_ is AgentWorkRow and getattr(inspect(row), "name", None) != BESIDE]
    ids = [AgentWorkRow.id if row is AgentWorkRow else row.id for row in works] or [row.work_id for row in rows if inspect(row).mapper.class_ in _NAMES_A_TASK]
    return query.add_columns(*(_relation(work_id, user_id) for work_id in ids)) if ids else query


def related(rows, width, *, unread=False):
    """Rows of ``with_relations`` as the source knows them, ``width`` columns, with the relation to the first task of each.

    ``unread`` is for a source that shows nothing and only ends work, which the synth's owner does with any.
    """
    if not rows or len(rows[0]) == width:
        return rows
    told = []
    for row in rows:
        tasks = [held for held in row[width:] if held]
        if _UNREAD in tasks and not unread:
            raise TaskUnread()
        told.append((*row[:2], f"{tasks[0]}/{row[2].rpartition('/')[2]}", *row[3:width]) if tasks else tuple(row[:width]))
    return told


def access_to(work_id, user_id, access):
    """The same as a column, for a query of its own that reads the relation to the synth as ``access``. Without a task it stays that one."""
    if work_id is None or not timed_tasks.SYNTH_TASKS_READY:
        return access
    held = task_access.relation(user_id, work_id)
    return case((held.is_not(None), held + "/" + access))


async def relation_to(session, work_id, user_id, held):
    """The same for one task, where only the relation to the synth was read."""
    if not timed_tasks.SYNTH_TASKS_READY:
        return held
    query = select(task_access.relation(user_id)).select_from(AgentWorkRow).join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id)
    found = await session.scalar(query.where(AgentWorkRow.id == work_id))
    if found is None:
        raise TaskUnread()
    return f"{found}/{held}"


def holder_name(work_id, user_id, owners):
    """The name of whoever the task waits for instead of this reader, as a column. ``owners`` is what the synth's owner is called until scheduled tasks are ready."""
    if not timed_tasks.SYNTH_TASKS_READY:
        return owners
    name = task_access.who_else(user_id, UserRow.display_name, account=aliased(UserRow))
    if work_id is AgentWorkRow.id:
        # As in ``_relation``: the query reads the assignment itself, with its synth.
        return case((AgentWorkRow.instance_id == AgentInstanceRow.id, name))
    query = select(name).select_from(AgentWorkRow).join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id)
    return query.where(AgentWorkRow.id == work_id).correlate_except(AgentWorkRow, AgentInstanceRow).scalar_subquery()


def name_shown(name: str | None) -> str | None:
    """What ``holder_name`` read, for a message. Without a name the web shows the address, and nobody gets one in a chat: there it is a colleague."""
    if not timed_tasks.SYNTH_TASKS_READY:
        return name
    name = (name or "").strip()
    return name if name and not reads_as_address(name) else None


# A message sent before scheduled tasks were ready keeps the relation to the synth it was made with.
# Its text and buttons are checked against that one; what a button does is decided by the relation of now.


def _to_the_task(held) -> str | None:
    return held.partition("/")[0] if isinstance(held, str) and "/" in held else None


def has_in_hand(held) -> bool:
    """Whether the reader is whoever starts, changes and reviews the task, and hears how it went."""
    task = _to_the_task(held)
    return agent_access.manages(held) if task is None else task == task_access.IN_HAND


def waits_for_reader(held, purpose) -> bool:
    """Whether a question of the task waits for this reader: whoever has it in hand, and everybody else who reads it unless it is a review."""
    return has_in_hand(held) or purpose != "review" and _to_the_task(held) == task_access.READS


def waits_in_query(person, purpose):
    """``waits_for_reader`` in SQL, for a query on ``AgentWorkRow`` and ``AgentInstanceRow`` once scheduled tasks are ready."""
    held = task_access.relation(person)
    return or_(held == task_access.IN_HAND, and_(held == task_access.READS, purpose != "review"))


def is_told(held, person, before) -> bool:
    """Whether this reader hears of a result, a failure or a change by somebody else: whoever has the task in hand. ``before``: who heard of it until then."""
    return person in before if _to_the_task(held) is None else has_in_hand(held)


def may_start(held) -> bool:
    """Whether this reader starts work on the task, or resumes it."""
    return _to_the_task(held) is None or has_in_hand(held)


def may_stop(held, *, started: bool) -> bool:
    """Whether this reader ends work on the task. ``started``, that they began it, counts until scheduled tasks are ready."""
    return has_in_hand(held) or owns_the_synth(held) or started and _to_the_task(held) is None


def owns_the_synth(held) -> bool:
    """What stays with the synth's owner, whoever has the task: its files, its priority, its due date, and ending any work of it."""
    return agent_access.manages(held.rpartition("/")[2] if isinstance(held, str) else held)
