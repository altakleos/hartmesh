"""Each person's model and thinking time for each chat.

`0095_thread_model_choices` starts with an empty table; browsers hand over
later what they kept themselves. No foreign key: the rows go with their chat or
their account. Downgrade refuses while anybody has a choice, as the release
before would answer their chats with another model. A row without a choice only
says that there is none.
"""

import sqlalchemy as sa
from alembic import op

revision = "0095_thread_model_choices"
down_revision = "0094_first_page"
branch_labels = None
depends_on = None

TABLE = "thread_model_choices"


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
            sa.Column("thread_id", sa.String(64), nullable=False),
            sa.Column("user_id", sa.String(64), nullable=False),
            sa.Column("model_name", sa.String(255), nullable=True),
            sa.Column("mode", sa.String(16), nullable=True),
            sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("thread_id", "user_id", name="pk_thread_model_choices"),
        )
    if "ix_thread_model_choices_user_id" not in {index["name"] for index in sa.inspect(connection).get_indexes(TABLE)}:
        op.create_index("ix_thread_model_choices_user_id", TABLE, ["user_id"])


def downgrade() -> None:
    connection = _writer()
    if not sa.inspect(connection).has_table(TABLE):
        return
    if connection.dialect.name == "postgresql":
        connection.exec_driver_sql(f"LOCK TABLE {TABLE} IN ACCESS EXCLUSIVE MODE")
    if connection.scalar(sa.text(f"SELECT 1 FROM {TABLE} WHERE model_name IS NOT NULL OR mode IS NOT NULL LIMIT 1")):
        raise RuntimeError("Cannot downgrade: people chose a model or a thinking time for their chats, and the release before would answer them with another. Stay on this release, or restore the copy made before the upgrade.")
    op.drop_table(TABLE)
