"""Two empty tables and a state for each memory, and no way back while something is stored in them."""

import threading

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import EARLIER, Seed, operator_lines
from test_migration_0059_synths import template as template
from test_migration_0100_memory_clearings import _add

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0103_where_conversations_begin"
REVISION = "0104_memory_items"
ITEMS, MARKS, PERSON, SYNTH = "memory_items", "person_memory_marks", "memory_clearings", "agent_instance_memory"
AT_START = {"revision": 0, "changed_at": None, "deleted_at": None, "deleted_said_at": None, "dropped": None}
OF_A_PERSON = {**AT_START, "one_cleared_at": None, "main_cleared_at": None, "files": ""}
ITEM = {"id": "i", "text": "Likes tea", "same": "s", "category": "context", "confidence": 0.5, "revision": 1, "made_at": EARLIER, "used_at": EARLIER, "data": {}}


@pytest.fixture(scope="module")
def previous(template):
    database = template.copy()
    seed = Seed(database)
    seed.person("ann")
    seed.add("agent_definition_revisions", revision="brief", owner_id="ann", config={"name": "brief"}, soul="Text")
    seed.synth("helper")
    seed.add(SYNTH, instance_id="helper", epoch=3, document={"revision": 4, "facts": []})
    seed.flush()
    database.upgrade(PREVIOUS)
    _add(PERSON, user_id="ann", agent_name="", cleared_at=EARLIER, number=2)(database)
    return database


@pytest.fixture
def before(template, previous):
    return template.copy(previous)


def _shape(database):
    def read(connection):
        inspector = sa.inspect(connection)
        return {
            table: (
                sorted((column["name"], str(column["type"]), column["nullable"], str(column["default"])) for column in inspector.get_columns(table)),
                sorted((index["name"], tuple(index["column_names"]), bool(index["unique"])) for index in inspector.get_indexes(table)),
                inspector.get_pk_constraint(table)["constrained_columns"],
            )
            for table in (ITEMS, MARKS, PERSON, SYNTH)
        }

    return database.run(read)


def test_the_upgrade_adds_what_is_at_its_start_and_changes_nothing_else(before):
    earlier, person, synth = before.contents(), before.rows(PERSON), before.rows(SYNTH)
    before.upgrade(REVISION)
    assert before.rows(PERSON) == [{**person[0], **OF_A_PERSON}]
    assert before.rows(SYNTH) == [{**synth[0], **AT_START}]
    assert (before.rows(ITEMS), before.rows(MARKS)) == ([], [])
    after, others = before.contents(), {ITEMS, MARKS, PERSON, SYNTH, "alembic_version"}
    assert {table: rows for table, rows in after.items() if table not in others} == {table: rows for table, rows in earlier.items() if table not in others}

    shape = _shape(before)
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_shape(before), before.contents()) == (shape, after), "a second run changes nothing"


def test_a_fresh_database_has_the_same_shape(template, before):
    before.upgrade(REVISION)
    fresh = template.blank()
    fresh.run(Base.metadata.create_all)
    assert _shape(fresh) == _shape(before)


def test_going_back_restores_everything_while_nothing_is_stored(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    # A memory that is empty again, whatever its number of changes.
    before.write(f"UPDATE {SYNTH} SET revision = 7, changed_at = CURRENT_TIMESTAMP")
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier


#: What removing an account asks for in the release before, in the orders it does.
BOTH_WAYS = [(f"SELECT 1 FROM {one} LIMIT 1", f"SELECT 1 FROM {other} FOR UPDATE") for one, other in ((SYNTH, PERSON), (PERSON, SYNTH))]


@pytest.mark.parametrize("way", ["upgrade", "downgrade"])
@pytest.mark.parametrize("asked", BOTH_WAYS, ids=["synths first", "people first"])
def test_the_removal_of_an_account_under_way_and_the_upgrade_both_finish(before, way, asked):
    if before.backend != "postgres":
        pytest.skip("SQLite lets one connection write at a time")
    if way == "downgrade":
        before.upgrade(REVISION)
    going = []

    def remove(connection):
        connection.execute(sa.text("SET LOCAL lock_timeout = '10s'"))
        connection.execute(sa.text(asked[0]))
        going.append(Going(lambda: before.upgrade(REVISION) if way == "upgrade" else before.downgrade(PREVIOUS)))
        going[0].has_to_wait(connection, lines)
        connection.execute(sa.text(asked[1]))

    with operator_lines() as lines:
        before.run(remove)
        assert going[0].ends() is None
    assert before.version() == [(REVISION if way == "upgrade" else PREVIOUS,)]


def test_going_back_waits_for_an_item_that_is_being_stored(before):
    if before.backend != "postgres":
        pytest.skip("SQLite lets one connection write at a time")
    before.upgrade(REVISION)
    going = []

    def store(connection):
        items = sa.Table(ITEMS, sa.MetaData(), autoload_with=connection)
        connection.execute(items.insert().values(instance_id="", user_id="ann", agent_name="", **ITEM))
        going.append(Going(lambda: before.downgrade(PREVIOUS)))
        going[0].has_to_wait(connection, lines)

    with operator_lines() as lines:
        before.run(store)
        assert "restore the copy" in str(going[0].ends())
    assert before.version() == [(REVISION,)] and len(before.rows(ITEMS)) == 1


class Going:
    """An upgrade or its way back, in a thread of its own."""

    def __init__(self, work):
        self.error = None

        def body():
            try:
                work()
            except Exception as error:
                self.error = error

        self.thread = threading.Thread(target=body)
        self.thread.start()

    def has_to_wait(self, connection, lines, *, or_ends=False):
        waits = sa.text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()")
        for _ in range(600):
            connection.execute(sa.text("SELECT pg_stat_clear_snapshot()"))
            if any("waiting" in line for line in lines) or connection.scalar(waits):
                return
            if or_ends and not self.thread.is_alive():
                return
            assert self.thread.is_alive(), f"It waited for nothing: {self.error}"
            self.thread.join(0.05)
        raise AssertionError("It neither waited nor ended")

    def ends(self):
        self.thread.join(60)
        assert not self.thread.is_alive()
        return self.error


@pytest.mark.parametrize(
    "record",
    [
        _add(ITEMS, instance_id="", user_id="ann", agent_name="", **ITEM),
        _add(ITEMS, instance_id="helper", user_id="", agent_name="", **ITEM),
        _add(MARKS, user_id="ann", agent_name="", thread_id="t", mark=["id", "m"], handed_at=EARLIER),
        *(lambda database, change=change: database.write(change) for change in (f"UPDATE {SYNTH} SET deleted_at = CURRENT_TIMESTAMP", f"UPDATE {SYNTH} SET deleted_said_at = CURRENT_TIMESTAMP", f"UPDATE {SYNTH} SET dropped = '[]'")),
        *(
            lambda database, change=change: database.write(f"UPDATE {PERSON} SET {change}")
            for change in ("deleted_at = CURRENT_TIMESTAMP", "deleted_said_at = CURRENT_TIMESTAMP", "one_cleared_at = CURRENT_TIMESTAMP", "main_cleared_at = CURRENT_TIMESTAMP", "dropped = '[]'", "files = 'moved'")
        ),
    ],
)
def test_going_back_is_refused_while_something_would_be_lost(before, record):
    before.upgrade(REVISION)
    record(before)
    contents = before.contents()
    with pytest.raises(RuntimeError, match="restore the copy made before the upgrade"):
        before.downgrade(PREVIOUS)
    assert before.version() == [(REVISION,)]
    assert before.contents() == contents
