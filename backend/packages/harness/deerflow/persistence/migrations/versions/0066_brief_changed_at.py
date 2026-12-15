"""Retain when a synth last adopted a different brief."""

import sqlalchemy as sa

from deerflow.persistence.migrations._helpers import safe_add_column, safe_drop_column

revision = "0066_brief_changed_at"
down_revision = "0065_scheduled_task_web_notices"
branch_labels = None
depends_on = None


def upgrade() -> None:
    safe_add_column("agent_instances", sa.Column("brief_changed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    safe_drop_column("agent_instances", "brief_changed_at")
