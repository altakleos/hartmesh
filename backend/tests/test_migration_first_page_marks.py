"""Opening the first page marks the accounts that already had an answer, and no others."""

from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from test_migration_0059_synths import EARLIER, Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import (
    bootstrap,
    models,  # noqa: F401 -- register the application schema
)

# Found by name: the number and the parent are settled when the branches meet.
_FOUND = next(step for step in ScriptDirectory(str(bootstrap._MIGRATIONS_DIR)).walk_revisions() if step.revision.endswith("_first_page_marks"))
REVISION, PREVIOUS = _FOUND.revision, _FOUND.down_revision


@pytest.fixture(scope="module")
def previous(template):
    database = template.copy()
    database.upgrade(PREVIOUS)
    return database


@pytest.fixture
def before(template, previous):
    database = template.copy(previous)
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
    return database


def test_whoever_had_an_answer_is_marked_and_nobody_else(before):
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


def test_a_second_run_marks_nobody_who_has_come_since(before):
    before.upgrade(REVISION)
    marks = set(before.rows("first_page_rows", key="user_id"))
    command.stamp(before.config, PREVIOUS)
    before.write("UPDATE user_preferences SET value = :value WHERE user_id = 'new' AND key = 'first_reply_completed'", {"value": "true"})
    before.upgrade(REVISION)
    assert set(before.rows("first_page_rows", key="user_id")) == marks


def test_going_back_takes_the_marks_and_leaves_what_people_did(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier

    before.upgrade(REVISION)
    seed = Seed(before)
    seed.add("first_page_rows", user_id="new", key="pack:garden", days=["2026-03-01"])
    seed.flush()
    before.downgrade(PREVIOUS)
    assert set(before.rows("first_page_rows", key="user_id")) == {"new"}
