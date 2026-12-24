r"""Take the NUL out of stored JSON that a query opens.

PostgreSQL keeps ``\u0000`` in a ``json`` column, but every ``->`` and ``->>`` on
that document fails, also one for another key. A single such document stops each
query that comes across it: a Telegram chat then answers nothing more, and a
conversation does not show its messages. Older releases stored them.

`0088_stored_nul` removes the character, which shows nowhere, from the documents
that queries open and that can hold a person's or a model's words. Every other
byte stays, also a typed backslash followed by ``u0000``. A document that is only
ever read as a whole stays as it is. SQLite opens such a document without an
error, so nothing is changed there. Downgrade changes nothing.
"""

import sqlalchemy as sa
from alembic import op

revision = "0088_stored_nul"
down_revision = "0087_administrator_sources"
branch_labels = None
depends_on = None

OPENED = {
    "agent_lifecycle_operations": ("request",),
    "agent_work": ("blocker",),
    "agent_work_events": ("request", "result"),
    "run_events": ("event_metadata",),
    "runs": ("kwargs_json", "metadata_json", "run_inputs_json"),
    "scheduled_task_runs": ("goal_verdict",),
    "storage_space_file_operations": ("request",),
    "subagent_batches": ("execution_spec", "continuation_json"),
    "telegram_acts": ("body", "continuation", "result"),
    "telegram_callbacks": ("payload",),
    "telegram_inbound_marks": ("route_basis", "sanitized_input"),
    "telegram_outbox": ("payload",),
    "threads_meta": ("metadata_json",),
}
# The backslash that starts the escape has an even number of backslashes before it.
# With an odd number it is itself escaped, and what follows is text somebody typed.
ESCAPE = r"(?<!\\)((?:\\\\)*)\\u0000"


def _statement(table: str, columns: tuple[str, ...]) -> str:
    changes = ", ".join(rf"{column} = regexp_replace({column}::text, '{ESCAPE}', '\1', 'g')::json" for column in columns)
    # The plain search decides for nearly every row; only what it finds is matched exactly.
    found = " OR ".join(rf"(strpos({column}::text, '\u0000') > 0 AND {column}::text ~ '{ESCAPE}')" for column in columns)
    return f"UPDATE {table} SET {changes} WHERE {found}"


def upgrade() -> None:
    connection = op.get_bind()
    if connection.dialect.name != "postgresql":
        return
    present = set(sa.inspect(connection).get_table_names())
    for table, columns in OPENED.items():
        if table in present:
            connection.exec_driver_sql(_statement(table, columns))


def downgrade() -> None:
    """The character carried nothing, and an older release reads the documents without it."""
