"""Keep short-lived conversation order references outside transcript storage."""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import lock_tables

revision = "0109_conversation_pages"
down_revision = "0108_colleagues"
branch_labels = None
depends_on = None


def _start():
    db = op.get_bind()
    if db.dialect.name == "sqlite":
        db.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    lock_tables(db, revision, ["threads_meta", "conversation_walks", "conversation_places"])
    return sa.inspect(db)


def upgrade():
    inspector = _start()
    if not inspector.has_table("conversation_walks"):
        op.create_table(
            "conversation_walks",
            sa.Column("id", sa.String(32), primary_key=True),
            sa.Column("user_id", sa.String(128), nullable=False, index=True),
            sa.Column("scope", sa.String(64), nullable=False),
            sa.Column("expires", sa.DateTime(timezone=True), nullable=False, index=True),
            sa.Column("secret", sa.LargeBinary(44), nullable=False),
        )
    if not inspector.has_table("conversation_places"):
        op.create_table(
            "conversation_places",
            sa.Column("walk", sa.String(32), sa.ForeignKey("conversation_walks.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("n", sa.Integer, primary_key=True),
            sa.Column("thread_id", sa.String(64), sa.ForeignKey("threads_meta.thread_id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("incarnation", sa.String(32)),
            sa.Column("participation", sa.String(32)),
        )


def downgrade():
    inspector = _start()
    for table in ("conversation_places", "conversation_walks"):
        if inspector.has_table(table):
            op.drop_table(table)
