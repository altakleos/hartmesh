"""The whole Gateway with its own start and end, on a database of its own.

The app of ``account_installation`` has no lifespan, so what the Gateway only sets
up while it starts is missing there. This one is slower and leaves nothing out but
the model, which always gives the same answer.
"""

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import ClassVar

import pytest
import sqlalchemy as sa
from _agent_e2e_helpers import FakeToolCallingModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

ANSWER = "It is noted."
PASSWORD = "very-strong-password-123"


class AnsweringModel(FakeToolCallingModel):
    """Gives one answer, however often it is asked, or fails with the error put in ``says``."""

    says: ClassVar[str | Exception] = ANSWER

    def __init__(self, **options):
        super().__init__(responses=[AIMessage(content="")])

    def _generate(self, *args, **options):
        if isinstance(self.says, Exception):
            raise self.says
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self.says))])


@contextmanager
def _database(kind: str, home: Path):
    if kind == "sqlite":
        yield f"  backend: sqlite\n  sqlite_dir: {home / 'db'}"
        return
    uri = os.environ.get("TEST_POSTGRES_URI")
    if not uri:
        pytest.skip("requires TEST_POSTGRES_URI")
    name = "gateway_" + uuid.uuid4().hex
    admin = sa.create_engine(sa.engine.make_url(uri).set(drivername="postgresql+psycopg"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(sa.text(f'CREATE DATABASE "{name}"'))
        yield f"  backend: postgres\n  postgres_url: {sa.engine.make_url(uri).set(database=name).render_as_string(hide_password=False)}"
    finally:
        with admin.connect() as connection:
            connection.execute(sa.text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def _started():
    from starlette.testclient import TestClient

    from app.gateway.app import create_app

    return TestClient(create_app(), raise_server_exceptions=False)


@contextmanager
def started_again(browser):
    """The same person at the Gateway after a restart. The first one has to be left alone from now on."""
    cookies, headers = dict(browser.cookies), {"X-CSRF-Token": browser.headers["X-CSRF-Token"]}
    browser.__exit__(None, None, None)
    with _started() as again:
        again.cookies.update(cookies)
        again.headers.update(headers)
        yield again


def _without_waiting_for_the_disk(monkeypatch):
    """A test's SQLite need not survive a power cut, and on a busy machine the wait for one is most of the time."""
    really = sqlite3.connect

    def connect(*args, **options):
        connection = really(*args, **options)
        connection.execute("PRAGMA synchronous=OFF").close()
        return connection

    monkeypatch.setattr(sqlite3, "connect", connect)


@contextmanager
def installed(kind, tmp_path, monkeypatch, settings=""):
    """Everything a Gateway starts from, with these ``settings`` more in its configuration. Gives the file of that."""
    from app.gateway import deps
    from app.gateway.auth import config as auth_config
    from deerflow.agents.memory import manager
    from deerflow.config import app_config, paths
    from deerflow.persistence import engine

    _without_waiting_for_the_disk(monkeypatch)
    home = tmp_path / "home"
    (home / "skills" / "public").mkdir(parents=True)
    (home / "skills" / "custom").mkdir()
    extensions = home / "extensions_config.json"
    extensions.write_text(json.dumps({"mcpServers": {}, "skills": {}}), encoding="utf-8")
    with _database(kind, home) as database, monkeypatch.context() as local:
        # A cached memory manager keeps the address of the installation that built it.
        local.setattr(manager, "_memory_manager", None)
        local.setattr(manager, "_memory_judge_signature", None)
        local.setattr(manager, "_failed_build", None)
        config = tmp_path / "config.yaml"
        config.write_text(
            f"""\
log_level: warning
models:
  - name: answering
    display_name: Answering
    use: support.real_gateway:AnsweringModel
    model: answering
sandbox:
  use: deerflow.sandbox.local:LocalSandboxProvider
skills:
  path: {home / "skills"}
  container_path: /mnt/skills
memory:
  enabled: false
scheduler:
  enabled: true
run_events:
  backend: db
database:
{database}
{settings}""",
            encoding="utf-8",
        )
        monkeypatch.setenv("DEER_FLOW_HOME", str(home))
        monkeypatch.setenv("DEER_FLOW_CONFIG_PATH", str(config))
        monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(extensions))
        monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "")
        monkeypatch.setenv("AUTH_JWT_SECRET", "test-secret-key-real-gateway-at-least-32")
        monkeypatch.setattr(auth_config, "_auth_config", None)
        monkeypatch.setattr(paths, "_paths_singleton", None, raising=False)
        for module, name in ((engine, "_engine"), (engine, "_session_factory"), (deps, "_cached_repo"), (deps, "_cached_local_provider")):
            monkeypatch.setattr(module, name, None)
        app_config.reset_app_config()
        try:
            yield config
        finally:
            try:
                # Startup can warm a manager even when memory is disabled.
                if manager._memory_manager is not None:
                    manager._memory_manager.close()
            finally:
                app_config.reset_app_config()


@contextmanager
def signed_in():
    """A new person's browser at a Gateway started for it."""
    with _started() as browser:
        joined = browser.post("/api/v1/auth/register", json={"email": "person@example.com", "password": PASSWORD})
        assert joined.status_code == 201, joined.text
        browser.headers["X-CSRF-Token"] = browser.cookies["csrf_token"]
        yield browser


@pytest.fixture(params=["sqlite", "postgres"])
def real_gateway(request, tmp_path, monkeypatch):
    """A signed-in browser at a started Gateway."""
    with installed(request.param, tmp_path, monkeypatch), signed_in() as browser:
        yield browser
