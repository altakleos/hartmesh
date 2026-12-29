"""Two columns at their start and one empty table, and no way back while a name has changed."""

import pytest
from alembic import command
from test_migration_0059_synths import EARLIER
from test_migration_0059_synths import template as template
from test_migration_0100_memory_clearings import _add

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0100_memory_clearings"
REVISION = "0101_memory_numbers"
RECORD, PENDING, LEFT = "memory_clearings", "memory_clearings_pending", "instance_memory_names_left"


@pytest.fixture(scope="module")
def previous(template):
    database = template.copy()
    database.upgrade(PREVIOUS)
    database.write("INSERT INTO memory_clearings (user_id, agent_name, cleared_at) VALUES ('ann', '', CURRENT_TIMESTAMP)")
    database.write("INSERT INTO memory_clearings_pending (token, user_id, agent_name, started_at) VALUES ('t', 'ann', 'helper', CURRENT_TIMESTAMP)")
    return database


@pytest.fixture
def before(template, previous):
    return template.copy(previous)


def _shape(database):
    def read(connection):
        import sqlalchemy as sa

        inspector = sa.inspect(connection)
        return {
            table: (
                [(column["name"], str(column["type"]), column["nullable"], column["default"]) for column in inspector.get_columns(table)],
                sorted((index["name"], tuple(index["column_names"])) for index in inspector.get_indexes(table)),
                inspector.get_pk_constraint(table)["constrained_columns"],
            )
            for table in (RECORD, PENDING, LEFT)
        }

    return database.run(read)


def test_the_upgrade_adds_what_is_at_its_start_and_changes_nothing_else(before):
    earlier, record, pending = before.contents(), before.rows(RECORD), before.rows(PENDING)
    before.upgrade(REVISION)
    assert before.rows(RECORD) == [{**record[0], "number": 0}]
    assert before.rows(PENDING) == [{**pending[0], "renews": False}]
    assert before.rows(LEFT) == []
    others = {RECORD, PENDING, LEFT, "alembic_version"}
    after = before.contents()
    assert {table: rows for table, rows in after.items() if table not in others} == {table: rows for table, rows in earlier.items() if table not in others}

    shape = _shape(before)
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_shape(before), before.contents()) == (shape, after), "a second run changes nothing"


def test_a_fresh_database_has_the_same_shape(template, before):
    # Later revisions add to one of these tables.
    before.upgrade("head")
    fresh = template.blank()
    fresh.run(Base.metadata.create_all)
    assert _shape(fresh) == _shape(before)


def test_going_back_restores_everything_while_no_name_has_changed(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier


@pytest.mark.parametrize(
    "record",
    [
        lambda database: database.write("UPDATE memory_clearings SET number = 1"),
        _add(RECORD, user_id="ann", agent_name="helper", cleared_at=None, number=0),
        _add(LEFT, id="i", account_id="ann", instance_id="s", epoch=1),
    ],
    ids=["a new name", "an agent with a name", "a deleted instance's name"],
)
def test_going_back_is_refused_once_a_name_has_to_be_kept(before, record):
    before.upgrade(REVISION)
    record(before)
    contents = before.contents()
    with pytest.raises(RuntimeError, match="restore the copy made before the upgrade"):
        before.downgrade(PREVIOUS)
    assert before.version() == [(REVISION,)]
    assert before.contents() == contents


@pytest.mark.parametrize("agent", ["", "helper"])
def test_a_clearing_that_kept_the_name_is_no_reason_to_stay(before, agent):
    before.upgrade(REVISION)
    if agent:
        _add(RECORD, user_id="ann", agent_name=agent, cleared_at=EARLIER, number=0)(before)
    else:
        _add(RECORD, user_id="ben", agent_name="", cleared_at=None, number=0)(before)
    before.downgrade(PREVIOUS)
