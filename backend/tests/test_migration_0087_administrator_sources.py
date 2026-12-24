"""The upgrade says of every administrator where the role comes from, and changes nobody's role or session."""

import pytest
import sqlalchemy as sa
from alembic import command
from support.account_installation import installation as installation
from test_migration_0059_synths import EARLIER, Seed
from test_migration_0059_synths import template as template

from app.gateway.auth import create_access_token
from deerflow.persistence import models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

RELEASE_135 = "0079_batch_item_backoff"
PREVIOUS = "0086_password_links"
REVISION = "0087_administrator_sources"
TABLE = "administrator_sources"
ISSUER = "https://id.example"
LOCAL = "urn:hartmesh:local-account"
IDS = {name: f"00000000-0000-4000-8000-00000000000{number}" for number, name in enumerate(("toni", "casey", "bo", "kim", "alex"))}


@pytest.fixture(scope="module")
def release_135(template):
    database = template.copy()
    database.upgrade(RELEASE_135)
    return database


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


def _account(database, name, *, way, role="admin", state="on", **values):
    company = {"oauth_provider": "sso", "oauth_id": f"sub-{name}", "oauth_issuer": ISSUER} if way == "company" else {"password_hash": "x"}
    _add(database, "users", **{"id": IDS[name], "email": f"{name}@example.com", "system_role": role, "token_version": 3, "released_at": EARLIER if state == "deleted" else None, **company, **values})
    if state != "on":
        _add(database, "disabled_identities", issuer=ISSUER if way == "company" else LOCAL, subject=f"sub-{name}" if way == "company" else IDS[name], disabled_at=EARLIER)


def _people(database, way):
    """Two administrators, one who is off, one who was deleted, and somebody who is none."""
    _account(database, "toni", way=way)
    _account(database, "casey", way=way)
    _account(database, "bo", way=way, state="off")
    _account(database, "kim", way=way, state="deleted")
    _account(database, "alex", way=way, role="user")


def _sources(database):
    return {row["account_id"]: (row["source"], row["by_kind"], row["by_id"], row["at"]) for row in database.rows(TABLE)}


@pytest.fixture(params=["passwords", "company"])
def way(request):
    return request.param


@pytest.fixture
def upgraded(template, release_135, way):
    database = template.copy(release_135)
    _people(database, way)
    database.earlier = database.rows("users", key="id")
    database.upgrade(REVISION)
    return database


def test_each_administrator_of_release_135_gets_a_source_and_nothing_else_changes(upgraded, way):
    source = "provider" if way == "company" else "start"
    assert _sources(upgraded) == {IDS[name]: (source, None, None, None) for name in ("toni", "casey", "bo")}, "who gave the role and when is not known"
    after = upgraded.rows("users", key="id")
    assert {name: {column: row[column] for column in upgraded.earlier[name]} for name, row in after.items()} == upgraded.earlier
    assert upgraded.rows("account_acts") == []


@pytest.fixture
def database_options(upgraded):
    if upgraded.backend == "sqlite":
        return {"backend": "sqlite", "url": f"sqlite+aiosqlite:///{upgraded.path}", "sqlite_dir": str(upgraded.path.parent)}
    return {"backend": "postgres", "url": upgraded.engine.url.render_as_string(hide_password=False)}


@pytest.mark.asyncio
async def test_a_session_from_before_the_upgrade_goes_on_with_the_same_role(installation):
    answers = {}
    for name, account in IDS.items():
        async with installation.browser() as browser:
            browser.cookies.set("access_token", create_access_token(account, token_version=3))
            answer = await browser.get("/api/v1/auth/me")
            answers[name] = answer.json()["system_role"] if answer.status_code == 200 else answer.status_code
    assert answers == {"toni": "admin", "casey": "admin", "bo": 401, "kim": 401, "alex": "user"}


@pytest.mark.parametrize(
    ("provider", "subject", "source"),
    [("sso", "sub-toni", "provider"), ("sso", None, "start"), (None, "sub-toni", "start"), ("", "", "start")],
)
def test_only_a_whole_company_identity_is_the_provider_s(before, provider, subject, source):
    """As the rest of the product tells the two kinds of accounts apart; a password beside it changes nothing."""
    _account(before, "toni", way="passwords", oauth_provider=provider, oauth_id=subject)
    before.upgrade(REVISION)
    assert _sources(before)[IDS["toni"]][0] == source


def _layout(database):
    def read(connection):
        inspector = sa.inspect(connection)
        return (
            {column["name"]: (str(column["type"]), column["nullable"], column["default"]) for column in inspector.get_columns(TABLE)},
            inspector.get_pk_constraint(TABLE)["constrained_columns"],
            inspector.get_indexes(TABLE),
            inspector.get_foreign_keys(TABLE),
        )

    return database.run(read)


def test_the_table_has_the_shape_of_a_new_one_and_a_second_run_changes_nothing(before):
    _people(before, "company")
    before.upgrade(REVISION)
    upgraded, contents = _layout(before), before.contents()
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert (_layout(before), before.contents()) == (upgraded, contents)

    def renew(connection):
        connection.execute(sa.text(f"DROP TABLE {TABLE}"))
        Base.metadata.tables[TABLE].create(connection)

    before.run(renew)
    assert _layout(before) == upgraded


def test_a_table_that_is_there_already_is_filled_too(before):
    """A database without a version gets its missing tables before the upgrades run."""
    _people(before, "passwords")
    before.run(lambda connection: Base.metadata.tables[TABLE].create(connection))
    before.upgrade(REVISION)
    assert set(_sources(before)) == {IDS["toni"], IDS["casey"], IDS["bo"]}


def test_going_back_restores_everything_the_upgrade_could_say_again(before):
    _people(before, "company")
    earlier = before.contents()
    before.upgrade(REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == earlier


def test_going_back_is_refused_once_an_administrator_was_made_here(before):
    _people(before, "company")
    before.upgrade(REVISION)
    _add(before, TABLE, account_id=IDS["alex"], source="here", by_kind="administrator", by_id=IDS["toni"], at=EARLIER)
    contents = before.contents()
    with pytest.raises(RuntimeError, match="Restore the copy made before the upgrade"):
        before.downgrade(PREVIOUS)
    assert (before.version(), before.contents()) == ([(REVISION,)], contents)
