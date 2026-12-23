"""The upgrade takes over that an administrator has existed, and says nothing about what it can't know."""

from datetime import timedelta

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import EARLIER, Seed
from test_migration_0059_synths import template as template

from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0081_slack_shared_app"
REVISION = "0082_account_acts"
TABLES = ("account_acts", "installation_facts")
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


def _administrator(database, state):
    """As the release before left them: a limit lowers the stored role."""
    provider = {} if state in ("on", "off", "deleted") else {"oauth_provider": "sso", "oauth_id": "sub-dora", "oauth_issuer": ISSUER + "/"}
    times = {"created_at": EARLIER, "released_at": EARLIER if state == "deleted" else None, "last_sign_in_at": EARLIER if provider else None}
    _add(database, "users", id="dora", email="dora@example.test", system_role="user" if state == "limited" else "admin", **times, **provider)
    if state in ("off", "deleted"):
        _add(database, "disabled_identities", issuer="urn:hartmesh:local-account", subject="dora", disabled_at=EARLIER)
    if state == "limited":
        _add(database, "role_limits", issuer=ISSUER, subject="sub-dora", role="user", limited_at=EARLIER)


@pytest.mark.parametrize("state", ["on", "off", "deleted", "limited", "of the company"])
def test_an_administrator_of_any_state_closes_the_first_set_up(before, state):
    _administrator(before, state)
    accounts = before.rows("users")
    before.upgrade(REVISION)
    (fact,) = before.rows("installation_facts")
    assert fact["name"] == "administrator_existed" and fact["at"] is not None
    assert before.rows("account_acts") == [], "what happened before is not known and is not said"
    after = before.rows("users")
    assert [(row.pop("sign_ins_recorded"), row.pop("released_name")) for row in after] == [(False, None)]
    assert after == accounts


@pytest.mark.parametrize("people", ["nobody", "ordinary people", "a limit for somebody who never came"])
def test_an_installation_without_an_administrator_stays_open(before, people):
    if people == "ordinary people":
        _add(before, "users", id="ana", email="ana@example.test", system_role="user")
        _add(before, "users", id="bo", email="bo@example.test", system_role="user", oauth_provider="sso", oauth_id="sub-bo", oauth_issuer=ISSUER)
    if people != "nobody":
        _add(before, "role_limits", issuer=ISSUER, subject="sub-nobody", role="user", limited_at=EARLIER)
    before.upgrade(REVISION)
    assert before.rows("installation_facts") == []


@pytest.mark.parametrize(
    ("issuer", "came", "closed"),
    [
        (ISSUER + "/", "before the limit", True),
        (None, "before the limit", True),
        (ISSUER, "under the limit", False),
        (None, "under the limit", False),
        ("https://another.example", "before the limit", False),
    ],
)
def test_a_limit_closes_the_first_set_up_only_where_it_may_have_taken_the_role(before, issuer, came, closed):
    """Whoever came under their limit was never an administrator, and somebody else's limit says nothing."""
    created, limited = (EARLIER, EARLIER + timedelta(days=1)) if came == "before the limit" else (EARLIER + timedelta(days=1), EARLIER)
    _add(before, "users", id="bo", email="bo@example.test", system_role="user", oauth_provider="sso", oauth_id="sub-bo", oauth_issuer=issuer, created_at=created)
    _add(before, "role_limits", issuer=ISSUER, subject="sub-bo", role="user", limited_at=limited)
    before.upgrade(REVISION)
    assert [fact["name"] for fact in before.rows("installation_facts")] == (["administrator_existed"] if closed else [])


def _layout(database):
    def read(connection):
        inspector = sa.inspect(connection)
        return {
            table: (
                {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in inspector.get_columns(table)},
                sorted((index["name"], tuple(index["column_names"]), bool(index["unique"])) for index in inspector.get_indexes(table)),
                inspector.get_pk_constraint(table)["constrained_columns"],
            )
            for table in (*TABLES, "users")
        }

    return database.run(read)


def test_an_upgraded_database_has_the_shape_of_a_new_one_and_a_second_run_changes_nothing(before):
    _administrator(before, "on")
    before.upgrade(REVISION)
    upgraded, contents = _layout(before), before.contents()
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_layout(before), before.contents()) == (upgraded, contents)

    def renew(connection):
        for table in TABLES:
            connection.execute(sa.text(f"DROP TABLE {table}"))
            made = Base.metadata.tables[table].to_metadata(sa.MetaData())
            if table == "account_acts":
                # A later migration adds it.
                made._columns.remove(made.c.changed)
            made.create(connection)
        users = Base.metadata.tables["users"].to_metadata(sa.MetaData(), name="users_made")
        users.indexes.clear()
        users.create(connection)

    before.run(renew)
    made = _layout(before)
    assert [made[table] for table in TABLES] == [upgraded[table] for table in TABLES]
    assert before.run(lambda connection: {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in sa.inspect(connection).get_columns("users_made")}) == upgraded["users"][0]


def test_a_gateway_of_the_release_before_can_go_on_writing(before):
    before.upgrade(REVISION)
    before.write("INSERT INTO users (id, email, system_role, created_at, needs_setup, token_version) VALUES ('ana', 'ana@example.test', 'user', CURRENT_TIMESTAMP, false, 0)")
    assert not before.rows("users", id="ana")[0]["sign_ins_recorded"], "unknown, never: not signed in yet"


@pytest.mark.parametrize("state", [None, "on", "off", "deleted", "limited"])
def test_going_back_restores_everything_while_nothing_new_is_known(before, state):
    if state:
        _administrator(before, state)
        _add(before, "user_preferences", user_id="dora", key="locale", value="en")
    earlier = before.contents()
    before.upgrade(REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier


@pytest.mark.parametrize("stored", ["an act", "a name kept", "an administrator nobody can see any more"])
def test_going_back_is_refused_when_something_would_be_forgotten(before, stored):
    before.upgrade(REVISION)
    if stored == "an act":
        _add(before, "account_acts", id="one", act="added", actor_kind="operator", at=EARLIER)
    elif stored == "a name kept":
        _add(before, "users", id="ana", email="ana@example.test", system_role="user", released_name="Ana")
    else:
        _add(before, "installation_facts", name="administrator_existed", at=EARLIER)
    contents = before.contents()
    with pytest.raises(RuntimeError, match="Restore the copy made before the upgrade"):
        before.downgrade(PREVIOUS)
    assert before.version() == [(REVISION,)]
    assert before.contents() == contents
