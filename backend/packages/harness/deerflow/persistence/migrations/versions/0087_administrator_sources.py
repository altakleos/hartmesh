"""Where the administrator role of each account comes from.

`0087_administrator_sources` gives every stored administrator who is not deleted
one source, also one who is off: the provider for an account of the company's
sign-in, the start for one with a password. Who gave it and when is not known and
stays empty. No role and no session changes. Downgrade refuses while there is a
decision made here; the other sources can be read from the accounts again.
"""

import sqlalchemy as sa
from alembic import op

revision = "0087_administrator_sources"
down_revision = "0086_password_links"
branch_labels = None
depends_on = None

TABLE = "administrator_sources"
FILL = f"""
INSERT INTO {TABLE} (account_id, source)
SELECT users.id, CASE WHEN COALESCE(users.oauth_provider, '') <> '' AND COALESCE(users.oauth_id, '') <> '' THEN 'provider' ELSE 'start' END
FROM users
WHERE users.system_role = 'admin' AND users.released_at IS NULL
AND NOT EXISTS (SELECT 1 FROM {TABLE} AS known WHERE known.account_id = users.id)
"""


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def upgrade() -> None:
    connection = _writer()
    if not sa.inspect(connection).has_table(TABLE):
        op.create_table(
            TABLE,
            sa.Column("account_id", sa.String(36), primary_key=True),
            sa.Column("source", sa.String(16), primary_key=True),
            sa.Column("by_kind", sa.String(16), nullable=True),
            sa.Column("by_id", sa.String(36), nullable=True),
            sa.Column("at", sa.DateTime(timezone=True), nullable=True),
        )
    if sa.inspect(connection).has_table("users"):
        connection.execute(sa.text(FILL))


def downgrade() -> None:
    connection = _writer()
    if not sa.inspect(connection).has_table(TABLE):
        return
    if connection.dialect.name == "postgresql":
        connection.exec_driver_sql(f"LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE")
    if connection.scalar(sa.text(f"SELECT 1 FROM {TABLE} WHERE source = 'here' LIMIT 1")):
        raise RuntimeError("Cannot downgrade: administrators were made here, and that would be forgotten. Restore the copy made before the upgrade.")
    op.drop_table(TABLE)
