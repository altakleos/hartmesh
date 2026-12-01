"""Who owns a synth, and the owner's hand-over of a shared one.

The owner is one column of the synth's row and everything the owner may do follows
from it, so a change of owner moves no generation, touches no file and stops no
reply: one transaction under the synth's row lock.
"""

from datetime import UTC, datetime

from sqlalchemy import func, select, text

from deerflow.agent_instances import agent_access
from deerflow.agent_instances.contract import SHARED, AgentConflict, AgentDenied, IsOwner, PersonUnavailable, SynthOwnerLimit, SynthPrivate
from deerflow.agent_instances.directory import InstanceDirectory
from deerflow.config import agents_api_config
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.utils.file_io import await_drained

HAND_OVER = "hand-over"
# Recorded beside the lifecycle's operations, which stop the synth's work; these do not.
OWNER_CHANGES = frozenset({HAND_OVER, "assign-owner"})


async def hold_people(session, user_ids):
    """Serialize on these people with their creations and with their accounts' changes.

    Taken before any row: their keys in the order of their ids, then Space, thread and
    synth rows. SQLite has one writer, which stands in for them.
    """
    if session.get_bind().dialect.name == "postgresql":
        for user_id in sorted(user_id for user_id in set(user_ids) if InstanceDirectory.is_person_id(user_id)):
            await session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": "agent-personal:" + user_id})


async def require_room(agents, session, user_id):
    """Refuse when this person already owns as many synths as one person may."""
    per_user = agents_api_config.per_person_synth_limit()
    owned = await session.scalar(select(func.count()).select_from(AgentInstanceRow).where(AgentInstanceRow.owner_id == user_id, AgentInstanceRow.status != "deleted"))
    if owned >= per_user:
        raise SynthOwnerLimit(user_id, per_user=per_user, mine=owned, person=await agents.directory.person_name(user_id, session))


async def set_owner(session, row, owner_id, *, how, set_by, seen_at, now):
    """Record a new owner, who holds no sharing row; the caller holds the synth's row."""
    row.owner_id, row.previous_owner_id, row.ownerless_since, row.ownerless_reason = owner_id, None, None, None
    row.owner_since, row.owner_set_by, row.owner_set_how, row.owner_seen_at = now, set_by, how, seen_at
    row.updated_at = now
    held = await session.get(AgentInstanceGrantRow, (row.id, owner_id))
    if held is not None:
        await session.delete(held)


async def keep_access(session, row, user_id, *, shared_by, now):
    """Leave the owner before a person the synth is shared with, who needs no telling."""
    held = await session.get(AgentInstanceGrantRow, (row.id, user_id))
    if held is None:
        held = AgentInstanceGrantRow(instance_id=row.id, user_id=user_id)
        session.add(held)
    held.shared_by, held.shared_at, held.seen_at = shared_by, now, now


async def record_change(session, row, *, operation_id, actor_id, action, owner_id, previous_owner_id):
    """One completed operation for the history; nothing about the synth but its owner changed."""
    if await session.get(AgentLifecycleRow, (row.id, operation_id)) is not None:
        raise AgentConflict("Lifecycle identity belongs to another request")
    session.add(
        AgentLifecycleRow(
            instance_id=row.id,
            operation_id=operation_id,
            actor_id=actor_id,
            generation=row.generation,
            # Read without its lock, which comes before the synth's.
            home_generation=await session.scalar(select(SpaceRow.generation).where(SpaceRow.id == row.home_id)),
            home_id=row.home_id,
            request={"action": action, "owner_id": owner_id, "previous_owner_id": previous_owner_id},
            attachment_ids=[],
            phase="complete",
            prior_status=row.status,
        )
    )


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
            row = (await session.execute(select(AgentInstanceRow).where(AgentInstanceRow.id == instance_id).with_for_update())).scalar_one_or_none()
            done = await session.get(AgentLifecycleRow, (instance_id, operation_id)) if row is not None else None
            if done is not None and (done.request.get("action"), done.phase, done.actor_id) == (HAND_OVER, "complete", actor.subject_id):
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
            await set_owner(session, row, owner_id, how=HAND_OVER, set_by=actor.subject_id, seen_at=None, now=now)
            await keep_access(session, row, actor.subject_id, shared_by=actor.subject_id, now=now)
            await record_change(session, row, operation_id=operation_id, actor_id=actor.subject_id, action=HAND_OVER, owner_id=owner_id, previous_owner_id=actor.subject_id)
            await session.flush()
            return agents._view(row, agent_access.SHARED)

    return await await_drained(perform())
