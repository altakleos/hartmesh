"""Keep private evidence for instructions supplied through the schedule tool."""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import lock_tables, safe_add_column

revision = "0111_schedule_sources"
down_revision = "0110_task_search"
branch_labels = None
depends_on = None


def _start():
    db = op.get_bind()
    if db.dialect.name == "sqlite":
        db.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    lock_tables(db, revision, ["scheduled_tasks"])
    return sa.inspect(db)


def upgrade():
    _start()
    safe_add_column("scheduled_tasks", sa.Column("instruction_sources", sa.Text(), nullable=True))


def downgrade():
    inspector = _start()
    # Avoid a SQLite rebuild that could cascade to occurrences.
    if "instruction_sources" in {c["name"] for c in inspector.get_columns("scheduled_tasks")}:
        op.drop_column("scheduled_tasks", "instruction_sources")
