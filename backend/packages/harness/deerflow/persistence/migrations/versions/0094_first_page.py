"""Add ``first_page_rows`` and two columns of ``service_sign_ins``.

The table starts empty: while the page is closed nothing is written to it, and
what belongs to existing accounts is filled in when it opens. Downgrade refuses
if it has any row.
"""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0094_first_page"
down_revision = "0093_sign_in_choice"
branch_labels = None
depends_on = None

_ADDED = ("switches_on", "switch_seen_at")


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def upgrade() -> None:
    connection = _writer()
    safe_add_column("service_sign_ins", sa.Column("switches_on", sa.Boolean(), nullable=False, server_default=sa.false()))
    safe_add_column("service_sign_ins", sa.Column("switch_seen_at", sa.DateTime(timezone=True), nullable=True))
    if sa.inspect(connection).has_table("first_page_rows"):
        return
    op.create_table(
        "first_page_rows",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("key", sa.String(80), primary_key=True),
        sa.Column("days", sa.JSON(), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    connection = _writer()
    inspector = sa.inspect(connection)
    if inspector.has_table("first_page_rows"):
        if connection.dialect.name == "postgresql":
            connection.exec_driver_sql("LOCK TABLE first_page_rows IN ACCESS EXCLUSIVE MODE")
        if connection.scalar(sa.text("SELECT 1 FROM first_page_rows LIMIT 1")):
            raise RuntimeError("Cannot downgrade: people have used or been shown rows on a new chat. To go back, restore the copy made before the upgrade.")
        op.drop_table("first_page_rows")
    if inspector.has_table("service_sign_ins"):
        present = {column["name"] for column in inspector.get_columns("service_sign_ins")}
        for name in _ADDED:
            if name in present:
                op.drop_column("service_sign_ins", name)
