"""Every switch that is on at the upgrade stays as wide as it was, and there is no way back once somebody chose less."""

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import EARLIER, Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0090_agent_instance_jobs"
REVISION = "0091_connection_choice"
TABLES = ("synth_connection_grants", "held_connection_grants")


@pytest.fixture(scope="module")
def previous(template):
    """Ana's connection is on for one synth and off for another; Ben's waits while his account is off; the company has its own."""
    database = template.copy()
    database.upgrade(PREVIOUS)
    seed = Seed(database)
    seed.add("connection_services", service_id="fern-mail", enabled=True, enabled_by="dora")
    connected = {"service_id": "fern-mail", "method": "sign-in", "client_id": "fennel-app", "issued_hosts": ["fennel.example.test"], "state": "connected"}
    seed.add("service_connections", id="of-ana", scope="personal", owner_user_id="ana", **connected)
    seed.add("service_connections", id="of-ben", scope="personal", owner_user_id="ben", **connected)
    seed.add("service_connections", id="of-the-company", scope="company", **connected)
    seed.add("agent_definition_revisions", revision="first", owner_id="ana", config={}, soul="")
    for synth in ("one", "two"):
        seed.add(
            "agent_instances",
            id=synth,
            principal_id="agent:" + synth,
            name="Helper",
            creator_id="ana",
            owner_id="ana",
            creation_id=synth,
            creation_request={},
            definition_revision="first",
            status="provisioning",
            sharing="private",
            generation=1,
            owner_set_how="created",
        )
    seed.add("synth_connection_grants", agent_instance_id="one", connection_id="of-ana", user_id="ana", granted_at=EARLIER)
    seed.add("held_connection_grants", issuer="local", subject="ben", account_id="ben", instance_id="one", connection_id="of-ben", granted_at=EARLIER)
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
                {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in inspector.get_columns(table)},
                sorted((index["name"], tuple(index["column_names"])) for index in inspector.get_indexes(table)),
                sorted((key["constrained_columns"], key["referred_table"], key["options"].get("ondelete")) for key in inspector.get_foreign_keys(table)),
            )
            for table in TABLES
        }

    return database.run(read)


def test_every_switch_that_is_on_or_waits_stays_as_wide_as_it_was(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    after = before.contents()
    for table in TABLES:
        assert after[table] and [row["choice"] for row in before.rows(table)] == ["with"]
    assert {table: rows for table, rows in after.items() if table not in (*TABLES, "alembic_version")} == {table: rows for table, rows in earlier.items() if table not in (*TABLES, "alembic_version")}


def test_the_columns_have_the_shape_of_a_new_database_and_a_second_run_opens_nothing(before):
    before.upgrade(REVISION)

    def later(connection):
        connection.execute(sa.text("UPDATE synth_connection_grants SET choice = 'without'"))
        connection.execute(sa.text("UPDATE held_connection_grants SET choice = NULL"))

    before.run(later)
    upgraded, contents = _layout(before), before.contents()
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_layout(before), before.contents()) == (upgraded, contents)

    def renew(connection):
        for table in TABLES:
            connection.execute(sa.text(f"DROP TABLE {table}"))
            Base.metadata.tables[table].create(connection)

    before.run(renew)
    assert _layout(before) == upgraded


def test_going_back_restores_everything_while_nobody_chose_less(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize("choice", ["without", None])
def test_going_back_is_refused_while_a_switch_gives_less_than_everything(before, table, choice):
    before.upgrade(REVISION)
    before.run(lambda connection: connection.execute(sa.text(f"UPDATE {table} SET choice = :choice"), {"choice": choice}))
    contents = before.contents()
    with pytest.raises(RuntimeError, match="restore the copy made before the upgrade"):
        before.downgrade(PREVIOUS)
    assert before.version() == [(REVISION,)] and before.contents() == contents
