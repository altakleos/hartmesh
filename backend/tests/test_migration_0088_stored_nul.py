r"""The upgrade frees what a stored NUL blocked, and changes no other byte.

PostgreSQL keeps ``\u0000`` in a ``json`` document and then refuses to open that
document for any key. The rows here are in the form earlier releases stored.
"""

import json

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError
from test_migration_0059_synths import EARLIER, Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0087_administrator_sources"
REVISION = "0088_stored_nul"
# What a model said, as it stands within the kept source of a sent answer.
SPOKEN = {"kind": "model_text", "source": {"text": "No\x00ted now."}, "version": 2}
CLEAN = {"kind": "model_text", "source": {"text": "Noted now."}, "version": 2}
# A person asked about the escape itself. No NUL is in here.
TYPED = {"text": r"What does \u0000 mean, and \\u0000?", "version": 2}
OPENED = [
    ("agent_lifecycle_operations", "request"),
    ("agent_work", "blocker"),
    ("agent_work_events", "request"),
    ("agent_work_events", "result"),
    ("run_events", "event_metadata"),
    ("runs", "kwargs_json"),
    ("runs", "metadata_json"),
    ("runs", "run_inputs_json"),
    ("scheduled_task_runs", "goal_verdict"),
    ("storage_space_file_operations", "request"),
    ("subagent_batches", "continuation_json"),
    ("subagent_batches", "execution_spec"),
    ("telegram_acts", "body"),
    ("telegram_acts", "continuation"),
    ("telegram_acts", "result"),
    ("telegram_callbacks", "payload"),
    ("telegram_inbound_marks", "route_basis"),
    ("telegram_inbound_marks", "sanitized_input"),
    ("telegram_outbox", "payload"),
    ("threads_meta", "metadata_json"),
]
# What the tables' own rules ask of a row, beside the document.
ROWS = {
    "agent_lifecycle_operations": {"phase": "pending", "prior_status": "active"},
    "agent_work": {"priority": "normal", "status": "open", "review_state": "none"},
    "agent_work_events": {"actor_kind": "human"},
    "storage_space_file_operations": {"actor_kind": "human", "phase": "pending"},
    "telegram_acts": {"state": "pending"},
    "telegram_callbacks": {"target_kind": "work"},
    "telegram_inbound_marks": {"state": "dispatched"},
    "telegram_outbox": {"class": "reply", "state": "sent"},
}


@pytest.fixture(scope="module")
def previous(template):
    database = template.copy()
    database.upgrade(PREVIOUS)
    return database


@pytest.fixture
def before(template, previous):
    return template.copy(previous)


def _keep(database, table, **values):
    """One row without the rows it belongs to: only its documents matter here."""

    def write(connection):
        if database.backend == "postgres":
            connection.exec_driver_sql("SET session_replication_role = replica")
        reflected = sa.Table(table, sa.MetaData(), autoload_with=connection)
        connection.execute(reflected.insert().values(**{**Seed._required(reflected), **ROWS.get(table, {}), **values}))

    database.run(write)


def _open(database, table, column):
    """What a query reads out of the documents, beside the text that holds the NUL."""
    opened = sa.column(column, sa.JSON)["version"].as_integer()
    return database.run(lambda connection: list(connection.scalars(sa.select(opened).select_from(sa.table(table)).order_by(opened))))


def _stored(database, table, column):
    return [value for (value,) in database.execute(f"SELECT CAST({column} AS TEXT) FROM {table} ORDER BY 1")]


def test_every_document_a_query_opens_is_named_and_exists():
    from importlib import import_module

    revision = import_module("deerflow.persistence.migrations.versions.0088_stored_nul")
    assert sorted((table, column) for table, columns in revision.OPENED.items() for column in columns) == OPENED
    for table, column in OPENED:
        assert isinstance(Base.metadata.tables[table].c[column].type, sa.JSON)


@pytest.mark.parametrize(("table", "column"), OPENED)
def test_a_document_with_a_nul_can_be_opened_after_the_upgrade(before, table, column):
    _keep(before, table, **{column: SPOKEN})
    if before.backend == "postgres":
        with pytest.raises(DBAPIError, match="unsupported Unicode escape sequence"):
            _open(before, table, column)
    else:
        assert _open(before, table, column) == [2]
    before.upgrade(REVISION)
    assert _open(before, table, column) == [2]
    kept = CLEAN if before.backend == "postgres" else SPOKEN
    assert [json.loads(value) for value in _stored(before, table, column)] == [kept]


@pytest.mark.parametrize(
    ("stored", "after"),
    [
        (r'{"version":  2, "text": "a\u0000b"}', r'{"version":  2, "text": "ab"}'),
        (r'{"version": 2, "text": "\u0000\u0000"}', r'{"version": 2, "text": ""}'),
        (r'{"version": 2, "text": "a\\u0000b"}', r'{"version": 2, "text": "a\\u0000b"}'),
        (r'{"version": 2, "text": "a\\\u0000b"}', r'{"version": 2, "text": "a\\b"}'),
        (r'{"version": 2, "text": "a\\\\u0000b"}', r'{"version": 2, "text": "a\\\\u0000b"}'),
        (r'{"version": 2, "text": "\\u0000 \u0000\\u0000"}', r'{"version": 2, "text": "\\u0000 \\u0000"}'),
        (r'{"version": 2, "a\u0000b": [1.0, "\ud83d\ude00\u0000\n"]}', r'{"version": 2, "ab": [1.0, "\ud83d\ude00\n"]}'),
        (r'{"version": 2, "text": "\u00001"}', r'{"version": 2, "text": "1"}'),
    ],
)
def test_only_the_nul_goes_and_every_other_byte_stays(before, stored, after):
    if before.backend != "postgres":
        pytest.skip("SQLite opens such a document, so it is left alone")
    _keep(before, "telegram_outbox", payload={})
    before.run(lambda connection: connection.execute(sa.text("UPDATE telegram_outbox SET payload = CAST(:stored AS json)"), {"stored": stored}) and None)
    before.upgrade(REVISION)
    assert _stored(before, "telegram_outbox", "payload") == [after]
    assert _open(before, "telegram_outbox", "payload") == [2]


def test_only_affected_rows_are_written_and_a_second_run_writes_none(before):
    if before.backend != "postgres":
        pytest.skip("SQLite opens such a document, so it is left alone")
    for number, payload in enumerate((SPOKEN, TYPED, {"version": 2})):
        _keep(before, "telegram_outbox", id=f"{number:032d}", dedupe_key=f"reply:{number}", payload=payload, created_at=EARLIER)
    versions = "SELECT id, CAST(xmin AS text) FROM telegram_outbox ORDER BY id"
    first = before.execute(versions)
    before.upgrade(REVISION)
    second = before.execute(versions)
    assert [old == new for old, new in zip(first, second, strict=True)] == [False, True, True]
    assert json.loads(before.execute("SELECT CAST(payload AS text) FROM telegram_outbox ORDER BY id")[1][0]) == TYPED
    before.write("UPDATE alembic_version SET version_num = :previous", {"previous": PREVIOUS})
    before.upgrade(REVISION)
    assert before.execute(versions) == second


def test_the_upgrade_waits_for_nobody_who_reads_or_adds(before):
    """No table is locked: only the rows that are written are held until the upgrade ends."""
    if before.backend != "postgres":
        pytest.skip("SQLite opens such a document, so it is left alone")
    from importlib import import_module

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    _keep(before, "telegram_outbox", payload=SPOKEN)

    def held(connection):
        with Operations.context(MigrationContext.configure(connection)):
            import_module("deerflow.persistence.migrations.versions.0088_stored_nul").upgrade()
        return set(connection.scalars(sa.text("SELECT mode FROM pg_locks WHERE pid = pg_backend_pid() AND locktype = 'relation'")))

    assert before.run(held) <= {"AccessShareLock", "RowExclusiveLock"}


def test_downgrade_changes_nothing(before):
    _keep(before, "telegram_outbox", payload=SPOKEN)
    before.upgrade(REVISION)
    kept = before.contents()
    before.downgrade(PREVIOUS)
    after = before.contents()
    assert before.version() == [(PREVIOUS,)]
    assert {name: rows for name, rows in after.items() if name != "alembic_version"} == {name: rows for name, rows in kept.items() if name != "alembic_version"}
