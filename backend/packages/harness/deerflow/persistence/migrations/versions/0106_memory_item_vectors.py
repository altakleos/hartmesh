"""Keep derived vectors separately from the memory items they belong to."""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import lock_tables, safe_add_column

revision = "0106_memory_item_vectors"
down_revision = "0105_synth_memories_in_rows"
branch_labels = None
depends_on = None

_MEMORIES = ("memory_clearings", "agent_instance_memory")
_VECTORS = "memory_item_vectors"


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # Keep schema inspection, DDL and the revision stamp together.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    lock_tables(connection, revision, [*_MEMORIES, "memory_items", _VECTORS])
    return sa.inspect(connection)


def upgrade() -> None:
    inspector = _writer()
    for table in _MEMORIES:
        safe_add_column(table, sa.Column("vectors_of", sa.String(255), nullable=False, server_default=""))
        safe_add_column(table, sa.Column("vectors_at", sa.Integer(), nullable=False, server_default="0"))
    if not inspector.has_table(_VECTORS):
        op.create_table(
            _VECTORS,
            sa.Column("n", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), sa.ForeignKey("memory_items.n", ondelete="CASCADE"), primary_key=True, autoincrement=False),
            sa.Column("model", sa.String(255), nullable=False),
            sa.Column("vector", sa.LargeBinary(), nullable=False),
        )


def downgrade() -> None:
    inspector = _writer()
    if inspector.has_table(_VECTORS):
        op.drop_table(_VECTORS)
    for table in _MEMORIES:
        # Native DROP COLUMN preserves the existing constraints and their dependents.
        for column in inspector.get_columns(table):
            if column["name"] in ("vectors_at", "vectors_of"):
                op.drop_column(table, column["name"])
