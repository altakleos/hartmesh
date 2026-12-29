"""Make room for the items of memories as rows of their own.

`0104_memory_items` follows `0103_where_conversations_begin`. ``memory_items``
and ``person_memory_marks`` start empty. The row of each memory gets a revision,
which starts at 0, and empty columns for when it was changed, what was deleted or
dropped, and what became of its files. No memory is read or changed.

Downgrade refuses while an item or a mark is stored, or a memory's row holds when
something was deleted, what was dropped or that its files were moved: the release
before keeps none of this. A revision alone is no reason.
"""

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import lock_tables, safe_add_column

revision = "0104_memory_items"
down_revision = "0103_where_conversations_begin"
branch_labels = None
depends_on = None

_ITEMS, _MARKS = "memory_items", "person_memory_marks"
_PERSON, _SYNTH = "memory_clearings", "agent_instance_memory"


def _moment(name, *, nullable=True):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _added():
    """The new columns of each memory's row."""

    def both():
        return [
            sa.Column("revision", sa.Integer(), nullable=False, server_default="0"),
            _moment("changed_at"),
            _moment("deleted_at"),
            _moment("deleted_said_at"),
            sa.Column("dropped", sa.JSON(none_as_null=True), nullable=True),
        ]

    return {_PERSON: [*both(), _moment("one_cleared_at"), _moment("main_cleared_at"), sa.Column("files", sa.String(16), nullable=False, server_default="")], _SYNTH: both()}


# What a memory's row may hold that the release before would lose.
_HELD = {
    _PERSON: "deleted_at IS NOT NULL OR deleted_said_at IS NOT NULL OR dropped IS NOT NULL OR one_cleared_at IS NOT NULL OR main_cleared_at IS NOT NULL OR files <> ''",
    _SYNTH: "deleted_at IS NOT NULL OR deleted_said_at IS NOT NULL OR dropped IS NOT NULL",
}


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def upgrade() -> None:
    connection = _writer()
    lock_tables(connection, revision, [_PERSON, _SYNTH])
    there = set(sa.inspect(connection).get_table_names())
    if _ITEMS not in there:
        op.create_table(
            _ITEMS,
            sa.Column("n", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True),
            sa.Column("instance_id", sa.String(32), nullable=False),
            sa.Column("user_id", sa.String(255), nullable=False),
            sa.Column("agent_name", sa.String(255), nullable=False),
            sa.Column("id", sa.String(255), nullable=False),
            sa.Column("text", sa.Text(), nullable=False),
            sa.Column("words", sa.Text(), nullable=False, server_default=""),
            sa.Column("cutter", sa.String(16), nullable=False, server_default=""),
            sa.Column("same", sa.String(64), nullable=False),
            sa.Column("category", sa.Text(), nullable=False),
            sa.Column("confidence", sa.Double(), nullable=False),
            sa.Column("revision", sa.Integer(), nullable=False),
            _moment("made_at", nullable=False),
            _moment("used_at", nullable=False),
            sa.Column("by_hand", sa.Boolean(), nullable=False, server_default=sa.false()),
            _moment("held_since"),
            _moment("review_at"),
            _moment("expires_at"),
            sa.Column("earlier", sa.JSON(none_as_null=True), nullable=True),
            sa.Column("data", sa.JSON(), nullable=False),
        )
        whose = ["instance_id", "user_id", "agent_name"]
        op.create_index("ux_memory_items_id", _ITEMS, [*whose, "id"], unique=True)
        op.create_index("ix_memory_items_same", _ITEMS, [*whose, "same"])
        op.create_index("ix_memory_items_made", _ITEMS, ["user_id", "instance_id", "agent_name", "made_at"])
    if _MARKS not in there:
        op.create_table(
            _MARKS,
            sa.Column("user_id", sa.String(255), nullable=False),
            sa.Column("agent_name", sa.String(255), nullable=False),
            sa.Column("thread_id", sa.String(64), nullable=False),
            sa.Column("mark", sa.JSON(), nullable=False),
            _moment("handed_at", nullable=False),
            sa.PrimaryKeyConstraint("user_id", "agent_name", "thread_id", name="pk_person_memory_marks"),
        )
        op.create_index("ix_person_memory_marks_thread", _MARKS, ["thread_id"])
    for table, columns in _added().items():
        for column in columns:
            safe_add_column(table, column)


def downgrade() -> None:
    connection = _writer()
    inspector = sa.inspect(connection)
    tables = [table for table in (_ITEMS, _MARKS) if inspector.has_table(table)]
    columns = {table: [column.name for column in added if column.name in {found["name"] for found in inspector.get_columns(table)}] for table, added in _added().items()}
    lock_tables(connection, revision, [_PERSON, _SYNTH, *tables])
    asked = [f"SELECT 1 FROM {table} LIMIT 1" for table in tables]
    asked += [f"SELECT 1 FROM {table} WHERE {_HELD[table]} LIMIT 1" for table, added in _added().items() if len(columns[table]) == len(added)]
    if any(connection.scalar(sa.text(question)) for question in asked):
        raise RuntimeError("Cannot downgrade: memories are stored item by item, or note what was deleted, and the release before would lose it. Stay on this release, or restore the copy made before the upgrade.")
    for table in tables:
        op.drop_table(table)
    for table, names in columns.items():
        for name in names:
            op.drop_column(table, name)
