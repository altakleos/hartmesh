"""Sharing a synth with people, and removing them.

A change is plain rows in one transaction under the synth's row lock. It moves no
generation and touches no file and no workspace, so nobody else's work notices it.
Only a shared synth has rows: whether it is one is read under that lock, after the
owner check, so that only the owner learns a synth is private.
"""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete

from deerflow.access import synths as agent_access
from deerflow.agent_instances.contract import SHARED, AgentDenied, IsOwner, NotOwner, Ownerless, PersonUnavailable, SynthPrivate
from deerflow.agent_instances.ownership import hold_people
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow
from deerflow.persistence.service_connections.model import SynthConnectionGrantRow
from deerflow.persistence.user.access import HeldConnectionGrantRow
from deerflow.utils.file_io import await_drained

DONE, UNCHANGED, REFUSED = "done", "unchanged", "refused"


@dataclass(frozen=True)
class PersonChange:
    """What became of one person in one change of one synth's people."""

    user_id: str
    change: str
    outcome: str
    reason: str | None = None

    def document(self):
        return {"user_id": self.user_id, "change": self.change, "outcome": self.outcome, **({"reason": self.reason} if self.reason is not None else {})}


async def change_people(agents, *, actor, instance_id, add=(), remove=()):
    """Add people to a shared synth's list and remove others, each on its own.

    A person who cannot be added or removed is ``refused``, and the others are still
    changed. The synth as a whole refuses with its exception, and nothing changes.
    """
    await agents._human(actor)

    async def perform():
        async with agents._sf() as session, session.begin():
            await agents._reserve_writer(session)
            # A person being added whose seat is being released at this moment is
            # either gone before this reads them, or loses the row it wrote.
            await hold_people(session, add)
            row, current = await agents.owned(session, actor, instance_id)
            if row.status == "provisioning":
                raise AgentDenied("Agent instance is unavailable")
            if row.sharing != SHARED:
                raise SynthPrivate()
            changes, now = [], datetime.now(UTC)
            for change, user_id in [("add", person) for person in add] + [("remove", person) for person in remove]:
                held = await session.get(AgentInstanceGrantRow, (instance_id, user_id)) if agents.directory.is_person_id(user_id) else None
                if user_id == row.owner_id:
                    changes.append(PersonChange(user_id, change, REFUSED, IsOwner.reason))
                elif change == "remove":
                    if held is not None:
                        await session.delete(held)
                        await session.execute(delete(SynthConnectionGrantRow).where(SynthConnectionGrantRow.user_id == user_id, SynthConnectionGrantRow.agent_instance_id == instance_id))
                        # Then what waits for an account that is off, in this order: turning it off copies the first into the second.
                        await session.execute(delete(HeldConnectionGrantRow).where(HeldConnectionGrantRow.account_id == user_id, HeldConnectionGrantRow.instance_id == instance_id))
                    changes.append(PersonChange(user_id, change, UNCHANGED if held is None else DONE))
                elif held is not None:
                    changes.append(PersonChange(user_id, change, UNCHANGED))
                elif not await agents.directory.account_on(user_id, session):
                    changes.append(PersonChange(user_id, change, REFUSED, PersonUnavailable.reason))
                else:
                    session.add(AgentInstanceGrantRow(instance_id=instance_id, user_id=user_id, shared_by=actor.subject_id, shared_at=now))
                    changes.append(PersonChange(user_id, change, DONE))
            await session.flush()
            return current, changes

    return await await_drained(perform())


async def change_person(agents, *, actor, instance_id, user_id, share):
    """Share with one person, or remove them: ``done``, ``unchanged`` or their refusal."""
    current, [changed] = await change_people(agents, actor=actor, instance_id=instance_id, **{"add" if share else "remove": (user_id,)})
    if changed.outcome == REFUSED:
        person = await agents.directory.person_name(user_id)
        raise IsOwner(person, current.name, user_id) if changed.reason == IsOwner.reason else PersonUnavailable(person, user_id)
    return changed.outcome


async def change_many(agents, *, actor, instance_ids, add=(), remove=(), removed=None):
    """The same change of people on several synths, each in its own transaction, in request order.

    A synth that refuses undoes nothing elsewhere. One the caller does not own answers
    as an unknown one does, whether or not it is shared with them. ``removed`` is told
    of each synth's removed people once that synth's change is committed.
    """
    results = []
    for instance_id in instance_ids:
        try:
            _current, changes = await change_people(agents, actor=actor, instance_id=instance_id, add=add, remove=remove)
        except SynthPrivate as exc:
            results.append({"instance_id": instance_id, "outcome": REFUSED, "reason": exc.reason})
            continue
        except (AgentDenied, NotOwner, Ownerless):
            results.append({"instance_id": instance_id, "outcome": REFUSED, "reason": "unavailable"})
            continue
        # Also when the row was gone already: an unshare sent again stops what an earlier one failed to stop.
        gone = [item.user_id for item in changes if item.change == "remove" and item.outcome in (DONE, UNCHANGED)]
        if removed is not None and gone:
            await removed(instance_id, gone)
        outcome = DONE if any(item.outcome == DONE for item in changes) else UNCHANGED
        results.append({"instance_id": instance_id, "outcome": outcome, "people": [item.document() for item in changes]})
    return results


async def people_of(agents, *, actor, instance_id):
    """Who owns the synth and whom it is shared with, for everyone with access."""
    view = await agents.get(actor=actor, instance_id=instance_id)
    async with agents._sf() as session:
        everyone = await agent_access.everyone(session, instance_id)
    return {"owner_id": view.owner_id, "people": [{"user_id": user_id} for user_id, held in everyone if held == agent_access.SHARED]}
