"""The upgrade notes who had an answer before it, and adds what one-press connecting keeps."""

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.script import ScriptDirectory
from test_migration_0059_synths import EARLIER, Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import (
    bootstrap,
    models,  # noqa: F401 -- register the application schema
)
from deerflow.persistence.base import Base

# Found by name: the number and the parent are settled when the branches meet.
_FOUND = next(step for step in ScriptDirectory(str(bootstrap._MIGRATIONS_DIR)).walk_revisions() if step.revision.endswith("_first_page"))
REVISION, PREVIOUS = _FOUND.revision, _FOUND.down_revision
NEW = ("switches_on", "switch_seen_at")


@pytest.fixture(scope="module")
def previous(template):
    database = template.copy()
    database.upgrade(PREVIOUS)
    return database


@pytest.fixture
def before(template, previous):
    return template.copy(previous)


def _people(database):
    seed = Seed(database)
    for name in ("chose", "answered", "both", "new", "failed", "blank", "released"):
        released = {"released_at": EARLIER} if name == "released" else {}
        seed.add("users", id=name, email=f"{name}@example.test", system_role="user", **released)
    for name, value in (("chose", True), ("both", True), ("new", False), ("released", True)):
        seed.add("user_preferences", user_id=name, key="first_reply_completed", value=value)
    seed.add("user_preferences", user_id="new", key="locale", value="en-US")
    answer = {"operation_kind": "run", "status": "success", "first_human_message": "hi", "last_ai_message": "hello"}
    unfinished = {"failed": {"status": "error"}, "blank": {"last_ai_message": "  "}}
    for name in ("answered", "both", "failed", "blank", "gone-account"):
        seed.add("runs", run_id=f"run-{name}", thread_id=f"chat-{name}", user_id=name, **(answer | unfinished.get(name, {})))
    seed.flush()


def test_whoever_had_an_answer_is_marked_and_nobody_else(before):
    _people(before)
    started = datetime.now(UTC) - timedelta(seconds=5)

    before.upgrade(REVISION)

    marks = before.rows("first_page_rows", key="user_id")
    assert set(marks) == {"chose", "answered", "both"}
    for mark in marks.values():
        assert mark["key"] == "before"
        used = mark["used_at"]
        used = datetime.fromisoformat(used) if isinstance(used, str) else used
        assert started <= used.replace(tzinfo=used.tzinfo or UTC) <= datetime.now(UTC)
    assert before.execute("SELECT CAST(days AS TEXT) FROM first_page_rows") == [("[]",)] * 3

    # A second run marks nobody who has come since.
    command.stamp(before.config, PREVIOUS)
    before.write("UPDATE user_preferences SET value = :value WHERE user_id = 'new' AND key = 'first_reply_completed'", {"value": "true"})
    before.upgrade(REVISION)
    assert set(before.rows("first_page_rows", key="user_id")) == set(marks)


def _layout(database):
    def read(connection):
        inspector = sa.inspect(connection)
        columns = {table: {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in inspector.get_columns(table)} for table in ("first_page_rows", "service_sign_ins")}
        return columns, inspector.get_pk_constraint("first_page_rows")["constrained_columns"], inspector.get_foreign_keys("first_page_rows")

    return database.run(read)


def test_the_upgraded_shape_is_the_shape_of_a_new_database(before):
    before.upgrade(REVISION)
    upgraded = _layout(before)

    def renew(connection):
        connection.execute(sa.text("DROP TABLE first_page_rows"))
        connection.execute(sa.text("DROP TABLE service_sign_ins"))
        for name in ("first_page_rows", "service_sign_ins"):
            Base.metadata.tables[name].create(connection)

    before.run(renew)
    columns, *keys = _layout(before)
    assert keys == list(upgraded[1:])
    assert columns["first_page_rows"] == upgraded[0]["first_page_rows"]
    for name in NEW:
        assert columns["service_sign_ins"][name] == upgraded[0]["service_sign_ins"][name]


def test_going_back_restores_everything_while_only_the_marks_are_there(before):
    _people(before)
    earlier = before.contents()
    before.upgrade(REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier


def test_going_back_is_refused_once_somebody_has_rows_of_their_own(before):
    _people(before)
    before.upgrade(REVISION)
    seed = Seed(before)
    seed.add("first_page_rows", user_id="new", key="pack:garden", days=["2026-03-01"])
    seed.flush()
    contents = before.contents()

    with pytest.raises(RuntimeError, match="restore the copy"):
        before.downgrade(PREVIOUS)

    assert before.version() == [(REVISION,)] and before.contents() == contents
