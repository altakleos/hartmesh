"""File access depends on how the file was reached."""

from deerflow.spaces.contract import Permission


def granted(permissions, required, status) -> bool:
    """After checking the Space and its grant, archived Spaces never allow changes."""
    return permissions & required == required and not (status == "archived" and required & (Permission.WRITE | Permission.OPERATE))


def grant_for(grant, actor):
    """Predicates for an ordinary principal's Space grant. Host grants are resolved separately."""
    return grant.principal_kind == actor.kind, grant.subject_id == actor.subject_id


def may_remove(record: dict | None, *, user_id: str, admin: bool) -> bool:
    """A publisher or administrator can withdraw a company file. Only administrators can withdraw an unrecorded file."""
    return admin or (record is not None and record.get("published_by") == user_id)
