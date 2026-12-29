"""What one person and one synth have between them alone: which run may use it.

It is the person's memory. Only they read, clear or download it, also when they have lost
access to the synth or somebody else owns it now (``agents/memory/with_synth_storage.py``).
A run uses it only if the person was always alone in its conversation. ``memory.py`` asks
``of_run`` in the transaction of ``InstanceMemory._admitted``, after everything that is
asked for the synth's own memory, and with the conversation held: whoever is being added
to it comes before or after.
"""

from datetime import datetime
from typing import NamedTuple

from sqlalchemy import Select, and_, exists, or_, select
from sqlalchemy.orm import Session, aliased

from deerflow.agent_instances.contract import AgentDenied
from deerflow.persistence import memory_items
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow
from deerflow.persistence.memory_clearings import WHOLE, WITH_SYNTH, MemoryClearingRow
from deerflow.persistence.run.model import RunRow

# Telegram's has one person, and nobody can be added. An assignment's belongs to a task, which others read.
_KINDS = ("conversation", "telegram")


class PersonState(NamedTuple):
    """The memory's own row as a run needs it, or what stands for a missing one: nothing was ever kept."""

    number: int = 0
    revision: int = 0
    changed_at: datetime | None = None
    #: The last clearing of this memory, alone or with everything of the person's.
    cleared_at: datetime | None = None


def may_use(thread_id: str, instance_id: str, user_id: str) -> Select:
    """One row if a run in this conversation may use what this person has with this synth, with the state of that memory; no row if not.

    Whoever asks holds the conversation. Somebody who has left counts like somebody who is
    there. A run without a person is somebody else's. ``begun_alone`` says what the other two
    cannot: that nothing of anybody else's was there from the start, as in a shared copy
    that is continued. Empty means unknown, and only true counts.
    """
    bound, person, run = AgentConversationRow, AgentConversationParticipantRow, RunRow
    own, whole = aliased(MemoryClearingRow), aliased(MemoryClearingRow)
    memory = memory_items.of_person_with(user_id, instance_id)
    present = exists().where(person.thread_id == thread_id, person.user_id == user_id, person.left_at.is_(None))
    not_alone = exists().where(person.thread_id == thread_id, or_(person.user_id != user_id, person.left_at.is_not(None)))
    not_theirs = exists().where(run.thread_id == thread_id, or_(run.user_id.is_(None), run.user_id != user_id))
    return (
        select(own.number, own.revision, own.changed_at, own.cleared_at, whole.cleared_at.label("all_cleared_at"))
        .select_from(bound)
        .join(own, and_(own.user_id == memory.user_id, own.agent_name == WITH_SYNTH + instance_id), isouter=True)
        .join(whole, and_(whole.user_id == memory.user_id, whole.agent_name == WHOLE), isouter=True)
        .where(bound.thread_id == thread_id, bound.instance_id == instance_id, bound.requester_id == user_id, bound.kind.in_(_KINDS), bound.begun_alone.is_(True), present, ~not_alone, ~not_theirs)
    )


def of_run(session: Session, execution, *, write: bool) -> tuple[memory_items.Held, PersonState]:
    """The memory of this run's person with its synth, and its state; ``AgentDenied`` if the run may not use it.

    To be changed it is held, and only then has its own row for sure. Held before the state is
    read, so that no clearing comes between.
    """
    user_id, instance_id = execution.requester.subject_id, execution.instance.id
    memory = memory_items.of_person_with(user_id, instance_id)
    held = memory_items.lock(session, memory) if write else None
    found = session.execute(may_use(execution.thread_id, instance_id, user_id)).one_or_none()
    if found is None or execution.work is not None:
        raise AgentDenied("This run does not use what a person has with this synth")
    cleared = max(filter(None, (found.cleared_at, found.all_cleared_at)), default=None)
    state = PersonState(found.number or 0, found.revision or 0, found.changed_at, cleared)
    return held or memory_items.Held(memory, state), state
