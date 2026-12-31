"""What an administrator sees of the company's synths, and the owner he gives one.

He sees the synths that have no owner, and the name and owner of every other shared
synth. Of a private synth he sees only that its owner owns one more; every answer
treats it as a synth that does not exist.
"""

from collections import Counter
from datetime import UTC, datetime

from sqlalchemy import func, select

from deerflow.access import synths as agent_access
from deerflow.agent_instances import ownership
from deerflow.agent_instances.contract import SHARED, AgentConflict, AgentDenied, LifecyclePending, PersonUnavailable, Refusal
from deerflow.config.agents_api_config import company_synth_limit, per_person_synth_limit
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow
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
    row = AgentInstanceRow
    people = select(func.count()).select_from(AgentInstanceGrantRow).where(AgentInstanceGrantRow.instance_id == row.id).correlate(row).scalar_subquery()
    # One statement reads every synth that is not deleted, so the lists and the counts
    # are of one moment: a synth that loses its owner meanwhile is on one list or the other.
    async with agents._sf() as session:
        found = (await session.execute(select(row.id, row.name, row.status, row.sharing, row.owner_id, people.label("shared_count"), row.previous_owner_id, row.ownerless_since, row.ownerless_reason).where(row.status != "deleted"))).all()
    live = [synth for synth in found if synth.status in ownership.LIVE]
    waiting = sorted((synth for synth in live if synth.owner_id is None), key=lambda synth: (_moment(synth.ownerless_since), synth.id))
    ownerless = [
        {
            "id": synth.id,
            "name": synth.name,
            "status": synth.status,
            "shared_count": synth.shared_count,
            "previous_owner_id": synth.previous_owner_id,
            "ownerless_since": _moment(synth.ownerless_since),
            "ownerless_reason": synth.ownerless_reason,
        }
        for synth in waiting[offset : offset + limit]
    ]
    shared = [{"id": synth.id, "name": synth.name, "owner_id": synth.owner_id} for synth in sorted((synth for synth in live if synth.owner_id is not None and synth.sharing == SHARED), key=lambda synth: (synth.name, synth.id))]
    owned = Counter(synth.owner_id for synth in found if synth.owner_id is not None)
    owners = [{"user_id": user_id, "owned": owned[user_id], "account_off": await agents.directory.departed(PrincipalRef("human", user_id))} for user_id in sorted(owned)]
    counts = {"allowed": company_synth_limit(), "in_use": len(found), "ownerless": len(waiting), "per_user": per_person_synth_limit(), "people": owners}
    return {"ownerless": ownerless, "shared": shared, "counts": counts}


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
            row = await ownership.lock_synth(session, instance_id)
            if row is None or row.sharing != SHARED or row.status not in ownership.LIVE:
                return "unavailable"
            done = await ownership.recorded_change(session, instance_id, operation_id=operation_id, actor_id=actor.subject_id, action=ownership.ASSIGN_OWNER)
            if done is not None:
                # Sent again after it succeeded; the same id naming somebody else is another request.
                if done.request["owner_id"] != owner_id:
                    raise AgentConflict("Operation identity belongs to another request")
                return None
            if row.owner_id == owner_id:
                return "same-owner"
            if not await agents.directory.account_on(owner_id, session):
                return PersonUnavailable.reason
            try:
                await agents.require_settled(session, row)
            except LifecyclePending as exc:
                return exc.reason
            now = datetime.now(UTC)
            how, before = ("assigned", row.previous_owner_id) if row.owner_id is None else ("changed", row.owner_id)
            await ownership.record_change(session, row, operation_id=operation_id, actor_id=actor.subject_id, action=ownership.ASSIGN_OWNER, owner_id=owner_id, previous_owner_id=row.owner_id)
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
    unseen = select(grant.instance_id).where(grant.instance_id == row.id, agent_access.granted_to(grant, actor.subject_id), grant.seen_at.is_(None)).correlate(row).exists()
    mine = (agent_access.owned_by(row, actor.subject_id)) & row.owner_seen_at.is_(None)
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
            for owned in await session.scalars(select(row).where(agent_access.owned_by(row, actor.subject_id), row.owner_seen_at.is_(None), row.owner_since <= until).order_by(row.id).with_for_update()):
                owned.owner_seen_at = now
            for shared in await session.scalars(select(grant).where(agent_access.granted_to(grant, actor.subject_id), grant.seen_at.is_(None), grant.shared_at <= until).order_by(grant.instance_id).with_for_update()):
                shared.seen_at = now

    await await_drained(perform())
