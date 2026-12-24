"""Two empty tables, and no way back while one of them keeps something that has to return."""

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import EARLIER, Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0082_account_acts"
REVISION = "0083_held_while_off"
TABLES = ("held_connection_grants", "account_returned_work")
ISSUER = "https://id.example"


@pytest.fixture(scope="module")
def previous(template):
    database = template.copy()
    database.upgrade(PREVIOUS)
    return database


@pytest.fixture
def before(template, previous):
    return template.copy(previous)


def _add(database, table, **values):
    seed = Seed(database)
    seed.add(table, **values)
    seed.flush()


def _off_with_a_chat_app(database):
    """Off since the release before, whose record of chat apps and schedules the upgrade leaves as it is."""
    _add(database, "users", id="ana", email="ana@example.test", system_role="user", oauth_provider="sso", oauth_id="sub-ana", oauth_issuer=ISSUER)
    _add(database, "disabled_identities", issuer=ISSUER, subject="sub-ana", disabled_at=EARLIER)
    _add(database, "identity_holds", issuer=ISSUER, subject="sub-ana", kind="channel_binding", target_id="chat", user_id="ana", held_at=EARLIER)


def _layout(database):
    def read(connection):
        inspector = sa.inspect(connection)
        return {
            table: (
                {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in inspector.get_columns(table) if column["name"] != "choice"},  # Added later.
                sorted((index["name"], tuple(index["column_names"]), bool(index["unique"])) for index in inspector.get_indexes(table)),
                inspector.get_pk_constraint(table)["constrained_columns"],
                inspector.get_foreign_keys(table),
            )
            for table in TABLES
        }

    return database.run(read)


def test_the_tables_start_empty_and_have_the_shape_of_a_new_database(before):
    _off_with_a_chat_app(before)
    earlier = before.contents()
    before.upgrade(REVISION)
    assert [before.rows(table) for table in TABLES] == [[], []]
    after = before.contents()
    assert {table: rows for table, rows in after.items() if table not in (*TABLES, "alembic_version")} == {table: rows for table, rows in earlier.items() if table != "alembic_version"}

    upgraded = _layout(before)
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_layout(before), before.contents()) == (upgraded, after), "a second run changes nothing"

    def renew(connection):
        for table in TABLES:
            connection.execute(sa.text(f"DROP TABLE {table}"))
            Base.metadata.tables[table].create(connection)

    before.run(renew)
    assert _layout(before) == upgraded


def test_going_back_restores_everything_while_nothing_waits(before):
    _off_with_a_chat_app(before)
    earlier = before.contents()
    before.upgrade(REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier


@pytest.mark.parametrize("stored", ["a connection that waits", "something to be told"])
def test_going_back_is_refused_when_something_would_be_lost(before, stored):
    before.upgrade(REVISION)
    if stored == "a connection that waits":
        _add(before, "held_connection_grants", issuer=ISSUER, subject="sub-ana", account_id="ana", instance_id="synth", connection_id="mail", granted_at=EARLIER)
    else:
        _add(before, "account_returned_work", account_id="ana", act_id="act", items={"connections": 1})
    contents = before.contents()
    with pytest.raises(RuntimeError, match="Turn those accounts on"):
        before.downgrade(PREVIOUS)
    assert before.version() == [(REVISION,)]
    assert before.contents() == contents
