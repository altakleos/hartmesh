"""Who owns a synth, and everything that changes it.

Its owner hands a shared one over; an account turned off, on or released and an
administrator change it too. The owner is one column of the synth's row and
everything the owner may do follows from it.

Every function but ``hand_over`` borrows the caller's transaction. Locks are taken
in one order everywhere: the keys of the people concerned, then Spaces, then the
rows of the synths by id. A change reads a synth's owner under its row lock and acts
only when it is still the one the synth was chosen by, so whichever change commits
second finds what the first one set. Nothing here locks a thread, moves a
generation, touches a Home or stops a reply.
"""

from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import aliased

from deerflow.access import synths as agent_access
from deerflow.agent_instances import jobs, timed_tasks
from deerflow.agent_instances.contract import PRIVATE, SHARED, AgentConflict, AgentDenied, IsOwner, PersonUnavailable, SynthOwnerLimit, SynthPrivate
from deerflow.agent_instances.directory import InstanceDirectory
from deerflow.config import agents_api_config
from deerflow.persistence.agent_instances.model import (
    AgentConversationParticipantRow,
    AgentConversationRow,
    AgentInstanceGrantRow,
    AgentInstanceRow,
    AgentLifecycleRow,
    AgentMemoryMarkRow,
    SynthLibraryEntryRow,
)
from deerflow.persistence.memory_items import forget_synths
from deerflow.persistence.service_connections.model import SynthConnectionGrantRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.access import HeldConnectionGrantRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.user_context import DEFAULT_USER_ID
from deerflow.utils.file_io import await_drained

HAND_OVER, ASSIGN_OWNER = "hand-over", "assign-owner"
# Recorded beside the lifecycle's operations, which stop the synth's work; these do not.
OWNER_CHANGES = frozenset({HAND_OVER, ASSIGN_OWNER})
ACCOUNT_OFF, SEAT_RELEASED = "account-off", "seat-released"
LIVE = ("active", "suspended")
#: Who resolved a lifecycle operation that an account command gave up.
ACCOUNTS_HOST = "host:accounts"


@dataclass(frozen=True)
class OwnersLost:
    """``ownerless``: the people's synths that have no owner now; ``operations_abandoned``: what this run gave up."""

    ownerless: int = 0
    operations_abandoned: int = 0


def person_key(user_id):
    """The statement that takes one person's key on PostgreSQL."""
    return select(func.pg_advisory_xact_lock(func.hashtext("agent-personal:" + user_id)))


async def hold_people(session, user_ids) -> None:
    """Take each person's key until the transaction ends: no sharing, creation or owner change of theirs commits meanwhile.

    Taken before any row: their keys in the order of their ids, then Space, thread,
    account and synth rows. SQLite has one writer at a time and needs nothing.
    """
    if session.get_bind().dialect.name == "postgresql":
        for user_id in sorted(user_id for user_id in set(user_ids) if InstanceDirectory.is_person_id(user_id)):
            await session.execute(person_key(user_id))


async def lock_synth(session, instance_id):
    """The synth's row, locked after its Home's, as every transaction that also locks the Home takes them.

    A change of owner writes a completed operation that refers to the Home, which
    holds the Home's row too: taken in the other order it would wait in a circle
    with a reply's admission or a lifecycle change. None without a row.
    """
    home_id = await session.scalar(select(AgentInstanceRow.home_id).where(AgentInstanceRow.id == instance_id))
    if home_id is not None:
        await session.execute(select(SpaceRow.id).where(SpaceRow.id == home_id).with_for_update())
    row = await session.scalar(select(AgentInstanceRow).where(AgentInstanceRow.id == instance_id).with_for_update().execution_options(populate_existing=True))
    if row is not None and row.home_id != home_id:
        # Bound to its Home between the two reads: only a creation does that, and it is not changed here.
        raise AgentConflict("The synth changed; try again")
    return row


async def require_room(agents, session, user_id, *, named=True):
    """Refuse when this person owns as many synths as one person may; the caller holds their key.

    ``named`` speaks of them to somebody else, by name; otherwise it speaks to them.
    """
    per_user = agents_api_config.per_person_synth_limit()
    owned = await owned_count(session, user_id)
    if owned >= per_user:
        raise SynthOwnerLimit(user_id, per_user=per_user, mine=owned, person=await agents.directory.person_name(user_id, session) if named else None)


async def owned_count(session, user_id) -> int:
    """Every synth a person owns that is not deleted, one still being created included."""
    return await session.scalar(select(func.count()).select_from(AgentInstanceRow).where(AgentInstanceRow.owner_id == user_id, AgentInstanceRow.status != "deleted"))


async def owners_above(session, limit: int) -> list[tuple[str, int]]:
    """Each person who owns more synths than ``limit``, counted as ``owned_count`` counts, by id."""
    owned = func.count().label("owned")
    query = select(AgentInstanceRow.owner_id, owned).where(AgentInstanceRow.owner_id.is_not(None), AgentInstanceRow.status != "deleted").group_by(AgentInstanceRow.owner_id).having(owned > limit).order_by(AgentInstanceRow.owner_id)
    return [(user_id, count) for user_id, count in (await session.execute(query)).all()]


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
    """Make a person the owner of a locked synth and of its tasks. The owner holds no sharing row.

    One ``returned`` to its owner had kept its tasks: ``timed_tasks.owner_back`` sees to those of all their synths.
    """
    if owner_id != (row.owner_id or row.previous_owner_id):
        await jobs.leave_owner(session, [row.id])
    row.owner_id = owner_id
    row.previous_owner_id = row.ownerless_since = row.ownerless_reason = None
    row.owner_since, row.owner_set_by, row.owner_set_how, row.owner_seen_at = now, by, how, seen
    row.updated_at = now
    held = await session.get(AgentInstanceGrantRow, (row.id, owner_id), with_for_update=True, populate_existing=True)
    if held is not None:
        await session.delete(held)
    if how != "returned":
        from deerflow.agent_instances import work_news

        await timed_tasks.pass_on(session, row.id, owner_id, now=now)
        await work_news.pass_on(session, row.id, now=now)


async def keep_access(session, row, user_id, *, by, now) -> None:
    """The person who owned a synth stays one it is shared with, and needs no telling."""
    held = await session.get(AgentInstanceGrantRow, (row.id, user_id), with_for_update=True, populate_existing=True)
    if held is None:
        session.add(AgentInstanceGrantRow(instance_id=row.id, user_id=user_id, shared_by=by, shared_at=now, seen_at=now))
    else:
        held.shared_by, held.shared_at, held.seen_at = by, now, now


async def record_change(session, row, *, operation_id, actor_id, action, owner_id, previous_owner_id, operator_host_id=None) -> None:
    """One completed operation for the history; nothing about the synth but its owner changed.

    ``operator_host_id`` names the Docker engine of the VM whose operator made the change.
    """
    if await session.get(AgentLifecycleRow, (row.id, operation_id)) is not None:
        raise AgentConflict("Lifecycle identity belongs to another request")
    request = {"action": action, "owner_id": owner_id, "previous_owner_id": previous_owner_id}
    if operator_host_id is not None:
        request["operator_host_id"] = operator_host_id
    session.add(
        AgentLifecycleRow(
            instance_id=row.id,
            operation_id=operation_id,
            actor_id=actor_id,
            # The history holds no generation that could not advance.
            generation=min(row.generation, 2**31 - 2),
            # Read without its lock, which comes before the synth's.
            home_generation=await session.scalar(select(SpaceRow.generation).where(SpaceRow.id == row.home_id)),
            home_id=row.home_id,
            request=request,
            attachment_ids=[],
            phase="complete",
            prior_status=row.status,
        )
    )


async def recorded_change(session, instance_id, *, operation_id, actor_id, action):
    """The completed change of owner this person already made with this operation id, if any."""
    done = await session.get(AgentLifecycleRow, (instance_id, operation_id))
    return done if done is not None and (done.request.get("action"), done.phase, done.actor_id) == (action, "complete", actor_id) else None


async def hand_over(agents, *, actor, instance_id, operation_id, owner_id):
    """Give a shared synth to another person at once; the giver stays one of its people.

    Returns the synth as the giver now sees it.
    """
    agents.files._operation_id(operation_id)
    await agents._human(actor)

    async def perform():
        async with agents._sf() as session, session.begin():
            await agents._reserve_writer(session)
            await hold_people(session, (actor.subject_id, owner_id))
            row = await lock_synth(session, instance_id)
            done = await recorded_change(session, instance_id, operation_id=operation_id, actor_id=actor.subject_id, action=HAND_OVER) if row is not None else None
            if done is not None:
                # Sent again after it succeeded, when the giver is no longer the owner.
                held = await agent_access.access(session, instance_id, actor.subject_id)
                if held is None:
                    raise AgentDenied("Agent instance is unavailable")
                await agents._human(actor, session=session)
                if done.request["owner_id"] != owner_id:
                    raise AgentConflict("Lifecycle identity belongs to another request")
                return agents._view(row, held)
            if row is not None and row.status == "provisioning":
                raise AgentDenied("Agent instance is unavailable")
            row, _current = await agents.owned(session, actor, instance_id)
            if row.sharing != SHARED:
                raise SynthPrivate()
            await agents.require_settled(session, row)
            if owner_id == row.owner_id:
                raise IsOwner(await agents.directory.person_name(owner_id, session), row.name, owner_id)
            if not await agents.directory.account_on(owner_id, session):
                raise PersonUnavailable(await agents.directory.person_name(owner_id, session), owner_id)
            await require_room(agents, session, owner_id)
            now = datetime.now(UTC)
            await set_owner(session, row, owner_id, how=HAND_OVER, by=actor.subject_id, seen=None, now=now)
            await keep_access(session, row, actor.subject_id, by=actor.subject_id, now=now)
            await record_change(session, row, operation_id=operation_id, actor_id=actor.subject_id, action=HAND_OVER, owner_id=owner_id, previous_owner_id=actor.subject_id)
            await session.flush()
            return agents._view(row, agent_access.SHARED)

    return await await_drained(perform())


async def keep_connection_grants(session, issuer, subject, user_ids) -> None:
    """Record which of their own connections these people had switched on for synths, so that they can come back.

    Each row is locked: whoever takes a person out of a synth at this moment
    either did it before, or finds the copy and removes it too.
    """
    grant = SynthConnectionGrantRow
    rows = select(grant).where(grant.user_id.in_(user_ids)).order_by(grant.agent_instance_id, grant.connection_id).with_for_update().execution_options(populate_existing=True)
    for row in (await session.scalars(rows)).all():
        await session.merge(HeldConnectionGrantRow(issuer=issuer, subject=subject, instance_id=row.agent_instance_id, connection_id=row.connection_id, account_id=row.user_id, granted_at=row.granted_at, choice=row.choice))
    await session.flush()


async def accounts_turned_off(session, user_ids, *, now: datetime, identity: tuple[str, str] | None = None) -> OwnersLost:
    """Every shared synth of these people loses its owner, and the operations they began are given up.

    The connections they switched on for synths are recorded for ``identity`` and taken away.
    Without one the account is being deleted, and ``seat_released`` gives their tasks to nobody.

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
    # Finish under the existing person and synth locks, in the same order as a grant or unshare.
    if identity is not None:
        await keep_connection_grants(session, *identity, ids)
    await session.execute(delete(SynthConnectionGrantRow).where(SynthConnectionGrantRow.user_id.in_(ids)))
    await session.flush()
    if identity is not None:
        await timed_tasks.owner_away(session, [row.id for row in lost], ids, now=now)
    count = select(func.count()).select_from(AgentInstanceRow).where(AgentInstanceRow.previous_owner_id.in_(ids), AgentInstanceRow.ownerless_reason == ACCOUNT_OFF, AgentInstanceRow.status.in_(LIVE))
    return OwnersLost(await session.scalar(count), abandoned)


async def accounts_turned_on(session, user_ids, *, now: datetime, also=()) -> Counter[str]:
    """Give these people back the synths that still have no owner because their account was off; returns how many each.

    ``user_ids`` hold their keys already and are read as on under them. No limit
    applies. ``also`` names synths the caller asks about next: locked with these, by id.
    """
    ids = sorted(set(user_ids))
    if not ids:
        return Counter()
    waiting = and_(
        AgentInstanceRow.owner_id.is_(None),
        AgentInstanceRow.previous_owner_id.in_(ids),
        AgentInstanceRow.ownerless_reason == ACCOUNT_OFF,
        AgentInstanceRow.status.in_(LIVE),
    )
    returned = Counter()
    for row in await _locked(session, or_(waiting, AgentInstanceRow.id.in_(also))):
        if row.owner_id is None and row.previous_owner_id in ids and row.ownerless_reason == ACCOUNT_OFF and row.status in LIVE:
            returned[row.previous_owner_id] += 1
            await set_owner(session, row, row.previous_owner_id, how="returned", by=None, seen=now, now=now)
    await session.flush()
    return returned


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
    await jobs.leave_owner(session, [row.id for row in (*owned, *waiting)])
    for row in sorted(owned + waiting, key=lambda row: row.id):
        await timed_tasks.pass_on(session, row.id, None, now=now)
    await timed_tasks.forget_person(session, user_id)
    return len(owned) + len(waiting)


async def remove_sharing(session, user_id) -> int:
    """Nothing is shared with this person any more."""
    rows = (await session.scalars(select(AgentInstanceGrantRow).where(AgentInstanceGrantRow.user_id == user_id).order_by(AgentInstanceGrantRow.instance_id).with_for_update())).all()
    for row in rows:
        await session.delete(row)
    return len(rows)


async def forget(session, instance_ids, *, person: str | None = None, others=()) -> None:
    """Remove a deleted synth's tasks, memories (also what people had with it), library entries, kept job and personal connection grants, also those waiting for an account.

    A ``person`` who leaves with it names the ``others`` they were the owner of, see ``timed_tasks.forget``.
    """
    await jobs.forget(session, instance_ids)
    await session.execute(delete(SynthConnectionGrantRow).where(SynthConnectionGrantRow.agent_instance_id.in_(instance_ids)))
    await timed_tasks.forget(session, instance_ids, person=person, others=others)
    await session.run_sync(forget_synths, instance_ids)
    for model in (AgentMemoryMarkRow, SynthLibraryEntryRow, HeldConnectionGrantRow):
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
