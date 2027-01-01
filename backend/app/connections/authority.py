"""Transaction-time account authority for credentials that a service has just checked."""

from sqlalchemy import text

from app.gateway.auth.mode import account_refusal
from app.gateway.auth_disabled import AUTH_DISABLED_USER_ID, is_auth_disabled
from deerflow.mcp.service_connections import account_active
from deerflow.persistence.user.access import holds_admin_role
from deerflow.persistence.user.model import UserRow


def hold_person(db, actor):
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": "agent-personal:" + actor})


def lock_company_administrator(db, actor):
    """The person's key, then their row, as everybody takes the two. SQLite already holds its writer."""
    hold_person(db, actor)
    if actor == AUTH_DISABLED_USER_ID and is_auth_disabled():
        return True
    # A role change locks the row; turning off and releasing take the key too.
    # The facts are read after both.
    row = db.get(UserRow, actor, with_for_update=True)
    return current_administrator(db, actor, row)


def current_administrator(db, actor, row):
    """Account checks shared by the locked writer and the read-only preview."""
    return bool(row and not row.needs_setup and account_active(db, actor) and not account_refusal(row) and holds_admin_role(db, row))
