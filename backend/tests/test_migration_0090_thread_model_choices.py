"""One empty table, and no way back while it keeps a choice."""

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import EARLIER, Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0089_first_page"
REVISION = "0090_thread_model_choices"
TABLE = "thread_model_choices"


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


def _layout(database):
    def read(connection):
        inspector = sa.inspect(connection)
        return (
            {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in inspector.get_columns(TABLE)},
            sorted((index["name"], tuple(index["column_names"]), bool(index["unique"])) for index in inspector.get_indexes(TABLE)),
            inspector.get_pk_constraint(TABLE)["constrained_columns"],
            inspector.get_foreign_keys(TABLE),
        )

    return database.run(read)


def test_the_table_starts_empty_and_has_the_shape_of_a_new_database(before):
    _add(before, "users", id="ann", email="ann@example.test", system_role="user")
    earlier = before.contents()
    before.upgrade(REVISION)
    assert before.rows(TABLE) == []
    after = before.contents()
    assert {table: rows for table, rows in after.items() if table not in (TABLE, "alembic_version")} == {table: rows for table, rows in earlier.items() if table != "alembic_version"}

    upgraded = _layout(before)
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_layout(before), before.contents()) == (upgraded, after), "a second run changes nothing"

    def renew(connection):
        connection.execute(sa.text(f"DROP TABLE {TABLE}"))
        Base.metadata.tables[TABLE].create(connection)

    before.run(renew)
    assert _layout(before) == upgraded


@pytest.mark.parametrize("settled", [False, True], ids=["nothing", "a chat without a choice"])
def test_going_back_restores_everything_while_nobody_chose(before, settled):
    earlier = before.contents()
    before.upgrade(REVISION)
    if settled:
        _add(before, TABLE, thread_id="t", user_id="ann", changed_at=EARLIER)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier


@pytest.mark.parametrize("choice", [{"model_name": "large"}, {"mode": "ultra"}], ids=["a model", "a thinking time"])
def test_going_back_is_refused_once_somebody_chose(before, choice):
    before.upgrade(REVISION)
    _add(before, TABLE, thread_id="t", user_id="ann", changed_at=EARLIER, **choice)
    contents = before.contents()
    with pytest.raises(RuntimeError, match="restore the copy made before the upgrade"):
        before.downgrade(PREVIOUS)
    assert before.version() == [(REVISION,)]
    assert before.contents() == contents
