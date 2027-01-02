"""The people in a synth's conversation: who they are, adding, leaving and the end of it.

Reading one is the read rule of ``AgentConversations``; this module changes it.
Every change locks the thread's row and then the synth's row, as run admission,
run bookkeeping and the Delete route do, and asks the read rule again under
those locks. What it refuses is a ``PeopleRefusal``, whose sentence the caller
words, because the names in it are the host's.
"""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import func, select

from deerflow.access import conversations as conversations_access
from deerflow.access import synths as agent_access
from deerflow.agent_instances import areas
from deerflow.agent_instances.contract import PRIVATE, AgentDenied, ResidentFilesBusy
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentInstanceRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.thread_reads.colleagues import high_water
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef

LEFT, DELETED = "left", "deleted"


class PeopleRefusal(Exception):
    """A change of the people in a conversation that is refused now, after the read rule."""

    def __init__(self, reason, **extra):
        super().__init__(reason)
        self.reason = reason
        self.extra = extra


class ReservedElsewhere(Exception):
    """The last person cannot leave while other work of the conversation is in flight."""


def here(thread_id):
    """The current participants of a conversation, in SQL.

    People who left are out of it. People whose seat was released never come
    back. A person whose account is turned off or whose access was removed is
    still in it, because their conversations come back with it.
    """
    row = AgentConversationParticipantRow
    released = select(UserRow.id).where(UserRow.id == row.user_id, UserRow.released_at.is_not(None)).correlate(row).exists()
    return row.thread_id == thread_id, row.left_at.is_(None), ~released


async def current(session, thread_id):
    """The current participants' rows, in the order they came."""
    row = AgentConversationParticipantRow
    return (await session.scalars(select(row).where(*here(thread_id)).order_by(row.added_at, row.user_id))).all()


async def current_by_thread(session, thread_ids):
    """Each of these conversations' current participants, in the order they came."""
    row = AgentConversationParticipantRow
    found = {thread_id: [] for thread_id in thread_ids}
    if thread_ids:
        for thread_id, user_id in await session.execute(select(row.thread_id, row.user_id).where(row.thread_id.in_(thread_ids), *here(row.thread_id)[1:]).order_by(row.added_at, row.user_id)):
            found[thread_id].append(user_id)
    return found


async def in_it_alone(authority, thread_id, user_id) -> bool:
    """Whether nobody else was ever in this conversation."""
    row = AgentConversationParticipantRow
    async with authority._sf() as session:
        people = (await session.scalars(select(row.user_id).where(row.thread_id == thread_id))).all()
        return conversations_access.only_participant(people, user_id)


async def _locked(authority, session, thread_id, *, actor=None, instance_id=None):
    """The binding and the synth of a conversation that still exists, with the thread's row and then the synth's locked."""
    await authority.instances._reserve_writer(session)
    thread = await session.get(ThreadMetaRow, thread_id, with_for_update=True, populate_existing=True)
    binding = await session.get(AgentConversationRow, thread_id)
    if thread is None or binding is None or (instance_id is not None and binding.instance_id != instance_id):
        raise AgentDenied("Agent conversation is unavailable")
    synth = await session.get(AgentInstanceRow, binding.instance_id, with_for_update=True, populate_existing=True)
    if actor is not None:
        await authority.instances._human(actor, session=session)
        if not await authority._reads(session, thread_id, actor.subject_id):
            raise AgentDenied("Agent conversation is unavailable")
    return thread, binding, synth


async def participants(authority, *, actor, instance_id, thread_id):
    """The current participants, for a person who meets the read rule."""
    if not await authority.allowed(actor=actor, thread_id=thread_id):
        raise AgentDenied("Agent conversation is unavailable")
    async with authority._sf() as session:
        binding = await session.get(AgentConversationRow, thread_id)
        if binding is None or binding.instance_id != instance_id:
            raise AgentDenied("Agent conversation is unavailable")
        rows = await current(session, thread_id)
        return binding.kind, binding.requester_id, rows


async def add(authority, *, actor, instance_id, thread_id, person_id, sql_history=False):
    """Put a colleague in the conversation; also while the synth is paused or has no owner."""
    async with authority._sf() as session, session.begin():
        _thread, binding, synth = await _locked(authority, session, thread_id, actor=actor, instance_id=instance_id)
        await check_addition(session, binding, synth)
        row = await check_person(authority, session, thread_id, instance_id, person_id)
        return await admit_person(session, row, actor, sql_history=sql_history)


async def check_addition(session, binding, synth):
    thread_id = binding.thread_id
    if synth.sharing == PRIVATE:
        raise PeopleRefusal("synth-private")
    if binding.kind != "conversation":
        raise PeopleRefusal(f"{binding.kind}-conversation", **({"work_id": binding.work_id} if binding.kind == "assignment" else {}))
    # Somebody in it would keep an unfinished branch from being removed when its making fails.
    if await areas.being_made(session, thread_id):
        raise ResidentFilesBusy(synth.name)


async def check_person(authority, session, thread_id, instance_id, person_id):
    person = PrincipalRef("human", person_id)
    if await agent_access.access(session, instance_id, person_id) is None:
        raise PeopleRefusal("no-access", user_id=person_id)
    try:
        await authority.instances._human(person, session=session)
    except AgentDenied:
        raise PeopleRefusal("person-unavailable", user_id=person_id) from None
    row = await session.get(AgentConversationParticipantRow, (thread_id, person_id), with_for_update=True, populate_existing=True)
    if row is None:
        row = AgentConversationParticipantRow(thread_id=thread_id, user_id=person_id)
    elif row.left_at is None:
        raise PeopleRefusal("already-participant", user_id=person_id)
    return row


async def admit_person(session, row, actor, *, sql_history):
    session.add(row)
    thread_id = row.thread_id
    row.left_at, row.added_by, row.added_at = None, actor.subject_id, datetime.now(UTC)
    row.participation_id = uuid4().hex
    row.seen_message_seq = await high_water(session, thread_id) if sql_history else 0
    row.colleague_version = 0
    row.pinned = row.archived = False
    return row


def _end_participation(row):
    row.left_at = datetime.now(UTC)
    row.participation_id = None
    row.seen_message_seq = row.colleague_version = 0


async def leave(authority, *, actor, instance_id, thread_id, reserved):
    """Take the conversation off one person's lists; the last one deletes it, only under its reservation.

    ``deleted`` means that its thread row is gone in this transaction: the
    caller, who holds the reservation, removes the rest.
    """
    async with authority._sf() as session, session.begin():
        thread, binding, _synth = await _locked(authority, session, thread_id, actor=actor, instance_id=instance_id)
        if binding.kind != "conversation":
            raise PeopleRefusal(f"{binding.kind}-conversation", **({"work_id": binding.work_id} if binding.kind == "assignment" else {}))
        if conversations_access.has_others((row.user_id for row in await current(session, thread_id)), actor.subject_id):
            row = await session.get(AgentConversationParticipantRow, (thread_id, actor.subject_id), populate_existing=True)
            _end_participation(row)
            return LEFT
        if not reserved:
            raise ReservedElsewhere()
        await ends(session, thread_id)
        await session.delete(thread)
        return DELETED


async def ends(session, thread_id):
    """Nobody is in it any more, in the transaction that deletes its thread row.

    Otherwise it looks like one that lost that row, and what a deleted account
    has in it would stay for the sake of somebody who no longer has it either.
    """
    for row in await current(session, thread_id):
        _end_participation(row)


async def require_alone(authority, session, thread_id, user_id):
    """Refuse to delete a conversation others are in. The caller has admitted the person, and holds the locks to keep the answer."""
    binding = await session.get(AgentConversationRow, thread_id)
    if binding is None:
        return
    if binding.kind == "assignment":
        raise PeopleRefusal("assignment-conversation", work_id=binding.work_id)
    people = [row.user_id for row in await current(session, thread_id)]
    if conversations_access.has_others(people, user_id):
        raise PeopleRefusal("not-alone", participant_count=len(people))


def _nobody_remains():
    binding, row = AgentConversationRow, AgentConversationParticipantRow
    ever = select(row.thread_id).where(row.thread_id == binding.thread_id).correlate(binding).exists()
    now = select(row.thread_id).where(*here(binding.thread_id)).correlate(binding).exists()
    return (
        select(binding.thread_id)
        .join(ThreadMetaRow, ThreadMetaRow.thread_id == binding.thread_id)
        .join(AgentInstanceRow, AgentInstanceRow.id == binding.instance_id)
        .where(binding.kind.in_(("conversation", "telegram")), AgentInstanceRow.status != "deleted", ever, ~now)
    )


async def nobody_remains(authority):
    """Conversations nobody can ever read again: people were in them, and none is now.

    One that never had a participant is not among them: the upgrade leaves an
    old one whose people were all released, and it is kept.
    """
    async with authority._sf() as session:
        return (await session.scalars(_nobody_remains().order_by(AgentConversationRow.thread_id))).all()


async def delete_if_nobody_remains(authority, thread_id):
    """Delete its thread row under the locks, for a caller who holds the reservation and removes the rest."""
    async with authority._sf() as session, session.begin():
        try:
            thread, _binding, _synth = await _locked(authority, session, thread_id)
        except AgentDenied:
            return False
        if await session.scalar(select(func.count()).select_from(_nobody_remains().where(AgentConversationRow.thread_id == thread_id).subquery())) == 0:
            return False
        await session.delete(thread)
        return True
