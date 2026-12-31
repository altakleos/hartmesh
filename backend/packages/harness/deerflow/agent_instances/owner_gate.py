"""Who gets which answer on a route that only a synth's owner may use.

A person without access is told the synth does not exist, before anything else.
A person with access learns who may act: nobody while the synth has no owner,
otherwise the owner. The check runs under the synth's row lock, so an answer
cannot be given and then outlived by a change of owner.
"""

from sqlalchemy import select

from deerflow.access import synths as agent_access
from deerflow.agent_instances.contract import AgentDenied, NotOwner, Ownerless
from deerflow.persistence.agent_instances.model import AgentInstanceRow

__all__ = ["NotOwner", "Ownerless", "require_owner"]


async def require_owner(session, instance_id: str, user_id: str, *, lock: bool = True, directory=None) -> AgentInstanceRow:
    """The synth's row, locked unless ``lock`` is false, for its current owner.

    Raises ``AgentDenied`` for a synth the person has no access to (the caller
    answers it as an unknown one), ``Ownerless`` while it has no owner and
    ``NotOwner`` for anyone else with access. A caller that only reads passes
    ``lock=False``; one that writes keeps the lock until its transaction ends.
    """
    query = select(AgentInstanceRow).where(AgentInstanceRow.id == instance_id)
    row = (await session.execute(query.with_for_update() if lock else query)).scalar_one_or_none()
    held = await agent_access.access(session, instance_id, user_id)
    if row is None or held is None:
        raise AgentDenied("Agent instance is unavailable")
    if row.owner_id is None:
        raise Ownerless(row.name)
    if not agent_access.manages(held):
        raise NotOwner(row.name, row.owner_id, owner=await directory.person_name(row.owner_id, session) if directory is not None else None)
    return row
