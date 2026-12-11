"""Keep scheduled-task web notices and failures without a run row."""

import sqlalchemy as sa

from deerflow.persistence.migrations._helpers import safe_add_column, safe_drop_column

revision = "0065_scheduled_task_web_notices"
down_revision = "0064_connection_issued_hosts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing run history drives the list. It does not create new notices.
    safe_add_column("scheduled_tasks", sa.Column("web_notice", sa.JSON(), nullable=True))
    safe_add_column("scheduled_tasks", sa.Column("unrecorded_scheduled_failure", sa.JSON(), nullable=True))


def downgrade() -> None:
    safe_drop_column("scheduled_tasks", "unrecorded_scheduled_failure")
    safe_drop_column("scheduled_tasks", "web_notice")
