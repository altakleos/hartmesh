"""Persist a generation for explicit batch item retries."""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0067_batch_item_retry_generation"
down_revision = "0066_brief_changed_at"
branch_labels = None
depends_on = None


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # Direct Alembic commands can use SQLite's legacy transaction mode.
        # Begin the write before the guard and DDL so a failed stamp rolls both back.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def upgrade() -> None:
    _writer()
    safe_add_column("subagent_batch_items", sa.Column("retry_generation", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    connection = _writer()
    inspector = sa.inspect(connection)
    if not inspector.has_table("subagent_batch_items") or not any(column["name"] == "retry_generation" for column in inspector.get_columns("subagent_batch_items")):
        return

    # Older workers can release a paused follow-up when a sibling finishes,
    # or strand the batch on resume if every item already settled.
    blocked = sa.text("""
        SELECT 1 FROM subagent_batches AS batch
        JOIN subagent_batch_items AS item ON item.batch_id = batch.id
        JOIN subagent_batch_dependencies AS dep ON dep.item_id = item.id
        JOIN subagent_batch_items AS parent ON parent.id = dep.prerequisite_id
        WHERE batch.status = 'paused' AND item.status = 'failed'
          AND (parent.status <> 'succeeded' OR parent.stop_reason IS NOT NULL)
        LIMIT 1
    """)
    if connection.scalar(blocked):
        raise RuntimeError("Cannot downgrade while a paused batch has a failed dependency. Stay on 0067 until the owner resumes or cancels the batch, then drain all writers before retrying.")

    # SQLite's batch rebuild drops the original table, cascading to both
    # foreign keys of subagent_batch_dependencies. Drop only the column.
    op.drop_column("subagent_batch_items", "retry_generation")
