"""Keep trusted creation and edit evidence. Older rows have neither."""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import lock_tables, safe_add_column

revision = "0110_task_search"
down_revision = "0109_conversation_pages"
branch_labels = None
depends_on = None
INDEX = "ix_threads_meta_created_for_schedule"


def _start():
    db = op.get_bind()
    if db.dialect.name == "sqlite":
        db.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    lock_tables(db, revision, ["threads_meta", "scheduled_tasks"])
    return sa.inspect(db)


def upgrade():
    inspector = _start()
    safe_add_column("threads_meta", sa.Column("created_for_schedule", sa.String(64), nullable=True))
    safe_add_column("scheduled_tasks", sa.Column("instructions_edited_at", sa.DateTime(timezone=True), nullable=True))
    if INDEX not in {i["name"] for i in inspector.get_indexes("threads_meta")}:
        op.create_index(INDEX, "threads_meta", ["created_for_schedule"])


def downgrade():
    inspector = _start()
    if INDEX in {i["name"] for i in inspector.get_indexes("threads_meta")}:
        op.drop_index(INDEX, table_name="threads_meta")
    # Rebuilding either SQLite table can cascade through its dependents.
    for table, column in (("scheduled_tasks", "instructions_edited_at"), ("threads_meta", "created_for_schedule")):
        if column in {c["name"] for c in inspector.get_columns(table)}:
            op.drop_column(table, column)
