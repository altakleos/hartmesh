"""Host authority for orphaned identities; physical cleanup stays with Gateway."""

from datetime import UTC, datetime

from sqlalchemy import select

from deerflow.agent_instances import ownership
from deerflow.agent_instances.contract import PRIVATE, AgentConflict, AgentDenied, Refusal
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.memory_clearings import instance_names_so_far
from deerflow.spaces.contract import PrincipalRef
from deerflow.spaces.recovery import SpaceRecovery


async def human(agents, reference, session):
    lookup = agents.directory.human
    borrowed = getattr(lookup, "in_session", None)
    return await borrowed(reference, session) if callable(borrowed) else await lookup(reference)


async def require_orphaned(agents, session, row):
    if row is None:
        raise AgentDenied("Agent instance is unavailable")
    # The host deletes a synth nobody in the company can: one without an owner, or a
    # private one whose owner's account is turned off.
    if row.owner_id is not None and (row.sharing != PRIVATE or not await agents.directory.owner_gone(row, session)):
        raise Refusal(f"{row.id} has an owner who can sign in: its owner deletes it in the product", reason="owner-active")


async def host_delete(agents, instance_id, *, host_id, dry_run):
    """Delete an instance by the host's authority: its Home's id, and every name its memory has had."""
    if not isinstance(host_id, str) or not host_id or len(host_id) > 128 or type(dry_run) is not bool:
        raise ValueError("Host deletion requires a Docker host identity and a boolean dry run")
    for _ in range(3):
        async with agents._sf() as session:
            original = await session.get(AgentInstanceRow, instance_id)
            if original is None:
                raise AgentDenied("Agent instance is unavailable")
            home_id, owner_id = original.home_id, original.owner_id
        if home_id is None:
            async with agents._sf() as session, session.begin():
                await agents._reserve_writer(session)
                row = (await session.scalars(select(AgentInstanceRow).where(AgentInstanceRow.id == instance_id).with_for_update())).one_or_none()
                if row is not None and row.home_id is not None:
                    continue
                await require_orphaned(agents, session, row)
                raise AgentConflict("The agent is not set up; the host removes an unfinished creation after 24 hours")
        # The owner's key comes before the Home's row: turning the owner's account on
        # holds the same key, so it commits wholly before the check below or after the deletion.
        before = None if owner_id is None else (lambda session: ownership.hold_people(session, [owner_id]))
        async with agents.files.registry.host_locked([home_id], _before_lock=before) as (session, homes):
            row = (await session.scalars(select(AgentInstanceRow).where(AgentInstanceRow.id == instance_id).with_for_update().execution_options(populate_existing=True))).one_or_none()
            if row is not None and (row.home_id != home_id or row.owner_id != owner_id):
                continue
            await require_orphaned(agents, session, row)
            if row.status == "provisioning":
                raise AgentConflict("The agent is not set up; the host removes an unfinished creation after 24 hours")
            if row.status == "deleted" or dry_run:
                return home_id, ()
            home = homes.get(home_id)
            if home is None:
                raise AgentConflict("The agent's Home is unavailable")
            await SpaceRecovery._require_fenced(session, home_id)
            if max(row.generation, home.generation) >= 2**31 - 1:
                raise AgentConflict("The generation is exhausted; the agent cannot be deleted")
            actor = PrincipalRef("human", row.owner_id or row.previous_owner_id)
            SpaceRecovery._advance(session, home, actor, "delete", {"retained_backups": False, "retained_binding": True, "by": "host", "cause": "operator-deleted", "operator_host_id": host_id})
            home.status = row.status = "deleted"
            row.generation += 1
            row.updated_at = datetime.now(UTC)
            # Its memory and the record of its library go in the transaction that deletes it.
            names = await instance_names_so_far(session, row.id)
            await ownership.forget(session, [row.id])
            return home_id, names
    raise AgentConflict("The agent's Home changed; retry the deletion")
