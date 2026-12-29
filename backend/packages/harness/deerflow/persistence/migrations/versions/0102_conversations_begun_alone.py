"""Keep how a conversation with a synth began.

`0102_conversations_begun_alone` follows `0101_memory_numbers`.
``agent_conversations.begun_alone`` starts empty: how an earlier conversation
began can't be told, and empty never counts as alone. Downgrade drops the
column, which only loses that knowledge, so that nothing counts as alone.

An upgrade is one transaction, so a table locked here stays locked until the last
revision is done. This one is the first after a release and therefore takes all
tables that it and the next three change, before it changes any.
"""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import lock_tables, safe_add_column

revision = "0102_conversations_begun_alone"
down_revision = "0101_memory_numbers"
branch_labels = None
depends_on = None

_TABLE, _COLUMN = "agent_conversations", "begun_alone"
# What this, `0103_where_conversations_begin`, `0104_memory_items` and `0105_synth_memories_in_rows` change, in the order most sessions use them.
_CHANGED = ("threads_meta", _TABLE, "scheduled_tasks", "agent_work", "memory_clearings", "agent_instance_memory")


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def upgrade() -> None:
    lock_tables(_writer(), revision, _CHANGED)
    safe_add_column(_TABLE, sa.Column(_COLUMN, sa.Boolean(), nullable=True))


def downgrade() -> None:
    connection = _writer()
    if any(found["name"] == _COLUMN for found in sa.inspect(connection).get_columns(_TABLE)):
        op.drop_column(_TABLE, _COLUMN)
