"""One empty column: how a conversation from before began is not known."""

import pytest
from alembic import command
from test_migration_0059_synths import Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0101_memory_numbers"
REVISION = "0102_conversations_begun_alone"
TABLE = "agent_conversations"


@pytest.fixture(scope="module")
def previous(template):
    database = template.copy()
    seed = Seed(database)
    seed.person("ann")
    seed.add("agent_definition_revisions", revision="brief", owner_id="ann", config={"name": "brief"}, soul="Text")
    seed.synth("helper")
    seed.conversation("thread", "helper", "ann")
    seed.flush()
    database.upgrade(PREVIOUS)
    return database


@pytest.fixture
def before(template, previous):
    return template.copy(previous)


def _shape(database):
    def read(connection):
        import sqlalchemy as sa

        return [(column["name"], str(column["type"]), column["nullable"], column["default"]) for column in sa.inspect(connection).get_columns(TABLE)]

    return database.run(read)


def test_the_upgrade_adds_an_empty_column_and_changes_nothing_else(before):
    earlier, conversations = before.contents(), before.rows(TABLE)
    assert conversations
    before.upgrade(REVISION)
    assert before.rows(TABLE) == [{**row, "begun_alone": None} for row in conversations]
    after = before.contents()
    others = {TABLE, "alembic_version"}
    assert {table: rows for table, rows in after.items() if table not in others} == {table: rows for table, rows in earlier.items() if table not in others}

    shape = _shape(before)
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_shape(before), before.contents()) == (shape, after), "a second run changes nothing"


def test_a_fresh_database_has_the_same_column(template, before):
    before.upgrade("head")
    fresh = template.blank()
    fresh.run(Base.metadata.create_all)
    assert _shape(fresh)[-1] == _shape(before)[-1]
    assert _shape(before)[-1][0] == "begun_alone"


def test_going_back_drops_the_column_and_upgrading_again_knows_nothing(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    before.write("UPDATE agent_conversations SET begun_alone = true")
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier
    before.upgrade(REVISION)
    assert {row["begun_alone"] for row in before.rows(TABLE)} == {None}


def test_going_back_from_a_database_without_the_column_changes_nothing(before):
    earlier = before.contents()
    command.stamp(before.config, REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier
