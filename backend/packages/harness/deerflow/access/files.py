"""File access depends on how the file was reached."""

from deerflow.spaces.contract import HostActor, Permission


def in_audience(permissions):
    return bool(permissions & (Permission.READ | Permission.EXPORT))


def can_mutate(permissions):
    return bool(permissions & (Permission.WRITE | Permission.OPERATE))


def resident_ready(permissions):
    required = Permission.READ | Permission.WRITE
    return permissions & required == required


def human_grant(row, user_id):
    return row.principal_kind == "human", row.subject_id == user_id


def conversation_writer(row, principal):
    required = int(Permission.READ | Permission.WRITE)
    return *grant_for(row, principal), row.permissions.op("&")(required) == required


def receipt_for(row, principal, generation, requester):
    return row is not None and (row.actor_kind, row.actor_id, row.generation) == (principal.kind, principal.subject_id, generation) and isinstance(row.request, dict) and row.request.get("on_behalf_of") == requester.subject_id


def bound_owner(user_id, owner):
    """A prepared path may only serve the person it was prepared for."""
    return user_id == owner


def withdrawal_available(space):
    return space.status == "active" and bool(space.permissions & Permission.EXPORT)


def readable(view):
    return bool(view.permissions & Permission.READ)


def may_mount_with(resource, rows, destinations):
    return not any(key != resource.space_id for key in destinations) or bool(rows[resource.space_id][1].permissions & Permission.EXPORT)


def may_disclose(grant, new_readers, acknowledgement):
    return not new_readers or (bool(grant.permissions & Permission.ADMIN) and acknowledgement is True)


async def closed_homes(session, space_ids, actor, lookup):
    """A stored human grant cannot open a synth Home. The host uses the area rule."""
    if lookup is None or actor.kind != "human" or isinstance(actor, HostActor):
        return set()
    return await lookup(session, list(space_ids))


async def host_permissions(session, space_id, actor):
    """Evaluate the host's rule only on the Space the host bound to it."""
    return await actor.rights(session) if actor.space_id == space_id else Permission(0)


def effective_permissions(permissions, status):
    if status == "archived":
        return permissions & ~(Permission.WRITE | Permission.OPERATE)
    return permissions


def readable_grant(grant, actor):
    return (*grant_for(grant, actor), grant.permissions.op("&")(int(Permission.READ)) != 0)


def may_extend(previous, permissions, acknowledged):
    """Adding read or export rights exposes existing content."""
    return not (permissions & (Permission.READ | Permission.EXPORT) & ~previous) or acknowledged is True


def may_copy(source, destination, permissions, request):
    """Copying to new readers is a one-time disclosure by a source administrator."""
    return not (destination - source) or (bool(permissions & Permission.ADMIN) and request["acknowledge_disclosure"] is True)


def mounted_for(prepared, user_id):
    return prepared.mounts.user_id == user_id


def chat_target(owner, access, user_id):
    """An ordinary upload must match both the chat and any prepared mount."""
    return owner == user_id and (not access or mounted_for(access.prepared, user_id))


def home_target(execution, expected, user_id):
    """Recheck the requester and the captured chat, synth and Home before queuing a file."""
    return execution.requester.subject_id == user_id and (execution.thread_incarnation, execution.instance.home_id, execution.instance.generation, execution.home_generation) == expected


def matches_source(row, grant, space_id, generation, actor):
    """A locked transfer must still use the captured Space and principal."""
    return (row.id, row.generation, grant.principal_kind, grant.subject_id) == (space_id, generation, actor.kind, actor.subject_id)


def staged_for(manifest, thread_id, user_id):
    return (manifest["thread_id"], manifest["user_id"]) == (thread_id, user_id)


def role_allows(view, required):
    """Role bindings already project effective permissions, including archived restrictions."""
    return view is not None and view.permissions & required == required


def saved_by(record, user_id):
    """A member taking back a library file must have saved it themselves."""
    return record is not None and record.saved_by == user_id


def published_by(publication, user_id):
    """Filter publication rows or check a locked record for a publisher."""
    return publication.published_by == user_id


def same_publisher(member, manifest):
    """A replacement from another publisher survives withdrawal of the snapshot."""
    return member["published_by"] == manifest["published_by"]


def granted(permissions, required, status) -> bool:
    """After checking the Space and its grant, archived Spaces never allow changes."""
    return permissions & required == required and not (status == "archived" and required & (Permission.WRITE | Permission.OPERATE))


def grant_for(grant, actor):
    """Predicates for an ordinary principal's Space grant. Host grants are resolved separately."""
    return grant.principal_kind == actor.kind, grant.subject_id == actor.subject_id


def may_remove(record: dict | None, *, user_id: str, admin: bool) -> bool:
    """A publisher or administrator can withdraw a company file. Only administrators can withdraw an unrecorded file."""
    return admin or (record is not None and record.get("published_by") == user_id)
