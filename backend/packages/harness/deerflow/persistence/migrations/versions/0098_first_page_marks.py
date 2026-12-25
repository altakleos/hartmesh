"""Mark the accounts that were already in use when the first page opens.

Whoever chose or got a finished answer before gets the row ``before``, so the
rows of a first day are not shown to them years later. Accounts created
afterwards get none. Downgrade removes the marks and nothing else.
"""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0098_first_page_marks"
down_revision = "0099_sign_in_synth"
branch_labels = None
depends_on = None

_users = sa.table("users", sa.column("id"), sa.column("released_at"))
_preferences = sa.table("user_preferences", sa.column("user_id"), sa.column("key"), sa.column("value", sa.JSON()))
_runs = sa.table("runs", *(sa.column(name) for name in ("user_id", "operation_kind", "status", "stop_reason", "first_human_message", "last_ai_message")))
_rows = sa.table("first_page_rows", sa.column("user_id"), sa.column("key"), sa.column("days", sa.JSON()), sa.column("used_at", sa.DateTime(timezone=True)))


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the writes in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def _had_an_answer(connection) -> list[str]:
    """Accounts the closed release no longer treats as new: by their preference or by a finished run."""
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
    if connection.scalar(sa.select(_rows.c.user_id).where(_rows.c.key == "before").limit(1)):
        # Repeated: people who came since are not old accounts.
        return
    now = datetime.now(UTC)
    if marks := [{"user_id": user_id, "key": "before", "days": [], "used_at": now} for user_id in _had_an_answer(connection)]:
        connection.execute(sa.insert(_rows), marks)


def downgrade() -> None:
    _writer().execute(sa.delete(_rows).where(_rows.c.key == "before"))
