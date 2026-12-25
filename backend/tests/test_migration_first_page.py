"""The table for the new chat's rows and the columns for one-press connecting."""

import pytest
import sqlalchemy as sa
from alembic.script import ScriptDirectory
from test_migration_0059_synths import Seed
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
    for name in ("answered", "new"):
        seed.add("users", id=name, email=f"{name}@example.test", system_role="user")
    seed.add("user_preferences", user_id="answered", key="first_reply_completed", value=True)
    seed.add("runs", run_id="run-1", thread_id="chat-1", user_id="answered", operation_kind="run", status="success", first_human_message="hi", last_ai_message="hello")
    seed.flush()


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


def test_nothing_is_written_and_going_back_restores_everything(before):
    _people(before)
    earlier = before.contents()
    before.upgrade(REVISION)
    assert before.rows("first_page_rows", key="user_id") == {}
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
