"""Keep where a conversation begins, and since when a task's texts are what they are.

`0103_where_conversations_begin` follows `0102_conversations_begun_alone`.
``threads_meta.began_at`` and ``began_as`` start empty: an existing conversation
began when its row was made. ``scheduled_tasks.prompt_changed_at`` is filled with
the day each task was made, in one statement; the moments beside its other texts
and ``agent_work.began_at`` start empty, which says the same. Downgrade drops the
columns; nothing else is touched.
"""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import lock_tables, safe_add_column

revision = "0103_where_conversations_begin"
down_revision = "0102_conversations_begun_alone"
branch_labels = None
depends_on = None

_COLUMNS = (
    ("threads_meta", "began_at", sa.DateTime(timezone=True)),
    ("threads_meta", "began_as", sa.String(16)),
    ("scheduled_tasks", "prompt_changed_at", sa.DateTime(timezone=True)),
    ("scheduled_tasks", "goal_changed_at", sa.DateTime(timezone=True)),
    ("scheduled_tasks", "stop_condition_changed_at", sa.DateTime(timezone=True)),
    ("scheduled_tasks", "done_when_changed_at", sa.DateTime(timezone=True)),
    ("scheduled_tasks", "standing_notes_since", sa.DateTime(timezone=True)),
    ("agent_work", "began_at", sa.DateTime(timezone=True)),
)
# What this and `0104_memory_items` change, in the order most sessions use them.
_CHANGED = ("threads_meta", "scheduled_tasks", "agent_work", "memory_clearings", "agent_instance_memory")


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def upgrade() -> None:
    connection = _writer()
    lock_tables(connection, revision, _CHANGED)
    for table, column, kind in _COLUMNS:
        safe_add_column(table, sa.Column(column, kind, nullable=True))
    connection.exec_driver_sql("UPDATE scheduled_tasks SET prompt_changed_at = created_at WHERE prompt_changed_at IS NULL")


def downgrade() -> None:
    connection = _writer()
    for table, column, _kind in reversed(_COLUMNS):
        if any(found["name"] == column for found in sa.inspect(connection).get_columns(table)):
            op.drop_column(table, column)
