"""Interrupted file changes of a synth, for the people who can read the places they touch.

One pending change refuses every run of the synth. A person who may read every
place a change names accepts the files as they are, and the owner may do so for
any change, without being shown a conversation he is not in or a task that is
not open to him. Anything pending
that is not a file change is the operator's to settle.
"""

from datetime import UTC

from sqlalchemy import select

from deerflow.access import synths as agent_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances.areas import ASSIGNMENT, BEFORE_UPGRADE, LIBRARY, Place, place
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.upgrade_move import is_file_change, unfinished
from deerflow.persistence.agent_instances.model import AgentConversationRow, AgentInstanceRow
from deerflow.persistence.spaces.files import SpaceFileOperationRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.spaces.contract import HostActor, Permission, SpaceConflict
from deerflow.spaces.recovery import SpaceRecovery

OTHER_CONVERSATION, OTHER_TASK = "other-conversation", "other-task"


def named(request, home_id):
    """The paths of the Home a change names, the one it writes first."""
    if request["action"] == "copy" and "destination_path" in request:
        ends = (("destination_path", "destination_id"), ("source_path", "source_id"))
        paths = [request.get(path) for path, space in ends if request.get(space) == home_id]
    elif request["action"] == "rename":
        paths = [request.get("destination"), request.get("path")]
    else:
        paths = [request.get("path"), request.get("source_path")]
    return [path for path in paths if isinstance(path, str)]


async def _readable(authority, session, instance, person, held, path):
    where = place(path)
    if where is None:
        return False
    if where.kind == LIBRARY:
        return True
    if where.kind == ASSIGNMENT:
        return await task_access.may_read(session, where.key, person.subject_id)
    if where.kind == BEFORE_UPGRADE:
        return agent_access.manages(held)
    binding = await session.get(AgentConversationRow, where.key)
    return binding is not None and binding.instance_id == instance.id and await authority._reads(session, where.key, person.subject_id)


async def _view(authority, session, instance, person, held, operation, moving):
    """The change as this person is shown it, or None when it is not theirs to accept.

    ``moving`` is what an unfinished move of the earlier files has recorded. Nothing
    but the move reaches such a Home, so a change pending on it was either left
    before the upgrade or is a step of the move that was never settled. Either names
    what only the owner opens, whatever its path looks like; accepting a step of the
    move changes no file, and the move then goes on from its record.
    """
    if not is_file_change(operation.request):
        return None
    paths = named(operation.request, instance.home_id)
    earlier = moving is not None
    mine = not earlier and bool(paths) and all([await _readable(authority, session, instance, person, held, path) for path in paths])
    if not mine and not agent_access.manages(held):
        return None
    where = Place(BEFORE_UPGRADE, None, "") if earlier else place(paths[0]) if paths else None
    shown = bool(paths) and where is not None and (earlier or await _readable(authority, session, instance, person, held, paths[0]))
    created = operation.created_at if operation.created_at.tzinfo else operation.created_at.replace(tzinfo=UTC)
    return {
        "operation_id": operation.operation_id,
        "generation": operation.generation,
        "action": operation.request["action"],
        "path": paths[0] if shown else None,
        "place": where.kind if earlier or shown else OTHER_TASK if where is not None and where.kind == ASSIGNMENT else OTHER_CONVERSATION,
        "created_at": created.isoformat(),
    }


async def _synth(authority, session, actor, instance_id):
    """The account lookup borrows ``session``, which must be inside a transaction."""
    await authority.instances._human(actor, session=session)
    row = await session.get(AgentInstanceRow, instance_id)
    held = await agent_access.access(session, instance_id, actor.subject_id)
    if row is None or held is None or row.home_id is None or row.status not in ("active", "suspended"):
        raise AgentDenied("This synth is unavailable")
    return row, held


async def pending(authority, *, actor, instance_id):
    """The pending file changes of a synth that this person may accept."""
    async with authority.instances._sf() as session, session.begin():
        row, _held = await _synth(authority, session, actor, instance_id)
    moving = await unfinished(authority.instances.files, row.home_id)
    async with authority.instances._sf() as session, session.begin():
        row, held = await _synth(authority, session, actor, instance_id)
        home = await session.get(SpaceRow, row.home_id)
        rows = await session.scalars(
            select(SpaceFileOperationRow)
            .where(SpaceFileOperationRow.space_id == row.home_id, SpaceFileOperationRow.phase == "pending", SpaceFileOperationRow.generation == home.generation)
            .order_by(SpaceFileOperationRow.created_at, SpaceFileOperationRow.operation_id)
        )
        views = [await _view(authority, session, row, actor, held, operation, moving) for operation in rows]
    return [view for view in views if view is not None]


async def accept(authority, *, actor, instance_id, operation_id, generation) -> bool:
    """Keep the files as a pending change left them. False when this person has no such change to accept."""
    agents = authority.instances
    agents.files._operation_id(operation_id)
    async with agents._sf() as session, session.begin():
        row, _held = await _synth(authority, session, actor, instance_id)
    moving = await unfinished(agents.files, row.home_id)

    async def mine(session):
        current, held = await _synth(authority, session, actor, instance_id)
        operation = await session.get(SpaceFileOperationRow, (row.home_id, operation_id))
        if current.home_id != row.home_id or operation is None or operation.phase != "pending" or operation.generation != generation:
            return None
        return await _view(authority, session, current, actor, held, operation, moving)

    async with agents._sf() as session, session.begin():
        if await mine(session) is None:
            return False

    async def rights(session):
        try:
            return Permission.READ | Permission.ADMIN if await mine(session) is not None else Permission(0)
        except AgentDenied:
            return Permission(0)

    host = HostActor(actor.kind, actor.subject_id, row.home_id, rights)
    try:
        await SpaceRecovery(agents.files).accept_current_state(actor=host, space_id=row.home_id, expected_generation=generation, operation_id=operation_id, acknowledge_uncertain_outcome=True, file_change_only=True)
    except SpaceConflict as exc:
        if str(exc) == "No matching pending operation exists":
            return False
        raise
    return True
