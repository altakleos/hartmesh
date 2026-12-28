"""Three empty tables and one empty column, and no way back while something is recorded."""

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import EARLIER, Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0098_first_page_marks"
REVISION = "0100_memory_clearings"
TABLES = ("memory_clearings", "memory_clearings_pending", "agent_instance_memory_marks")
MEMORY = "agent_instance_memory"


@pytest.fixture(scope="module")
def previous(template):
    database = template.copy()
    database.upgrade(PREVIOUS)
    seed = Seed(database)
    seed.add("users", id="ann", email="ann@example.test", system_role="user")
    seed.add("storage_spaces", id="home", backing_handle="h", name="n", mode="native", status="active", generation=1, custody_kind="company")
    seed.add("agent_definition_revisions", revision="1", owner_id="ann", config={"name": "x"}, soul="")
    seed.add(
        "agent_instances",
        id="s",
        principal_id="agent:s",
        name="n",
        owner_id="ann",
        creator_id="ann",
        definition_revision="1",
        home_id="home",
        status="active",
        generation=1,
        creation_id="s",
        creation_request={},
        sharing="private",
        owner_set_how="created",
    )
    seed.add(MEMORY, instance_id="s", epoch=3, document={"facts": ["kept"]})
    seed.flush()
    return database


@pytest.fixture
def before(template, previous):
    return template.copy(previous)


def _layout(database):
    def read(connection):
        inspector = sa.inspect(connection)
        return {
            table: (
                [(column["name"], str(column["type"]), column["nullable"], column["default"]) for column in inspector.get_columns(table)],
                sorted((index["name"], tuple(index["column_names"]), bool(index["unique"])) for index in inspector.get_indexes(table)),
                inspector.get_pk_constraint(table)["constrained_columns"],
                sorted((tuple(key["constrained_columns"]), key["referred_table"]) for key in inspector.get_foreign_keys(table)),
                sorted(check["name"] for check in inspector.get_check_constraints(table)),
            )
            for table in (*TABLES, MEMORY)
        }

    return database.run(read)


def _others(contents):
    return {table: rows for table, rows in contents.items() if table not in (*TABLES, MEMORY, "alembic_version")}


def test_the_upgrade_adds_what_is_empty_and_changes_no_memory(before):
    earlier, memory = before.contents(), before.rows(MEMORY)
    before.upgrade(REVISION)
    assert [before.rows(table) for table in TABLES] == [[], [], []]
    assert before.rows(MEMORY) == [{**memory[0], "cleared_at": None}]
    assert _others(before.contents()) == _others(earlier)

    upgraded, after = _layout(before), before.contents()
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_layout(before), before.contents()) == (upgraded, after), "a second run changes nothing"


def test_a_fresh_database_has_the_same_shape(template, before):
    before.upgrade(REVISION)
    fresh = template.blank()
    fresh.run(Base.metadata.create_all)
    assert _layout(fresh) == _layout(before)


def test_going_back_restores_everything_while_nothing_is_recorded(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier
    before.upgrade(REVISION)
    assert before.rows(TABLES[0]) == []


def _add(table, **values):
    def add(database):
        seed = Seed(database)
        seed.add(table, **values)
        seed.flush()

    return add


def test_a_row_without_a_time_is_no_reason_to_stay(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    before.write("INSERT INTO memory_clearings (user_id, agent_name, cleared_at) VALUES ('ann', '', NULL)")
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier


def _cleared(database):
    database.write("UPDATE agent_instance_memory SET cleared_at = CURRENT_TIMESTAMP")


@pytest.mark.parametrize(
    "record",
    [
        _add("memory_clearings", user_id="ann", agent_name="", cleared_at=EARLIER),
        _add("memory_clearings_pending", token="t", user_id="ann", agent_name="", started_at=EARLIER),
        _add("agent_instance_memory_marks", instance_id="s", thread_id="t", mark=["id", "m"], handed_at=EARLIER),
        _cleared,
    ],
    ids=["a clearing", "a change under way", "a mark", "a synth's clearing"],
)
def test_going_back_is_refused_once_something_is_recorded(before, record):
    before.upgrade(REVISION)
    record(before)
    contents = before.contents()
    with pytest.raises(RuntimeError, match="restore the copy made before the upgrade"):
        before.downgrade(PREVIOUS)
    assert before.version() == [(REVISION,)]
    assert before.contents() == contents


def test_going_back_over_a_database_that_has_nothing_of_it_is_no_error(before):
    before.upgrade(REVISION)
    before.downgrade(PREVIOUS)
    command.stamp(before.config, REVISION)
    before.downgrade(PREVIOUS)
    assert before.version() == [(PREVIOUS,)]
