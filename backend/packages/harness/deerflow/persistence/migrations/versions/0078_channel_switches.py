"""Persist company pauses separately from channel credentials."""

import sqlalchemy as sa
from alembic import op

revision = "0078_channel_switches"
down_revision = "0077_search_health"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("channel_switches"):
        op.create_table(
            "channel_switches",
            sa.Column("provider", sa.String(64), primary_key=True),
            sa.Column("switched_on", sa.Boolean(), nullable=False),
            sa.Column("actor", sa.String(255), nullable=False),
            sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade() -> None:
    conn = op.get_bind()
    if not sa.inspect(conn).has_table("channel_switches"):
        return
    if conn.scalar(sa.text("SELECT 1 FROM channel_switches LIMIT 1")):
        raise RuntimeError("Restore the backup to roll back active channel settings")
    op.drop_table("channel_switches")
