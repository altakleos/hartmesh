"""Connections of the release before belong to the company's own app after the upgrade.

The databases are built by Alembic at the preceding revision and filled through
their reflected tables, so the rows have the shape that release left.
"""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import EARLIER, Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0079_batch_item_backoff"
REVISION = "0080_provider_apps"
ADDED = {"service_connections": {"client_origin": "own", "private_account": None}, "service_sign_ins": {"client_origin": "own", "outcome_account": None}}
HASH = "a" * 64


@pytest.fixture
def before(template):
    """An installation in use at the release before: connections, a sign-in under way and a synth's switch."""
    database = template.copy()
    database.upgrade(PREVIOUS)
    seed = Seed(database)
    seed.add("connection_services", service_id="fern-mail", enabled=True, enabled_by="dora")
    seed.add("connection_clients", client_key="fennel", client_id="fennel-app", client_secret_enc="wrapped-secret", source="provided", redirect_uri="https://app.example.test/callback", set_by="dora", issued_hosts=["fennel.example.test"])
    signed_in = {"service_id": "fern-mail", "method": "sign-in", "client_id": "fennel-app", "refresh_token_enc": "wrapped-renewal", "issued_hosts": ["fennel.example.test"], "version": 4}
    seed.add("service_connections", id="of-ana", scope="personal", owner_user_id="ana", state="connected", **signed_in)
    seed.add("service_connections", id="of-the-company", scope="company", state="needs-reconnect", state_reason="renewal-refused", **signed_in)
    seed.add("service_connections", id="with-a-key", service_id="hazel-pay", scope="company", method="key", state="connected")
    seed.add("service_sign_ins", state_hash=HASH, user_id="ben", service_id="fern-mail", scope="personal", client_id="fennel-app")
    seed.add("agent_definition_revisions", revision="first", owner_id="ana", config={}, soul="")
    seed.add(
        "agent_instances",
        id="synth",
        principal_id="agent:synth",
        name="Helper",
        creator_id="ana",
        owner_id="ana",
        creation_id="synth",
        creation_request={},
        definition_revision="first",
        status="provisioning",
        sharing="private",
        generation=1,
        owner_set_how="created",
    )
    seed.add("synth_connection_grants", agent_instance_id="synth", connection_id="of-ana", user_id="ana", granted_at=EARLIER)
    seed.flush()
    return database


def _layout(database):
    def read(connection):
        inspector = sa.inspect(connection)
        return {
            table: (
                {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in inspector.get_columns(table)},
                sorted(check["name"] for check in inspector.get_check_constraints(table)),
                sorted((index["name"], index["unique"]) for index in inspector.get_indexes(table)),
                inspector.get_pk_constraint(table)["constrained_columns"],
            )
            for table in (*ADDED, "provider_apps")
        }

    return database.run(read)


def test_everything_in_place_reads_as_the_companys_own(before):
    earlier = {table: before.rows(table) for table in ("connection_clients", "connection_services", "service_connections", "service_sign_ins", "synth_connection_grants")}
    assert all(earlier.values())
    before.upgrade(REVISION)
    for table, rows in earlier.items():
        expected = [row | ADDED.get(table, {}) for row in rows]
        assert sorted(before.rows(table), key=str) == sorted(expected, key=str), table
    assert before.rows("provider_apps") == []
    # What holds for an app before anybody chose and before its service answered.
    seed = Seed(before)
    seed.add("provider_apps", app="fennel")
    seed.flush()
    [row] = before.rows("provider_apps")
    assert row == {"app": "fennel", "in_use": None, "in_use_by": None, "in_use_at": None, "private_allowed": False, "private_by": None, "private_at": None, "state": "open", "state_at": None}


def test_an_upgraded_database_has_the_shape_of_a_new_one_and_a_second_run_changes_nothing(before):
    before.upgrade(REVISION)
    upgraded, contents = _layout(before), before.contents()
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_layout(before), before.contents()) == (upgraded, contents)

    def renew(connection):
        for table in ("synth_connection_grants", "service_sign_ins", "service_connections", "provider_apps"):
            connection.execute(sa.text(f"DROP TABLE {table}"))
        Base.metadata.create_all(connection, tables=[Base.metadata.tables[table] for table in (*ADDED, "provider_apps")])

    before.run(renew)
    assert _layout(before) == upgraded


def test_going_back_restores_the_rows_while_nobody_used_the_providers_app(before):
    contents = before.contents()
    before.upgrade(REVISION)
    # The word of the sign-in service is heard again, so it does not stand in the way.
    before.write("INSERT INTO provider_apps (app, state) VALUES ('fennel', 'stopped')")
    before.downgrade(PREVIOUS)
    assert before.contents() == contents
    before.upgrade(REVISION)
    assert [row["client_origin"] for row in before.rows("service_connections")] == ["own"] * 3


def test_a_sign_in_of_the_release_before_ends_while_the_upgrade_waits(before):
    """That release locks the pending sign-in, then the connection, then writes the outcome."""
    if before.backend != "postgres":
        pytest.skip("SQLite has one writer at a time")
    holding, go_on = Event(), Event()

    def finish(connection):
        connection.execute(sa.text("SELECT 1 FROM service_sign_ins FOR UPDATE"))
        holding.set()
        assert go_on.wait(60)
        connection.execute(sa.text("UPDATE service_connections SET access_token_enc = 'fresh' WHERE id = 'of-ana'"))
        connection.execute(sa.text("UPDATE service_sign_ins SET outcome = 'reconnected'"))

    waiting = "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
    with ThreadPoolExecutor(2) as workers:
        finishing = workers.submit(before.run, finish)
        try:
            assert holding.wait(30)
            upgrading = workers.submit(before.upgrade, REVISION)
            pause = Event()
            while not upgrading.done() and before.execute(waiting) == [(0,)]:
                pause.wait(0.05)
        finally:
            go_on.set()
        finishing.result(timeout=30)
        upgrading.result(timeout=60)
    assert before.version() == [(REVISION,)]
    assert before.rows("service_connections", id="of-ana")[0]["access_token_enc"] == "fresh"
    assert before.rows("service_sign_ins")[0]["outcome"] == "reconnected"


@pytest.mark.parametrize(
    "use",
    [
        "UPDATE service_connections SET client_origin = 'provider' WHERE id = 'of-ana'",
        "UPDATE service_sign_ins SET client_origin = 'provider'",
        "INSERT INTO provider_apps (app, in_use, in_use_by) VALUES ('fennel', 'own', 'dora')",
        "INSERT INTO provider_apps (app, private_by) VALUES ('fennel', 'dora')",
    ],
    ids=["a connection", "a sign-in under way", "a choice of the app", "a decision on private accounts"],
)
def test_going_back_is_refused_once_the_providers_app_was_used(before, use):
    before.upgrade(REVISION)
    before.write(use)
    contents = before.contents()
    with pytest.raises(RuntimeError, match="Restore the copy made before the upgrade"):
        before.downgrade(PREVIOUS)
    assert before.version() == [(REVISION,)]
    assert before.contents() == contents
