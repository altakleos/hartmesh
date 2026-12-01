"""Who gets which answer on a route that only a synth's owner may use.

A person without access is told the synth does not exist, before anything else.
A person with access learns who may act: nobody while the synth has no owner,
otherwise the owner. The check runs under the synth's row lock, so an answer
cannot be given and then outlived by a change of owner.
"""

from sqlalchemy import select

from deerflow.agent_instances import agent_access
from deerflow.agent_instances.contract import AgentDenied, Refusal
from deerflow.persistence.agent_instances.model import AgentInstanceRow


class NotOwner(Refusal):
    """Someone with access to the synth, who is not its owner."""

    status = 403
    reason = "not-owner"
    sentence = "Only {owner}, who owns {name}, can do this."

    def __init__(self, name: str, owner_id: str, owner: str = "the owner"):
        super().__init__(self.sentence.format(owner=owner, name=name), owner_id=owner_id)
        self.name = name

    def named(self, owner: str) -> str:
        """The fallback sentence naming the owner the way the people directory does."""
        return self.sentence.format(owner=owner, name=self.name)


class Ownerless(Refusal):
    """A synth that has no owner right now: nothing owner-only can change until it has one."""

    status = 409
    reason = "ownerless"

    def __init__(self, name: str):
        super().__init__(f"{name} has no owner right now, so this cannot be changed. An administrator can assign an owner.")


async def require_owner(session, instance_id: str, user_id: str, *, lock: bool = True) -> AgentInstanceRow:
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
        raise NotOwner(row.name, row.owner_id)
    return row
