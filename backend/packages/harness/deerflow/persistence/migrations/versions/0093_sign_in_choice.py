"""Keep what an administrator chose for the company's account until the sign-in is over.

`0093_sign_in_choice` adds `choice` to `service_sign_ins`, empty for every
sign-in under way, and `held_by` to `service_questions`: whose choice ended a
question about the company's account. Nothing else changes and no table is
rebuilt. Downgrade refuses while a sign-in that named less than everything can still come back:
the release before would connect the account with everything. That is over
within a quarter of an hour.
"""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0093_sign_in_choice"
down_revision = "0092_company_choice"
branch_labels = None
depends_on = None

TABLE = "service_sign_ins"
QUESTIONS = "service_questions"


def upgrade() -> None:
    safe_add_column(TABLE, sa.Column("choice", sa.String(16), nullable=True))
    safe_add_column(QUESTIONS, sa.Column("held_by", sa.String(16), nullable=True))


def downgrade() -> None:
    connection = op.get_bind()
    if "choice" not in {column["name"] for column in sa.inspect(connection).get_columns(TABLE)}:
        return
    if connection.dialect.name != "sqlite":
        connection.exec_driver_sql(f"LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE")
    rows = sa.table(TABLE, sa.column("choice"), sa.column("outcome"), sa.column("expires_at", sa.DateTime(timezone=True)))
    if connection.scalar(sa.select(sa.func.count()).select_from(rows).where(rows.c.choice == "without", rows.c.outcome.is_(None), rows.c.expires_at > datetime.now(UTC))):
        raise RuntimeError("Cannot downgrade: an administrator is connecting an account for the company with which not everything may be done, and the release before would allow it. Wait a quarter of an hour, or stay on this release.")
    if "held_by" in {column["name"] for column in sa.inspect(connection).get_columns(QUESTIONS)}:
        op.drop_column(QUESTIONS, "held_by")
    op.drop_column(TABLE, "choice")
