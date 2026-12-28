"""Keep how often a memory got a new name, and the names of deleted private instances.

`0101_memory_numbers` follows `0100_memory_clearings`. ``memory_clearings.number``
starts at 0, ``memory_clearings_pending.renews`` as false, and
``instance_memory_names_left`` starts empty. No memory is read or changed.
Downgrade refuses while a number is above 0, a custom agent has a row without a
time, or an instance's name is left: the release before would lose what says
under which names a memory lies.
"""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0101_memory_numbers"
down_revision = "0100_memory_clearings"
branch_labels = None
depends_on = None

_RECORD, _PENDING, _LEFT = "memory_clearings", "memory_clearings_pending", "instance_memory_names_left"


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def upgrade() -> None:
    connection = _writer()
    safe_add_column(_RECORD, sa.Column("number", sa.Integer(), nullable=False, server_default="0"))
    safe_add_column(_PENDING, sa.Column("renews", sa.Boolean(), nullable=False, server_default=sa.false()))
    if not sa.inspect(connection).has_table(_LEFT):
        op.create_table(
            _LEFT,
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("account_id", sa.String(255), nullable=False),
            sa.Column("instance_id", sa.String(32), nullable=False),
            sa.Column("epoch", sa.Integer(), nullable=False),
        )
        op.create_index("ix_instance_memory_names_left_account", _LEFT, ["account_id"])


def downgrade() -> None:
    connection = _writer()
    inspector = sa.inspect(connection)
    left = inspector.has_table(_LEFT)
    columns = {table: column for table, column in ((_RECORD, "number"), (_PENDING, "renews")) if any(found["name"] == column for found in inspector.get_columns(table))}
    if connection.dialect.name == "postgresql":
        connection.exec_driver_sql(f"LOCK TABLE {', '.join([_RECORD, _PENDING, *([_LEFT] if left else [])])} IN ACCESS EXCLUSIVE MODE")
    asked = [f"SELECT 1 FROM {_RECORD} WHERE number > 0 OR (agent_name <> '' AND cleared_at IS NULL) LIMIT 1"] if _RECORD in columns else []
    asked += [f"SELECT 1 FROM {_LEFT} LIMIT 1"] if left else []
    if any(connection.scalar(sa.text(question)) for question in asked):
        raise RuntimeError("Cannot downgrade: memories have new names, and the release before would lose what says which. Stay on this release, or restore the copy made before the upgrade.")
    if left:
        op.drop_table(_LEFT)
    for table, column in columns.items():
        op.drop_column(table, column)
