"""Keep what has to return to somebody whose account is off, and count what did.

`0083_held_while_off` follows `0082_account_acts`. `held_connection_grants` and
`account_returned_work` start empty: what an earlier release took away when it
turned an account off is not known any more. No foreign key: a connection or a
synth that is deleted meanwhile does not return, and must not wait for this.
Downgrade refuses while either table holds a row.
"""

import sqlalchemy as sa
from alembic import op

revision = "0083_held_while_off"
down_revision = "0082_account_acts"
branch_labels = None
depends_on = None

TABLES = ("held_connection_grants", "account_returned_work")


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def upgrade() -> None:
    connection = _writer()
    if not sa.inspect(connection).has_table("held_connection_grants"):
        op.create_table(
            "held_connection_grants",
            sa.Column("issuer", sa.String(512), primary_key=True),
            sa.Column("subject", sa.String(255), primary_key=True),
            sa.Column("instance_id", sa.String(32), primary_key=True),
            sa.Column("connection_id", sa.String(32), primary_key=True),
            sa.Column("account_id", sa.String(36), nullable=False),
            sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
        )
    if not sa.inspect(connection).has_table("account_returned_work"):
        op.create_table(
            "account_returned_work",
            sa.Column("account_id", sa.String(36), primary_key=True),
            sa.Column("act_id", sa.String(36), primary_key=True),
            sa.Column("items", sa.JSON(), nullable=False),
            sa.Column("told_at", sa.DateTime(timezone=True), nullable=True),
        )


def downgrade() -> None:
    connection = _writer()
    present = [name for name in TABLES if sa.inspect(connection).has_table(name)]
    if connection.dialect.name == "postgresql" and present:
        connection.exec_driver_sql(f"LOCK TABLE {', '.join(present)} IN ACCESS EXCLUSIVE MODE")
    if any(connection.scalar(sa.text(f"SELECT 1 FROM {name} LIMIT 1")) for name in present):
        raise RuntimeError("Cannot downgrade: connections wait here for accounts that are off, or somebody has not been told yet what came back. Turn those accounts on, or restore the copy made before the upgrade.")
    for name in present:
        op.drop_table(name)
