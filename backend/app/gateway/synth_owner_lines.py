"""The start-up lines about owners: synths without one, and people over the per-person key.

Nothing is deleted or refused here; the lines tell the provider what the limits
leave as it is. ``ai status`` and ``ai assign-owner`` read the same facts.
"""

import logging

from sqlalchemy import func, select

from deerflow.agent_instances import ownership
from deerflow.persistence.agent_instances.model import AgentInstanceRow

logger = logging.getLogger("app.gateway.storage_spaces")


def over_limit_text(name, owned, per_user):
    """What a person who owns more synths than the per-person key keeps, and cannot do until below it."""
    noun = "synth" if owned == 1 else "synths"
    if per_user == 0:
        return f"{name} owns {owned} {noun}, above HARTMESH_SYNTHS_PER_USER=0; they keep them all and can create none or receive none by hand-over while the key is 0"
    return f"{name} owns {owned} {noun}, above HARTMESH_SYNTHS_PER_USER={per_user}; they keep them all and can create one or receive one by hand-over only once they own fewer than {per_user}"


async def owner_counts(session, per_user):
    """How many synths have no owner, and each person who owns more than ``per_user``, by id."""
    ownerless = await session.scalar(select(func.count()).select_from(AgentInstanceRow).where(AgentInstanceRow.owner_id.is_(None), AgentInstanceRow.status.in_(ownership.LIVE)))
    return ownerless, await ownership.owners_above(session, per_user)


async def log_owner_lines(session_factory, config) -> None:
    """Write the line about synths without an owner while any exists, and one line per person over the key.

    With synths off the rendered per-person key is 0 and nobody can add one, so no
    person is named.
    """
    async with session_factory() as session:
        ownerless, above = await owner_counts(session, config.synths_per_user)
    if ownerless:
        one = ownerless == 1
        logger.warning(
            "agents: %s %s no owner; an administrator assigns %s in the product, or the provider runs ai assign-owner when no administrator can sign in",
            ownerless,
            "synth has" if one else "synths have",
            "its owner" if one else "their owners",
        )
    if config.synths:
        for user_id, owned in above:
            logger.warning("agents: %s", over_limit_text(f"account {user_id}", owned, config.synths_per_user))
