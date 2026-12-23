"""Links with which somebody chooses the password of their account.

`0086_password_links` starts with an empty table. No foreign key: the row goes
with its account in the transaction that deletes it. The database itself refuses
the same hash twice and a second open link for an account. Downgrade refuses
while there is a link: the release before knows no way in for somebody who has no
password yet. An operator's reset gave a one-time password, which it knows.
"""

import sqlalchemy as sa
from alembic import op

revision = "0086_password_links"
down_revision = "0085_account_work"
branch_labels = None
depends_on = None

TABLE = "password_links"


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
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("account_id", sa.String(36), nullable=False),
            sa.Column("key_hash", sa.String(64), nullable=True),
            sa.Column("kind", sa.String(16), nullable=False),
            sa.Column("made_by_kind", sa.String(16), nullable=False),
            sa.Column("made_by_id", sa.String(36), nullable=True),
            sa.Column("made_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_day", sa.Date(), nullable=False),
            sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("session_version", sa.Integer(), nullable=False),
            sa.Column("notice_due", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("told_at", sa.DateTime(timezone=True), nullable=True),
        )
    present = {index["name"] for index in sa.inspect(connection).get_indexes(TABLE)}
    if "uq_password_links_key_hash" not in present:
        op.create_index("uq_password_links_key_hash", TABLE, ["key_hash"], unique=True)
    if "uq_password_links_open" not in present:
        open_link = sa.text("key_hash IS NOT NULL")
        op.create_index("uq_password_links_open", TABLE, ["account_id"], unique=True, sqlite_where=open_link, postgresql_where=open_link)


def downgrade() -> None:
    connection = _writer()
    if not sa.inspect(connection).has_table(TABLE):
        return
    if connection.dialect.name == "postgresql":
        connection.exec_driver_sql(f"LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE")
    if connection.scalar(sa.text(f"SELECT 1 FROM {TABLE} WHERE kind <> 'reset' LIMIT 1")):
        raise RuntimeError("Cannot downgrade: links to choose a password were made here, and whoever still waits for theirs would have no way in. Stay on this release, or restore the copy made before the upgrade.")
    op.drop_table(TABLE)
