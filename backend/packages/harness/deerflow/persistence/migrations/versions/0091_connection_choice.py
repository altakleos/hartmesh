"""Keep with each switch for a synth what the synth may do with the person's own account.

`0091_connection_choice` adds `choice` to `synth_connection_grants` and
`held_connection_grants`. Every switch in place gives everything, as before, so
it gets `with`. An empty value written later gives nothing: that is why the
column has no default, and why running this again fills nothing in. Neither table
is rebuilt. Downgrade refuses while a switch gives less than everything: the
release before would give the synth all of it.
"""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0091_connection_choice"
down_revision = "0090_agent_instance_jobs"
branch_labels = None
depends_on = None

TABLES = ("synth_connection_grants", "held_connection_grants")


def _tables_with_a_choice():
    """Which of the tables have the column already. Nobody writes to them until this ends."""
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    else:
        connection.exec_driver_sql(f"LOCK TABLE {', '.join(TABLES)} IN ACCESS EXCLUSIVE MODE")
    inspector = sa.inspect(connection)
    return connection, [table for table in TABLES if "choice" in {column["name"] for column in inspector.get_columns(table)}]


def upgrade() -> None:
    connection, there = _tables_with_a_choice()
    for table in TABLES:
        if table not in there:
            safe_add_column(table, sa.Column("choice", sa.String(16), nullable=True))
            connection.execute(sa.text(f"UPDATE {table} SET choice = 'with'"))


def downgrade() -> None:
    connection, there = _tables_with_a_choice()
    if any(connection.scalar(sa.text(f"SELECT 1 FROM {table} WHERE choice IS NULL OR choice <> 'with' LIMIT 1")) for table in there):
        raise RuntimeError("Cannot downgrade: somebody chose that a synth may not do everything with their own account, and the release before would let it. Stay on this release, or restore the copy made before the upgrade.")
    for table in there:
        op.drop_column(table, "choice")
