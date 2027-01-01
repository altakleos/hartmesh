"""The company's connections stay as wide as they were, and there is no way back once an administrator chose less."""

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0091_connection_choice"
REVISION = "0092_company_choice"
TABLE = "service_connections"


@pytest.fixture(scope="module")
def previous(template):
    """Two connections of the company's, one of them needing a new sign-in, and Ana's own."""
    database = template.copy()
    database.upgrade(PREVIOUS)
    seed = Seed(database)
    connected = {"method": "sign-in", "client_id": "fennel-app", "issued_hosts": ["fennel.example.test"], "state": "connected"}
    seed.add(TABLE, id="of-ana", service_id="fern-mail", scope="personal", owner_user_id="ana", **connected)
    seed.add(TABLE, id="of-the-company", service_id="fern-mail", scope="company", **connected)
    seed.add(TABLE, id="to-reconnect", service_id="moss-crm", scope="company", **{**connected, "state": "needs-reconnect", "state_reason": "token-refused"})
    seed.flush()
    return database


@pytest.fixture
def before(template, previous):
    return template.copy(previous)


def _layout(database):
    def read(connection):
        inspector = sa.inspect(connection)
        return (
            {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in inspector.get_columns(TABLE)},
            sorted((index["name"], tuple(index["column_names"]), index["unique"]) for index in inspector.get_indexes(TABLE)),
            sorted(check["name"] for check in inspector.get_check_constraints(TABLE)),
        )

    return database.run(read)


def _choices(database):
    return {row["id"]: row["choice"] for row in database.rows(TABLE)}


def test_the_companys_connections_stay_as_wide_as_they_were_and_a_persons_have_no_choice_here(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    assert _choices(before) == {"of-ana": None, "of-the-company": "with", "to-reconnect": "with"}
    after = before.contents()
    kept = [table for table in earlier if table not in (TABLE, "alembic_version")]
    assert {table: after[table] for table in kept} == {table: earlier[table] for table in kept}


def test_the_column_has_the_shape_of_a_new_database_and_a_second_run_opens_nothing(before):
    before.upgrade(REVISION)

    def later(connection):
        connection.execute(sa.text("UPDATE service_connections SET choice = 'without' WHERE id = 'of-the-company'"))
        connection.execute(sa.text("UPDATE service_connections SET choice = NULL WHERE id = 'to-reconnect'"))

    before.run(later)
    upgraded, contents = _layout(before), before.contents()
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_layout(before), before.contents()) == (upgraded, contents)
    # The live ORM includes columns added after this revision.
    before.upgrade("head")
    upgraded = _layout(before)

    def renew(connection):
        connection.execute(sa.text(f"DROP TABLE {TABLE}" + (" CASCADE" if connection.dialect.name == "postgresql" else "")))
        Base.metadata.tables[TABLE].create(connection)

    before.run(renew)
    assert _layout(before) == upgraded


def test_going_back_restores_everything_while_no_administrator_chose_less(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier


@pytest.mark.parametrize("choice", ["without", None, "Without"])
def test_going_back_is_refused_while_a_company_connection_gives_less_than_everything(before, choice):
    before.upgrade(REVISION)
    before.run(lambda connection: connection.execute(sa.text("UPDATE service_connections SET choice = :choice WHERE id = 'to-reconnect'"), {"choice": choice}))
    contents = before.contents()
    with pytest.raises(RuntimeError, match="restore the copy made before the upgrade"):
        before.downgrade(PREVIOUS)
    assert before.version() == [(REVISION,)] and before.contents() == contents
