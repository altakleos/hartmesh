"""Keep with the company's connection to a service what everybody may do with it.

`0092_company_choice` adds `choice` to `service_connections`. It is the
company's: every company connection in place gives everything, as before, so it
gets `with`, and a person's own stays empty. An empty value written later at a
company connection gives nothing: that is why the column has no default, and why
running this again fills nothing in. The table is not rebuilt. Downgrade refuses
while a company connection gives less than everything: the release before would
give everybody all of it.
"""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0092_company_choice"
down_revision = "0091_connection_choice"
branch_labels = None
depends_on = None

TABLE = "service_connections"


def _has_a_choice():
    """Whether the column is there already. Nobody writes to the table until this ends."""
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    else:
        connection.exec_driver_sql(f"LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE")
    return connection, "choice" in {column["name"] for column in sa.inspect(connection).get_columns(TABLE)}


def upgrade() -> None:
    connection, there = _has_a_choice()
    if not there:
        safe_add_column(TABLE, sa.Column("choice", sa.String(16), nullable=True))
        connection.execute(sa.text(f"UPDATE {TABLE} SET choice = 'with' WHERE scope = 'company'"))


def downgrade() -> None:
    connection, there = _has_a_choice()
    if not there:
        return
    if connection.scalar(sa.text(f"SELECT 1 FROM {TABLE} WHERE scope = 'company' AND (choice IS NULL OR choice <> 'with') LIMIT 1")):
        raise RuntimeError("Cannot downgrade: an administrator chose that not everything may be done with a company account, and the release before would allow it. Stay on this release, or restore the copy made before the upgrade.")
    op.drop_column(TABLE, "choice")
