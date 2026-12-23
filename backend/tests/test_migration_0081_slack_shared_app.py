"""The table for a provider's Slack tokens that are not in use, added to an installation that has Slack."""

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import EARLIER, Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0080_provider_apps"
REVISION = "0081_slack_shared_app"
TABLE = "channel_app_tokens"
TOKEN = dict(id="one", provider="slack", purpose="asked", team_id="T1", token_enc="wrapped", created_at=EARLIER, expires_at=EARLIER)


@pytest.fixture
def before(template):
    """A company with its own Slack app, somebody's account and a word of the sign-in service."""
    database = template.copy()
    database.upgrade(PREVIOUS)
    seed = Seed(database)
    seed.add("channel_runtime_configs", provider="slack", config_ciphertext="wrapped", disconnected=False, version=3, updated_at=12.5)
    seed.add("channel_switches", provider="slack", switched_on=False, actor="dora", changed_at=EARLIER)
    seed.add("channel_connections", id="of-ana", owner_user_id="ana", provider="slack", status="connected", external_account_id="U1", workspace_id="T1", scopes_json=[], capabilities_json={}, metadata_json={})
    seed.add("provider_apps", app="slack", state="stopped", state_at=EARLIER)
    # A choice for signing in to a service of the same name says nothing about the chat app.
    seed.add("provider_apps", app="fennel", in_use="own", in_use_by="dora", in_use_at=EARLIER)
    seed.flush()
    return database


def _add(database, table, **values):
    seed = Seed(database)
    seed.add(table, **values)
    seed.flush()


def _layout(database):
    def read(connection):
        inspector = sa.inspect(connection)
        columns = {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in inspector.get_columns(TABLE)}
        return columns, sorted(check["name"] for check in inspector.get_check_constraints(TABLE)), inspector.get_pk_constraint(TABLE)["constrained_columns"]

    return database.run(read)


def test_the_upgrade_adds_an_empty_table_and_changes_nothing_else(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    later = before.contents()
    assert later.pop(TABLE) == []
    assert later.pop("alembic_version") != earlier.pop("alembic_version")
    assert later == earlier


def test_an_upgraded_database_has_the_shape_of_a_new_one_and_a_second_run_changes_nothing(before):
    before.upgrade(REVISION)
    _add(before, TABLE, **TOKEN)
    upgraded, contents = _layout(before), before.contents()
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_layout(before), before.contents()) == (upgraded, contents)

    def renew(connection):
        connection.execute(sa.text(f"DROP TABLE {TABLE}"))
        Base.metadata.tables[TABLE].create(connection)

    before.run(renew)
    assert _layout(before) == upgraded


def test_a_token_is_kept_for_one_of_the_two_purposes_only(before):
    before.upgrade(REVISION)
    _add(before, TABLE, **TOKEN)
    _add(before, TABLE, **TOKEN | {"id": "two", "purpose": "leaving"})
    with pytest.raises(sa.exc.IntegrityError):
        _add(before, TABLE, **TOKEN | {"id": "three", "purpose": "used"})


def test_going_back_restores_everything_while_nothing_is_stored(before):
    earlier = before.contents()
    before.upgrade(REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier


@pytest.mark.parametrize(
    ("table", "values"),
    [
        (TABLE, TOKEN),
        (TABLE, TOKEN | {"purpose": "leaving"}),
        ("provider_apps", {"app": "chat:slack", "in_use": "provider", "in_use_by": "dora", "in_use_at": EARLIER}),
        ("provider_apps", {"app": "chat:slack", "in_use": "own", "in_use_by": "dora", "in_use_at": EARLIER}),
    ],
    ids=["a question is open", "a token to give back", "the provider's app was chosen", "the own app was chosen again"],
)
def test_going_back_is_refused_when_something_is_stored(before, table, values):
    before.upgrade(REVISION)
    _add(before, table, **values)
    contents = before.contents()
    with pytest.raises(RuntimeError, match="Restore the copy made before the upgrade"):
        before.downgrade(PREVIOUS)
    assert before.version() == [(REVISION,)]
    assert before.contents() == contents
