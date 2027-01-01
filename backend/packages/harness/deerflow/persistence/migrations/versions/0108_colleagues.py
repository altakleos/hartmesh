"""Only newly admitted contributions have a position. Existing participation starts at zero."""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import lock_tables, safe_add_column

revision = "0108_colleagues"
down_revision = "0107_teams"
branch_labels = None
depends_on = None

_PEOPLE = "agent_conversation_participants"
_EVENTS = "run_events"
_INDEX = "ix_events_contribution"


def _start():
    db = op.get_bind()
    if db.dialect.name == "sqlite":
        db.exec_driver_sql("UPDATE alembic_version SET version_num=version_num WHERE 0")
    lock_tables(db, revision, [_PEOPLE, _EVENTS])
    return sa.inspect(db)


def upgrade():
    inspector = _start()
    safe_add_column(_PEOPLE, sa.Column("participation_id", sa.String(32)))
    for column in ("seen_message_seq", "colleague_version"):
        safe_add_column(_PEOPLE, sa.Column(column, sa.BigInteger(), nullable=False, server_default="0"))
    safe_add_column(_EVENTS, sa.Column("colleague_seq", sa.BigInteger()))
    safe_add_column(_EVENTS, sa.Column("contribution_key", sa.String(64)))
    if not any(index["name"] == _INDEX for index in inspector.get_indexes(_EVENTS)):
        op.create_index(_INDEX, _EVENTS, ["thread_id", "contribution_key", "seq"])


def downgrade():
    inspector = _start()
    if any(index["name"] == _INDEX for index in inspector.get_indexes(_EVENTS)):
        op.drop_index(_INDEX, table_name=_EVENTS)
    for table, columns in ((_PEOPLE, ("participation_id", "seen_message_seq", "colleague_version")), (_EVENTS, ("colleague_seq", "contribution_key"))):
        for item in inspector.get_columns(table):
            if item["name"] in columns:
                op.drop_column(table, item["name"])
