"""Keep what a person's new chat rows did, and whether a sign-in was begun to switch a service on.

The upgrade that makes ``first_page_rows`` notes, in the key ``before``, each
account that had an answer until then: they are not shown a first day's rows
years in. Accounts made afterwards get no note. A sign-in that is waiting switches
nothing on. Downgrade refuses once the table holds more than those notes.
"""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0089_first_page"
down_revision = "0088_stored_nul"
branch_labels = None
depends_on = None

_ADDED = ("switches_on", "switch_seen_at")

_users = sa.table("users", sa.column("id"), sa.column("released_at"))
_preferences = sa.table("user_preferences", sa.column("user_id"), sa.column("key"), sa.column("value", sa.JSON()))
_runs = sa.table("runs", *(sa.column(name) for name in ("user_id", "operation_kind", "status", "stop_reason", "first_human_message", "last_ai_message")))


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def _had_an_answer(connection) -> list[str]:
    """Who the Gateway before this one no longer took for new: by their preference or by a finished run."""
    chose = {user_id for user_id, value in connection.execute(sa.select(_preferences.c.user_id, _preferences.c.value).where(_preferences.c.key == "first_reply_completed")) if value is True}
    answered = set(
        connection.scalars(
            sa.select(_runs.c.user_id)
            .where(
                _runs.c.operation_kind == "run",
                _runs.c.status == "success",
                _runs.c.stop_reason.is_(None),
                sa.func.length(sa.func.trim(_runs.c.first_human_message)) > 0,
                sa.func.length(sa.func.trim(_runs.c.last_ai_message)) > 0,
            )
            .distinct()
        )
    )
    accounts = connection.scalars(sa.select(_users.c.id).where(_users.c.released_at.is_(None)))
    return [user_id for user_id in accounts if user_id in chose or user_id in answered]


def upgrade() -> None:
    connection = _writer()
    safe_add_column("service_sign_ins", sa.Column("switches_on", sa.Boolean(), nullable=False, server_default=sa.false()))
    safe_add_column("service_sign_ins", sa.Column("switch_seen_at", sa.DateTime(timezone=True), nullable=True))
    if sa.inspect(connection).has_table("first_page_rows"):
        return
    table = op.create_table(
        "first_page_rows",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("key", sa.String(80), primary_key=True),
        sa.Column("days", sa.JSON(), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
    )
    now = datetime.now(UTC)
    marks = [{"user_id": user_id, "key": "before", "days": [], "used_at": now} for user_id in _had_an_answer(connection)]
    if marks:
        op.bulk_insert(table, marks)


def downgrade() -> None:
    connection = _writer()
    inspector = sa.inspect(connection)
    if inspector.has_table("first_page_rows"):
        if connection.dialect.name == "postgresql":
            connection.exec_driver_sql("LOCK TABLE first_page_rows IN ACCESS EXCLUSIVE MODE")
        if connection.scalar(sa.text("SELECT 1 FROM first_page_rows WHERE key <> 'before' LIMIT 1")):
            raise RuntimeError("Cannot downgrade: people have used or been shown rows on a new chat. To go back, restore the copy made before the upgrade.")
        op.drop_table("first_page_rows")
    if inspector.has_table("service_sign_ins"):
        present = {column["name"] for column in inspector.get_columns("service_sign_ins")}
        for name in _ADDED:
            if name in present:
                op.drop_column("service_sign_ins", name)
