"""Who may use an agent, who may manage it, and how a person reaches its Home.

Every read of a person's row in ``agent_instance_grants``, and every test of the
level it holds, goes through this module. Reading one conversation is decided by
``AgentConversations`` (``clause``, ``allowed`` and ``locked_permission``), which
builds on it. Callers keep their own refusals, locks and transactions: these
functions only answer, in the caller's session.
"""

from sqlalchemy import and_, select
from sqlalchemy.orm import aliased

from deerflow.agent_instances.contract import AgentPermission
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentLifecycleRow
from deerflow.persistence.spaces.model import SpaceEventRow
from deerflow.spaces.contract import HostActor, Permission

USE, INSPECT, MANAGE = AgentPermission.USE, AgentPermission.INSPECT, AgentPermission.MANAGE
TAKE_PART = USE | INSPECT
MANAGE_WORK = INSPECT | MANAGE


def meets(held, level) -> bool:
    """Whether a level read by these functions includes the one asked for."""
    return isinstance(held, int) and not isinstance(held, bool) and 1 <= held <= 7 and held & int(level) == int(level)


def manages(held, level=AgentPermission.MANAGE) -> bool:
    """Whether a level read by these functions is that of a person who may change the agent."""
    return meets(held, level)


def permits(held, level) -> bool:
    """``manages`` for a level that includes managing, ``meets`` for any other."""
    return (manages if int(level) & int(AgentPermission.MANAGE) else meets)(held, level)


def people():
    """The people who have access, as a relation to join: ``instance_id``, ``user_id`` and the level in ``permissions``."""
    return aliased(AgentInstanceGrantRow)


def at_level(row, level):
    """``meets`` in SQL, for a row of ``people()``."""
    return and_(row.permissions.between(1, 7), row.permissions.op("&")(int(level)) == int(level))


async def access(session, instance_id, user_id, level=None, *, fresh=False, lock=False):
    """The level this person holds on this agent now, or None without access or below ``level``.

    ``fresh`` rereads a row the session already holds, and ``lock`` keeps it
    until the caller's transaction ends.
    """
    if lock:
        row = people()
        held = await session.scalar(select(row).where(row.instance_id == instance_id, row.user_id == user_id).with_for_update())
    else:
        held = await session.get(AgentInstanceGrantRow, (instance_id, user_id), populate_existing=fresh)
    if held is None or (level is not None and not permits(held.permissions, level)):
        return None
    return held.permissions


async def owner(session, instance_id, user_id, level=AgentPermission.MANAGE, *, fresh=False, lock=False):
    """The level of a person who may change this agent, or None."""
    held = await access(session, instance_id, user_id, fresh=fresh, lock=lock)
    return held if manages(held, level) else None


async def everyone(session, instance_id, level=None):
    """Each person with access to this agent and the level they hold, in user order."""
    row = people()
    query = select(row.user_id, row.permissions).where(row.instance_id == instance_id).order_by(row.user_id)
    if level is not None:
        query = query.where(at_level(row, level))
    return [(user_id, permissions) for user_id, permissions in (await session.execute(query)).all()]


def home_rights(held) -> Permission:
    """What a level on the agent lets a person do with the agent's files."""
    if not meets(held, AgentPermission.INSPECT):
        return Permission(0)
    return Permission.READ | Permission.EXPORT | (Permission.WRITE | Permission.ADMIN if manages(held) else Permission(0))


async def _sharing_underway(session, instance_id, user_id):
    """The Home generation at which an unfinished sharing change of this person began, or None."""
    for row in await session.scalars(select(AgentLifecycleRow).where(AgentLifecycleRow.instance_id == instance_id, AgentLifecycleRow.phase == "pending")):
        if row.request.get("action") == "grant" and row.request.get("member_id") == user_id:
            return row.home_generation
    return None


async def _rights_recorded_since(session, home_id, user_id, generation):
    """The rights the Home last recorded for this person after that generation, or None."""
    changes = select(SpaceEventRow).where(SpaceEventRow.space_id == home_id, SpaceEventRow.generation > generation, SpaceEventRow.action.in_(("grant", "revoke"))).order_by(SpaceEventRow.generation.desc())
    for change in await session.scalars(changes):
        if (change.details.get("subject_kind"), change.details.get("subject_id")) == ("human", user_id):
            return Permission(change.details["permissions"])
    return None


def area(instance, actor, *, admitted=None) -> HostActor:
    """The host acting on this agent's Home for one person, whose Space grant is never read.

    Each storage admission asks ``access`` again, in its own transaction, where
    it would otherwise read that grant. A sharing change writes its file half
    first and the level when it completes; in between, the half that is written
    binds the person. ``admitted`` is for the later steps of an action: the
    rights and the Home generation the person was admitted with, which stay
    until the Home records others for them, while the caller checks the level
    itself. What is written keeps the person's name.
    """

    async def rights(session):
        since = admitted[1] if admitted is not None else await _sharing_underway(session, instance.id, actor.subject_id)
        recorded = await _rights_recorded_since(session, instance.home_id, actor.subject_id, since) if since is not None else None
        if recorded is not None:
            return recorded
        return admitted[0] if admitted is not None else home_rights(await access(session, instance.id, actor.subject_id, fresh=True))

    return HostActor(actor.kind, actor.subject_id, instance.home_id, rights)
