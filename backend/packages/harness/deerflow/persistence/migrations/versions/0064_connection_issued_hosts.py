"""Record where installation-bound connection credentials were issued."""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import safe_add_column

revision = "0064_connection_issued_hosts"
down_revision = "0063_directory_name_search"
branch_labels = None
depends_on = None

TABLES = ("connection_clients", "service_connections")


def upgrade() -> None:
    for table in TABLES:
        safe_add_column(table, sa.Column("issued_hosts", sa.JSON(none_as_null=True), nullable=True))


def downgrade() -> None:
    for table in TABLES:
        if any(column["name"] == "issued_hosts" for column in sa.inspect(op.get_bind()).get_columns(table)):
            op.drop_column(table, "issued_hosts")
