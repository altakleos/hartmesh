"""Keep what still has to end, or to come back, for an account, so that any process can go on with it.

`0085_account_work` follows `0084_batch_item_stop`. `account_work` has at most one
row per account and starts empty: no row means there is nothing left to do.
`account_acts` gets `changed`, false for a request that found everything as it
should be; it is kept so that the same request can be answered again. Downgrade
refuses while there is work left, and once such a request is stored: an earlier
release would read it as a change.
"""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0085_account_work"
down_revision = "0084_batch_item_stop"
branch_labels = None
depends_on = None


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def upgrade() -> None:
    connection = _writer()
    if not sa.inspect(connection).has_table("account_work"):
        op.create_table(
            "account_work",
            sa.Column("account_id", sa.String(36), primary_key=True),
            sa.Column("kind", sa.String(16), nullable=False),
            sa.Column("act_id", sa.String(36), nullable=False),
            sa.Column("started_at", sa.Double(), nullable=False),
            sa.Column("asked_at", sa.Double(), nullable=False),
            sa.Column("deadline_at", sa.Double(), nullable=False),
            sa.Column("tries", sa.Integer(), nullable=False),
            sa.Column("state", sa.String(16), nullable=False),
            sa.Column("can_retry", sa.Boolean(), nullable=False),
            sa.Column("possible_until", sa.Double(), nullable=True),
            sa.Column("step", sa.String(32), nullable=True),
            sa.Column("detail", sa.JSON(), nullable=False),
            sa.Column("holder", sa.String(64), nullable=True),
            sa.Column("epoch", sa.BigInteger(), nullable=False),
            sa.Column("lease_expires_at", sa.Double(), nullable=False),
        )
    safe_add_column("account_acts", sa.Column("changed", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    connection = _writer()
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names())
    present = [name for name in ("account_acts", "account_work") if name in tables]
    if connection.dialect.name == "postgresql" and present:
        connection.exec_driver_sql(f"LOCK TABLE {', '.join(present)} IN ACCESS EXCLUSIVE MODE")
    marked = "account_acts" in tables and "changed" in {column["name"] for column in inspector.get_columns("account_acts")}
    if "account_work" in tables and connection.scalar(sa.text("SELECT 1 FROM account_work LIMIT 1")):
        raise RuntimeError("Cannot downgrade: the work of an account is still being ended or brought back. Start this release until that is done, turn the account on, or restore the copy made before the upgrade.")
    if marked and connection.scalar(sa.text("SELECT 1 FROM account_acts WHERE NOT changed LIMIT 1")):
        raise RuntimeError("Cannot downgrade: requests that changed nothing are recorded here, and an earlier release would read them as changes. Restore the copy made before the upgrade.")
    if "account_work" in tables:
        op.drop_table("account_work")
    if marked:
        op.drop_column("account_acts", "changed")
