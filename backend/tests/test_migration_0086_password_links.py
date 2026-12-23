"""One empty table, and no way back while it keeps anything."""

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy.exc import IntegrityError
from test_migration_0059_synths import EARLIER, Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base
from deerflow.persistence.user.password_link import PasswordLinkRow

PREVIOUS = "0085_account_work"
REVISION = "0086_password_links"
TABLE = "password_links"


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


def _person(database):
    _add(database, "users", id="ana", email="ana@example.test", system_role="user")


def _link(database, name, **values):
    row = {"kind": "new", "made_by_kind": "operator", "made_at": EARLIER, "last_day": EARLIER.date(), "ends_at": EARLIER, "session_version": 1}
    _add(database, TABLE, **{**row, "id": name, "account_id": "ana", "key_hash": name, **values})


def _layout(database):
    def read(connection):
        inspector = sa.inspect(connection)
        return (
            {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in inspector.get_columns(TABLE)},
            sorted((index["name"], tuple(index["column_names"]), bool(index["unique"]), str({key: str(value) for key, value in index.get("dialect_options", {}).items()})) for index in inspector.get_indexes(TABLE)),
            sorted((rule["name"], tuple(rule["column_names"])) for rule in inspector.get_unique_constraints(TABLE)),
            inspector.get_pk_constraint(TABLE)["constrained_columns"],
            inspector.get_foreign_keys(TABLE),
        )

    return database.run(read)


def test_the_table_starts_empty_and_has_the_shape_of_a_new_database(before):
    _person(before)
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


def test_the_database_itself_keeps_a_second_open_link_and_a_second_equal_hash_out(before):
    before.upgrade(REVISION)
    _link(before, "over", key_hash=None)
    _link(before, "over-too", key_hash=None)
    _link(before, "open")
    with pytest.raises(IntegrityError):
        _link(before, "second")
    with pytest.raises(IntegrityError):
        _link(before, "third", account_id="bo", key_hash="open")
    _link(before, "of-somebody-else", account_id="bo")
    assert {row[0] for row in before.run(lambda connection: connection.execute(sa.select(PasswordLinkRow.id)).all())} == {"over", "over-too", "open", "of-somebody-else"}


@pytest.mark.parametrize("reset", [False, True], ids=["nothing", "the operator's reset"])
def test_going_back_restores_everything_while_there_was_no_link(before, reset):
    """After a reset the person has a one-time password, which the release before knows too."""
    _person(before)
    earlier = before.contents()
    before.upgrade(REVISION)
    if reset:
        _link(before, "reset", kind="reset", key_hash=None)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier


@pytest.mark.parametrize("key_hash", ["open", None], ids=["one that is open", "one that is over"])
def test_going_back_is_refused_once_there_is_a_link(before, key_hash):
    before.upgrade(REVISION)
    _link(before, "link", key_hash=key_hash)
    contents = before.contents()
    with pytest.raises(RuntimeError, match="restore the copy made before the upgrade"):
        before.downgrade(PREVIOUS)
    assert before.version() == [(REVISION,)]
    assert before.contents() == contents
