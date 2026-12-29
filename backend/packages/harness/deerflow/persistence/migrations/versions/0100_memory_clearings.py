"""Keep when a memory was cleared, and how far a synth learned each conversation.

`0100_memory_clearings` follows `0098_first_page_marks`. Three tables and
``agent_instance_memory.cleared_at`` start empty: earlier clearings were not
recorded. No memory is read or changed. Downgrade refuses while anything is
recorded, as the release before would learn cleared content again; a
``memory_clearings`` row without a time records no clearing and does not count.
"""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0100_memory_clearings"
down_revision = "0098_first_page_marks"
branch_labels = None
depends_on = None

_TABLES = ("memory_clearings", "memory_clearings_pending", "agent_instance_memory_marks")
_MEMORY = "agent_instance_memory"


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def _moment(name, **options):
    return sa.Column(name, sa.DateTime(timezone=True), **options)


def upgrade() -> None:
    connection = _writer()
    there = set(sa.inspect(connection).get_table_names())
    if "memory_clearings" not in there:
        op.create_table(
            "memory_clearings",
            sa.Column("user_id", sa.String(255), nullable=False),
            sa.Column("agent_name", sa.String(255), nullable=False),
            _moment("cleared_at", nullable=True),
            sa.PrimaryKeyConstraint("user_id", "agent_name", name="pk_memory_clearings"),
        )
    if "memory_clearings_pending" not in there:
        op.create_table(
            "memory_clearings_pending",
            sa.Column("token", sa.String(32), primary_key=True),
            sa.Column("user_id", sa.String(255), nullable=False),
            sa.Column("agent_name", sa.String(255), nullable=False),
            _moment("started_at", nullable=False),
        )
        op.create_index("ix_memory_clearings_pending_user", "memory_clearings_pending", ["user_id", "agent_name"])
    if "agent_instance_memory_marks" not in there:
        op.create_table(
            "agent_instance_memory_marks",
            sa.Column("instance_id", sa.String(32), sa.ForeignKey("agent_instances.id"), primary_key=True),
            sa.Column("thread_id", sa.String(64), primary_key=True),
            sa.Column("mark", sa.JSON(), nullable=False),
            _moment("handed_at", nullable=False),
        )
        op.create_index("ix_agent_instance_memory_marks_thread", "agent_instance_memory_marks", ["thread_id"])
    safe_add_column(_MEMORY, _moment("cleared_at", nullable=True))


def downgrade() -> None:
    connection = _writer()
    inspector = sa.inspect(connection)
    there = [table for table in _TABLES if inspector.has_table(table)]
    column = any(found["name"] == "cleared_at" for found in inspector.get_columns(_MEMORY))
    if connection.dialect.name == "postgresql":
        connection.exec_driver_sql(f"LOCK TABLE {', '.join([*there, _MEMORY])} IN ACCESS EXCLUSIVE MODE")
    recorded = {"memory_clearings": " WHERE cleared_at IS NOT NULL"}
    asked = [f"SELECT 1 FROM {table}{recorded.get(table, '')} LIMIT 1" for table in there]
    asked += [f"SELECT 1 FROM {_MEMORY} WHERE cleared_at IS NOT NULL LIMIT 1"] if column else []
    if any(connection.scalar(sa.text(question)) for question in asked):
        raise RuntimeError("Cannot downgrade: memories were cleared, or are being changed, or synths noted how far they learned, and the release before keeps none of this. Stay on this release, or restore the copy made before the upgrade.")
    for table in there:
        op.drop_table(table)
    if column:
        op.drop_column(_MEMORY, "cleared_at")
