"""What one person and one synth have between them alone: which run may use it.

It is the person's memory. Only they read, clear or download it, also when they have lost
access to the synth or somebody else owns it now (``agents/memory/with_synth_storage.py``).
A run uses it only if the person was always alone in its conversation. ``memory.py`` asks
``of_run`` in the transaction of ``InstanceMemory._admitted``, after everything that is
asked for the synth's own memory, and with the conversation held: whoever is being added
to it comes before or after.
"""

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import NamedTuple

from sqlalchemy import Select, and_, exists, or_, select, true
from sqlalchemy.orm import Session, aliased

from deerflow.agent_instances.contract import AgentDenied
from deerflow.persistence import memory_items
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentMemoryRow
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


def asks(execution, mode: str) -> bool:
    """Whether it can be so at all, by what the run was admitted with. Any other run costs no question."""
    return mode == "middleware" and execution.work is None and execution.participants == 1


def note_name(instance_id: str) -> str:
    """What the memory is called in the note of a conversation's copy."""
    return WITH_SYNTH + instance_id


def mark(state: PersonState) -> str:
    """Changes with every clearing of it, alone or with everything of the person's."""
    return f"{state.number} {state.cleared_at.isoformat() if state.cleared_at else ''}"


def _state(found) -> PersonState:
    cleared = max(filter(None, (found.cleared_at, found.all_cleared_at)), default=None)
    return PersonState(found.number or 0, found.revision or 0, found.changed_at, cleared)


def _asked(execution) -> Select:
    return may_use(execution.thread_id, execution.instance.id, execution.requester.subject_id)


def state_in(session: Session, execution) -> PersonState | None:
    """The state of this memory if the run may use it now, by one statement. The caller's transaction holds the conversation."""
    found = session.execute(_asked(execution)).one_or_none() if execution.work is None else None
    return None if found is None else _state(found)


def held_by_copy(execution, ids: Collection[str], theirs: Collection[str], *, now: datetime) -> Select:
    """``memory_items.held_by_copy``, and in the same statement whether the run may use this memory, its state and those of *theirs* in it."""
    instance_id, row = execution.instance.id, memory_items.MemoryItemRow
    allowed = _asked(execution).add_columns(AgentConversationRow.thread_id.label("allowed")).subquery()
    memory = memory_items.of_person_with(execution.requester.subject_id, instance_id)
    there = or_(memory_items.noted_in(memory_items.of_bot(instance_id), ids, now=now), and_(allowed.c.allowed.is_not(None), memory_items.noted_in(memory, theirs, now=now)))
    return select(AgentMemoryRow.epoch, *allowed.c, *memory_items.noted_fields(), row.user_id).select_from(AgentMemoryRow).join(allowed, true(), isouter=True).join(row, there, isouter=True).where(AgentMemoryRow.instance_id == instance_id)


class Held(NamedTuple):
    """What the look at a copy found: the synth's epoch and items, and those of its person's memory, whose *state* is ``None`` if the run may not use it."""

    epoch: int
    items: list
    state: PersonState | None = None
    theirs: list = []


def held(rows: Sequence) -> Held:
    if not rows:
        return Held(0, [])
    there = [row for row in rows if row.id is not None]
    return Held(rows[0].epoch, [row for row in there if not row.user_id], _state(rows[0]) if rows[0].allowed else None, [row for row in there if row.user_id])


def of_run(session: Session, execution, *, write: bool) -> tuple[memory_items.Held, PersonState]:
    """The memory of this run's person with its synth, and its state; ``AgentDenied`` if the run may not use it.

    To be changed it is held, and only then has its own row for sure. Held before the state is
    read, so that no clearing comes between.
    """
    user_id, instance_id = execution.requester.subject_id, execution.instance.id
    memory = memory_items.of_person_with(user_id, instance_id)
    held = memory_items.lock(session, memory) if write else None
    if (state := state_in(session, execution)) is None:
        raise AgentDenied("This run does not use what a person has with this synth")
    return held or memory_items.Held(memory, state), state
