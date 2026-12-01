"""What an administrator sees of the company's synths, and the owner he gives one.

He sees the synths that have no owner, and the name and owner of every other shared
synth. Of a private synth he sees only that its owner owns one more; every answer
treats it as a synth that does not exist.
"""

from datetime import UTC, datetime

from sqlalchemy import func, select

from deerflow.agent_instances import ownership
from deerflow.agent_instances.contract import SHARED, AgentConflict, AgentDenied, Refusal
from deerflow.config.agents_api_config import get_agents_api_config
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.runtime.user_context import DEFAULT_USER_ID
from deerflow.spaces.contract import PrincipalRef
from deerflow.utils.file_io import await_drained


class NotAdministrator(Refusal):
    status = 403
    reason = "not-administrator"

    def __init__(self):
        super().__init__("Only an administrator can do this.")


async def administers(agents, actor, *, session=None) -> bool:
    """Whether this person is a current administrator."""
    try:
        return (await agents._human(actor, session=session)).can_provision_company is True
    except AgentDenied:
        return False


async def _require_administrator(agents, actor, *, session=None):
    if not await administers(agents, actor, session=session):
        raise NotAdministrator()


def _ownerless():
    return AgentInstanceRow.owner_id.is_(None), AgentInstanceRow.status.in_(ownership.LIVE)


async def ownerless_count(session) -> int:
    return await session.scalar(select(func.count()).select_from(AgentInstanceRow).where(*_ownerless()))


def _moment(value):
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


async def company(agents, actor, *, limit, offset):
    """The two lists and the counts; ``limit`` and ``offset`` page the synths without an owner only."""
    await _require_administrator(agents, actor)
    config, row = get_agents_api_config(), AgentInstanceRow
    people = select(func.count()).select_from(AgentInstanceGrantRow).where(AgentInstanceGrantRow.instance_id == row.id).correlate(row).scalar_subquery()
    async with agents._sf() as session:
        waiting = (
            await session.execute(
                select(row.id, row.name, row.status, people.label("shared_count"), row.previous_owner_id, row.ownerless_since, row.ownerless_reason).where(*_ownerless()).order_by(row.ownerless_since, row.id).limit(limit).offset(offset)
            )
        ).mappings()
        ownerless = [{**found, "ownerless_since": _moment(found["ownerless_since"])} for found in waiting]
        shared = (await session.execute(select(row.id, row.name, row.owner_id).where(row.sharing == SHARED, row.owner_id.is_not(None), row.status.in_(ownership.LIVE)).order_by(row.name, row.id))).mappings().all()
        owned = (await session.execute(select(row.owner_id, func.count()).where(row.status != "deleted", row.owner_id.is_not(None)).group_by(row.owner_id).order_by(row.owner_id))).all()
        in_use = await session.scalar(select(func.count()).select_from(row).where(row.status != "deleted"))
        without = await ownerless_count(session)
    owners = [{"user_id": user_id, "owned": count, "account_off": await agents.directory.departed(PrincipalRef("human", user_id))} for user_id, count in owned]
    counts = {"allowed": getattr(config, "synths", 10), "in_use": in_use, "ownerless": without, "per_user": getattr(config, "synths_per_user", 5), "people": owners}
    return {"ownerless": ownerless, "shared": [dict(found) for found in shared], "counts": counts}


async def _unavailable_person(agents, session, user_id) -> bool:
    """Turned off, released, or nobody. An account that is only inert can be named."""
    try:
        person = PrincipalRef("human", user_id)
        if await agents.directory.departed(person, session):
            return True
        # The identity of an installation without sign-in is a person only there.
        if user_id == DEFAULT_USER_ID:
            await agents._human(person, session=session)
    except (AgentDenied, ValueError):
        return True
    return False


async def give_owner(agents, actor, *, instance_id, owner_id, operation_id):
    """Assign an owner to a synth without one, or change the owner of a shared one, in one transaction.

    Returns why it was refused, or None. Whether the synth is one he may act on is
    decided under its row lock before anything else, so no other answer says that a
    private synth exists. No limit applies, and nothing restarts or stops.
    """
    agents.files._operation_id(operation_id)

    async def perform():
        async with agents._sf() as session, session.begin():
            await agents._reserve_writer(session)
            # Holding the person's key, their account cannot be turned off before the commit.
            await ownership.hold_people(session, [owner_id])
            await _require_administrator(agents, actor, session=session)
            row = await session.get(AgentInstanceRow, instance_id, with_for_update=True, populate_existing=True)
            if row is None or row.sharing != SHARED or row.status not in ownership.LIVE:
                return "unavailable"
            recorded = await session.get(AgentLifecycleRow, (instance_id, operation_id))
            if recorded is not None and recorded.phase == "complete" and recorded.actor_id == actor.subject_id and recorded.request.get("action") == "assign-owner":
                return None
            if row.owner_id == owner_id:
                return "same-owner"
            if await _unavailable_person(agents, session, owner_id):
                return "person-unavailable"
            if await session.scalar(select(AgentLifecycleRow.operation_id).where(AgentLifecycleRow.instance_id == instance_id, AgentLifecycleRow.phase == "pending").limit(1)) is not None:
                return "lifecycle-pending"
            if recorded is not None:
                raise AgentConflict("Operation identity belongs to another request")
            now = datetime.now(UTC)
            how, before = ("assigned", row.previous_owner_id) if row.owner_id is None else ("changed", row.owner_id)
            session.add(
                AgentLifecycleRow(
                    instance_id=instance_id,
                    operation_id=operation_id,
                    actor_id=actor.subject_id,
                    generation=min(row.generation, 2**31 - 2),
                    home_id=row.home_id,
                    home_generation=await session.scalar(select(SpaceRow.generation).where(SpaceRow.id == row.home_id)),
                    request={"action": "assign-owner", "owner_id": owner_id, "previous_owner_id": row.owner_id},
                    attachment_ids=[],
                    phase="complete",
                    prior_status=row.status,
                )
            )
            await ownership.set_owner(session, row, owner_id, how=how, by=actor.subject_id, seen=now if owner_id == actor.subject_id else None, now=now)
            # The conversations of the person before stay theirs, and a reply that is
            # running for them goes on. A released seat never comes back.
            if before != owner_id and not await agents.directory.released(PrincipalRef("human", before), session):
                await ownership.keep_access(session, row, before, by=actor.subject_id, now=now)
            return None

    return await await_drained(perform())


async def give_owners(agents, actor, *, instance_ids, owner_id, operation_id):
    """``give_owner`` for each synth in turn; what one refuses undoes nothing of another."""
    await _require_administrator(agents, actor)
    results = []
    for instance_id in instance_ids:
        reason = await give_owner(agents, actor, instance_id=instance_id, owner_id=owner_id, operation_id=operation_id)
        results.append({"instance_id": instance_id, "outcome": "done"} if reason is None else {"instance_id": instance_id, "outcome": "refused", "reason": reason})
    return results


async def notices(agents, actor):
    """How many of a person's synths they have not seen yet, and for an administrator how many have no owner."""
    await agents._human(actor)
    grant, row = AgentInstanceGrantRow, AgentInstanceRow
    unseen = select(grant.instance_id).where(grant.instance_id == row.id, grant.user_id == actor.subject_id, grant.seen_at.is_(None)).correlate(row).exists()
    mine = (row.owner_id == actor.subject_id) & row.owner_seen_at.is_(None)
    new = select(func.count()).select_from(row).where(row.status != "deleted", mine | (row.owner_id.is_distinct_from(actor.subject_id) & unseen))
    administrator = await administers(agents, actor)
    async with agents._sf() as session:
        return {"new_for_me": await session.scalar(new), "ownerless": await ownerless_count(session) if administrator else None}


async def mark_seen(agents, actor, *, loaded_at):
    """A person has seen every synth of theirs that was recorded by the time their list was read."""
    await agents._human(actor)
    if loaded_at.tzinfo is None:
        raise ValueError("The time a list was read needs its offset")
    until, now = loaded_at.astimezone(UTC), datetime.now(UTC)

    async def perform():
        async with agents._sf() as session, session.begin():
            await agents._reserve_writer(session)
            row, grant = AgentInstanceRow, AgentInstanceGrantRow
            for owned in await session.scalars(select(row).where(row.owner_id == actor.subject_id, row.owner_seen_at.is_(None), row.owner_since <= until).order_by(row.id).with_for_update()):
                owned.owner_seen_at = now
            for shared in await session.scalars(select(grant).where(grant.user_id == actor.subject_id, grant.seen_at.is_(None), grant.shared_at <= until).order_by(grant.instance_id).with_for_update()):
                shared.seen_at = now

    await await_drained(perform())
