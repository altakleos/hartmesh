"""A real installation's accounts on SQLite and PostgreSQL, with the Gateway's own routes in front.

The schema is made once per module and copied for each test. Import
``account_databases`` and ``installation`` into the test module.
"""

import asyncio
import os
import shutil
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from support.postgres import asyncpg_test_url

PASSWORD = "Str0ng!Pass99"
ISSUER = "https://id.example/realms/one"


@pytest.fixture(scope="module", params=["sqlite", "postgres"])
def account_databases(request, tmp_path_factory):
    from deerflow.persistence.engine import close_engine, init_engine

    directory, names = tmp_path_factory.mktemp("accounts"), []

    def make(**options):
        async def body():
            await init_engine(request.param, **options)
            await close_engine()

        asyncio.run(body())

    if request.param == "sqlite":
        source = directory / "source.db"
        make(url=f"sqlite+aiosqlite:///{source}", sqlite_dir=str(directory))

        def copy():
            path = directory / f"{uuid.uuid4().hex}.db"
            shutil.copyfile(source, path)
            return {"backend": "sqlite", "url": f"sqlite+aiosqlite:///{path}", "sqlite_dir": str(directory)}

        yield copy
        return

    if not os.environ.get("TEST_POSTGRES_URI"):
        pytest.skip("requires TEST_POSTGRES_URI")
    url = sa.engine.make_url(asyncpg_test_url(os.environ["TEST_POSTGRES_URI"]))

    def administer(statement):
        async def body():
            engine = create_async_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
            async with engine.connect() as connection:
                await connection.execute(sa.text(statement))

        asyncio.run(body())

    def create(template=None):
        names.append("accounts_" + uuid.uuid4().hex)
        administer(f'CREATE DATABASE "{names[-1]}"' + (f' TEMPLATE "{template}"' if template else ""))
        return {"backend": "postgres", "url": url.set(database=names[-1]).render_as_string(hide_password=False)}

    try:
        options = create()
        source = names[0]
        make(url=options["url"])
        yield lambda: create(source)
    finally:
        for name in names:
            administer(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def database_options(account_databases):
    return account_databases()


@pytest_asyncio.fixture
async def installation(database_options, monkeypatch):
    from app.gateway import deps
    from app.gateway.app import create_app
    from app.gateway.auth.config import AuthConfig, set_auth_config
    from app.gateway.auth.local_provider import LocalAuthProvider
    from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
    from app.gateway.routers import auth
    from deerflow.persistence.engine import close_engine, get_engine, get_session_factory, init_engine

    set_auth_config(AuthConfig(jwt_secret="test-secret-key-account-installation-32"))
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "")
    options = dict(database_options)
    await init_engine(options.pop("backend"), **options)
    users = SQLiteUserRepository(get_session_factory())
    provider = LocalAuthProvider(users)
    monkeypatch.setattr(deps, "_cached_repo", users)
    monkeypatch.setattr(deps, "_cached_local_provider", provider)
    for memory in (auth._SETUP_STATUS_CACHE, auth._SETUP_STATUS_INFLIGHT):
        memory.clear()
    app = create_app()

    def browser():
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://installation.test")

    async def rows(table):
        reflected = sa.Table(table, sa.MetaData())
        async with get_engine().connect() as connection:
            await connection.run_sync(lambda sync: reflected.metadata.reflect(sync, only=[table], extend_existing=True))
            return [dict(row._mapping) for row in await connection.execute(sa.select(reflected.metadata.tables[table]))]

    async def write(statement, **values):
        async with get_engine().begin() as connection:
            await connection.execute(sa.text(statement), values)

    @contextmanager
    def failing(*parts):
        """The database refuses every statement that holds all of these words. As in life, the error says what was to be stored."""
        met = []

        def refuse(_connection, _cursor, statement, parameters, *_rest):
            if all(part in statement for part in parts):
                met.append(statement)
                raise OperationalError(statement, parameters, Exception("the disk is full"))

        event.listen(get_engine().sync_engine, "before_cursor_execute", refuse)
        try:
            yield met
        finally:
            event.remove(get_engine().sync_engine, "before_cursor_execute", refuse)

    try:
        yield SimpleNamespace(users=users, provider=provider, sf=get_session_factory(), engine=get_engine(), app=app, browser=browser, rows=rows, write=write, failing=failing)
    finally:
        await close_engine()


@contextmanager
def unasked():
    """Stores work as a Gateway of a release before does, which never asked whether the account is on."""

    async def on(*_args):
        return True

    with (
        patch("deerflow.persistence.run.sql.hold_account", on),
        patch("deerflow.persistence.subagent_batches.sql.hold_account", on),
        patch("deerflow.persistence.subagent_batches.sql.account_stays_on", on),
        patch("deerflow.persistence.mcp_tasks.sql.account_stays_on", on),
        patch("deerflow.persistence.scheduled_tasks.sql.account_stays_on", on),
        patch("deerflow.persistence.scheduled_task_runs.sql.account_stays_on", on),
    ):
        yield


async def sign_in(browser, email, password=PASSWORD):
    return await browser.post("/api/v1/auth/login/local", data={"username": email, "password": password})


async def set_up(browser, email="owner@example.com"):
    return await browser.post("/api/v1/auth/initialize", json={"email": email, "password": PASSWORD})


@pytest.fixture
def patient_doors(monkeypatch):
    """A sign-in gives up on a lock after about a second and its route answers for that (test_sign_in_not_recorded.py).

    The cases that use this ask who wins and whether two wait for each other in
    a circle, so here a sign-in waits as long as every other change: how long
    somebody else holds the lock is neither.
    """
    from app.gateway.auth.repositories.sqlite import SQLiteUserRepository

    monkeypatch.setattr(SQLiteUserRepository, "_impatient_session", lambda users, wait_ms=None: users._sf())
