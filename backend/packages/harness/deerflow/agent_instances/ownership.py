"""Who owns a synth, as an account turned off, on or released and an administrator change it.

Every function borrows the caller's transaction. Locks are taken in one order
everywhere: the keys of the people concerned, then Spaces, then the rows of the
synths by id. A change reads a synth's owner under its row lock and acts only when
it is still the one the synth was chosen by, so whichever change commits second
finds what the first one set. Nothing here locks a thread, moves a generation or
touches a Home.
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.orm import aliased

from deerflow.agent_instances.contract import PRIVATE, SHARED
from deerflow.persistence.agent_instances.model import (
    AgentConversationParticipantRow,
    AgentConversationRow,
    AgentInstanceGrantRow,
    AgentInstanceRow,
    AgentLifecycleRow,
    AgentMemoryRow,
    SynthLibraryEntryRow,
)
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.user_context import DEFAULT_USER_ID

ACCOUNT_OFF, SEAT_RELEASED = "account-off", "seat-released"
LIVE = ("active", "suspended")
#: Who resolved a lifecycle operation that an account command gave up.
ACCOUNTS_HOST = "host:accounts"


@dataclass(frozen=True)
class OwnersLost:
    """``ownerless``: the people's synths that have no owner now; ``operations_abandoned``: what this run gave up."""

    ownerless: int = 0
    operations_abandoned: int = 0


async def hold_people(session, user_ids) -> None:
    """Take each person's key until the transaction ends: no sharing, creation or owner change of theirs commits meanwhile.

    SQLite has one writer at a time and needs nothing.
    """
    connection = await session.connection()
    if connection.dialect.name != "postgresql":
        return
    for user_id in sorted(set(user_ids)):
        await session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": "agent-personal:" + user_id})


async def _locked(session, *where):
    """The synths' rows as they are now, locked by id."""
    return list((await session.scalars(select(AgentInstanceRow).where(*where).order_by(AgentInstanceRow.id).with_for_update().execution_options(populate_existing=True))).all())


async def _abandon(session, rows, *where, now) -> int:
    """Give up pending operations of these locked synths, without asking whether what they closed is fenced.

    The status before the operation comes back: the preparation of a run keeps one
    workspace for a Home, and confirms the fence of one still being closed or
    refuses the start. A deleted synth stays deleted.
    """
    found = {row.id: row for row in rows}
    if not found:
        return 0
    pending = (
        await session.scalars(
            select(AgentLifecycleRow)
            .where(AgentLifecycleRow.instance_id.in_(found), AgentLifecycleRow.phase == "pending", *where)
            .order_by(AgentLifecycleRow.instance_id, AgentLifecycleRow.generation.desc())
            .execution_options(populate_existing=True)
        )
    ).all()
    for operation in pending:
        operation.phase, operation.resolved_by = "abandoned", ACCOUNTS_HOST
        row = found[operation.instance_id]
        if row.status != "deleted":
            row.status = "suspended" if operation.prior_status == "deleted" else operation.prior_status
            row.updated_at = now
    return len(pending)


def _without_owner(row, reason, now) -> None:
    row.owner_id, row.previous_owner_id, row.ownerless_since, row.ownerless_reason = None, row.owner_id, now, reason
    row.updated_at = now


async def set_owner(session, row, owner_id, *, how, by, seen, now) -> None:
    """Make a person the owner of a locked synth. The owner holds no sharing row."""
    row.owner_id = owner_id
    row.previous_owner_id = row.ownerless_since = row.ownerless_reason = None
    row.owner_since, row.owner_set_by, row.owner_set_how, row.owner_seen_at = now, by, how, seen
    row.updated_at = now
    held = await session.get(AgentInstanceGrantRow, (row.id, owner_id), with_for_update=True, populate_existing=True)
    if held is not None:
        await session.delete(held)


async def keep_access(session, row, user_id, *, by, now) -> None:
    """The person who owned a synth stays one it is shared with, and needs no telling."""
    held = await session.get(AgentInstanceGrantRow, (row.id, user_id), with_for_update=True, populate_existing=True)
    if held is None:
        session.add(AgentInstanceGrantRow(instance_id=row.id, user_id=user_id, shared_by=by, shared_at=now, seen_at=now))


async def accounts_turned_off(session, user_ids, *, now: datetime) -> OwnersLost:
    """Every shared synth of these people loses its owner, and the operations they began are given up.

    A private synth waits for its owner; one still being created is left to be
    removed as unfinished. No synth that loses its owner keeps a pending operation,
    whoever began it, because nobody could end the pause.
    """
    ids = sorted(set(user_ids))
    if not ids:
        return OwnersLost()
    await hold_people(session, ids)
    began = select(AgentLifecycleRow.instance_id).where(AgentLifecycleRow.phase == "pending", AgentLifecycleRow.actor_id.in_(ids))
    rows = await _locked(session, or_(AgentInstanceRow.owner_id.in_(ids), AgentInstanceRow.id.in_(began)))
    lost = [row for row in rows if row.owner_id in ids and row.sharing == SHARED and row.status in LIVE]
    abandoned = await _abandon(session, lost, now=now)
    abandoned += await _abandon(session, [row for row in rows if row not in lost], AgentLifecycleRow.actor_id.in_(ids), now=now)
    for row in lost:
        _without_owner(row, ACCOUNT_OFF, now)
    await session.flush()
    count = select(func.count()).select_from(AgentInstanceRow).where(AgentInstanceRow.previous_owner_id.in_(ids), AgentInstanceRow.ownerless_reason == ACCOUNT_OFF, AgentInstanceRow.status.in_(LIVE))
    return OwnersLost(await session.scalar(count), abandoned)


async def accounts_turned_on(session, user_ids, *, now: datetime) -> int:
    """Give these people back the synths that still have no owner because their account was off.

    ``user_ids`` hold their keys already and are read as on under them. No limit applies.
    """
    ids = sorted(set(user_ids))
    if not ids:
        return 0
    rows = await _locked(
        session,
        AgentInstanceRow.owner_id.is_(None),
        AgentInstanceRow.previous_owner_id.in_(ids),
        AgentInstanceRow.ownerless_reason == ACCOUNT_OFF,
        AgentInstanceRow.status.in_(LIVE),
    )
    for row in rows:
        await set_owner(session, row, row.previous_owner_id, how="returned", by=None, seen=now, now=now)
    return len(rows)


def leaves_with_owner(row) -> bool:
    """Whether a released owner's synth is deleted: a private one, and one nobody can finish creating."""
    return row.status != "deleted" and (row.sharing == PRIVATE or row.status == "provisioning")


async def lock_synths_of(session, user_id):
    """Every synth this person owns, and every one that lost them as its owner."""
    return await _locked(session, or_(AgentInstanceRow.owner_id == user_id, AgentInstanceRow.previous_owner_id == user_id))


async def seat_released(session, rows, user_id, *, now: datetime) -> int:
    """The shared synths of a released person, locked by ``lock_synths_of``, have no owner for good."""
    owned = [row for row in rows if row.owner_id == user_id and row.sharing == SHARED and row.status in LIVE]
    waiting = [row for row in rows if row.previous_owner_id == user_id and row.ownerless_reason == ACCOUNT_OFF and row.status != "deleted"]
    await _abandon(session, owned, now=now)
    for row in owned:
        _without_owner(row, SEAT_RELEASED, now)
    for row in waiting:
        row.ownerless_reason, row.updated_at = SEAT_RELEASED, now
    return len(owned) + len(waiting)


async def remove_sharing(session, user_id) -> int:
    """Nothing is shared with this person any more."""
    rows = (await session.scalars(select(AgentInstanceGrantRow).where(AgentInstanceGrantRow.user_id == user_id).order_by(AgentInstanceGrantRow.instance_id).with_for_update())).all()
    for row in rows:
        await session.delete(row)
    return len(rows)


async def forget(session, instance_ids) -> None:
    """What a deleted synth remembered, and who saved what to its library."""
    for model in (AgentMemoryRow, SynthLibraryEntryRow):
        await session.execute(delete(model).where(model.instance_id.in_(instance_ids)))


async def conversations_left_empty(session, user_id) -> int:
    """How many conversations this released person was the last participant of, on synths that are not deleted.

    A participant counts while they have not left and their seat is not released,
    whatever the state of their account or of their access to the synth.
    """
    mine, other, account = AgentConversationParticipantRow, aliased(AgentConversationParticipantRow), aliased(UserRow)
    remaining = (
        select(other.user_id)
        .outerjoin(account, account.id == other.user_id)
        .where(
            other.thread_id == mine.thread_id,
            other.user_id != user_id,
            other.left_at.is_(None),
            or_(other.user_id == DEFAULT_USER_ID, (account.id.is_not(None)) & account.released_at.is_(None)),
        )
        .correlate(mine)
        .exists()
    )
    return await session.scalar(
        select(func.count())
        .select_from(mine)
        .join(AgentConversationRow, AgentConversationRow.thread_id == mine.thread_id)
        .join(AgentInstanceRow, AgentInstanceRow.id == AgentConversationRow.instance_id)
        .join(ThreadMetaRow, ThreadMetaRow.thread_id == mine.thread_id)
        .where(mine.user_id == user_id, mine.left_at.is_(None), AgentConversationRow.kind.in_(("conversation", "telegram")), AgentInstanceRow.status != "deleted", ~remaining)
    )
