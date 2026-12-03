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
    """Order the user's row and person lock as seat release does. SQLite already holds its writer."""
    if actor == AUTH_DISABLED_USER_ID and is_auth_disabled():
        hold_person(db, actor)
        return True
    # A role change locks the user row. Disabling an identity or releasing a
    # seat also takes its person lock before committing. Read both facts last.
    row = db.get(UserRow, actor, with_for_update=True)
    hold_person(db, actor)
    return bool(row and not row.needs_setup and account_active(db, actor) and not account_refusal(row) and holds_admin_role(db, row))
