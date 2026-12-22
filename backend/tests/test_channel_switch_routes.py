"""Switching shared chat apps over HTTP: who is named, what is refused, and keys and switch in step."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from _router_auth_helpers import make_authed_test_app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import DropSchema
from support.postgres import asyncpg_test_url
from test_channel_catalog import EXAMPLE
from test_channel_connections_router import _non_admin_user, _user
from test_channel_pause_instances import Transport, _single, _until
from test_channel_pause_instances import transports as transports
from test_channel_runtime_config_db_store import _cipher, _store

from app.gateway.routers import channel_connections as routes
from deerflow.config.app_config import AppConfig, reset_app_config
from deerflow.persistence.channel_connections import ChannelConnectionRepository
from deerflow.persistence.channel_connections.model import ChannelOAuthStateRow
from deerflow.persistence.channel_runtime_configs import ChannelRuntimeConfigRow
from deerflow.persistence.channel_runtime_configs.sql import lock_runtime_provider
from deerflow.persistence.channel_runtime_configs.switches import current, set_switch
from deerflow.persistence.engine import close_engine, get_engine, get_session_factory, init_engine
from deerflow.persistence.postgres_schema import dsn_with_search_path

pytestmark = pytest.mark.asyncio

SLACK = "/api/channels/slack"
KEYS = {"values": {"bot_token": "xoxb-test", "app_token": "xapp-test"}}
FILE_KEYS = {"channels": {"slack": {"enabled": True, "bot_token": "xoxb-file", "app_token": "xapp-file"}}}


class Env:
    def __init__(self, root, sync, monkeypatch):
        self.root, self.sync, self.monkeypatch = root, sync, monkeypatch
        self.sessions = get_session_factory()
        self.repo = ChannelConnectionRepository(self.sessions)
        self.cipher = _cipher()
        self.config = self.configured()

    def configured(self, root=None, **extra):
        return AppConfig.model_validate({"sandbox": {"use": "test"}, "product_pack": {"path": str(root or self.root)}, **extra})

    @property
    def store(self):
        return _store(sessionmaker(self.sync), cipher=self.cipher)

    def client(self, user=_user, *, config=None):
        config = config or self.config
        self.monkeypatch.setattr(routes, "_get_app_config", lambda: config)
        app = make_authed_test_app(user_factory=user)
        app.state.channel_connections_config = config.channel_connections
        app.state.channel_connection_repo = self.repo
        app.state.channel_runtime_config_store = self.store
        app.include_router(routes.router)
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    async def switches(self):
        return await current(self.sessions)

    def serve(self, service):
        self.monkeypatch.setattr("app.channels.service.get_channel_service", lambda: service)


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def env(request, tmp_path, monkeypatch):
    schema = None
    if request.param == "postgres":
        uri = os.environ.get("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("Set TEST_POSTGRES_URI to run PostgreSQL tests")
        schema = f"switches_{uuid4().hex}"
        await init_engine("postgres", url=asyncpg_test_url(uri), postgres_schema=schema)
        sync = create_engine(make_url(dsn_with_search_path(uri, schema)).set(drivername="postgresql+psycopg"))
    else:
        await init_engine("sqlite", url=f"sqlite+aiosqlite:///{tmp_path}/apps.db", sqlite_dir=str(tmp_path))
        sync = create_engine(f"sqlite:///{tmp_path}/apps.db")
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "0")
    shutil.copytree(EXAMPLE, tmp_path / "channels")
    env = Env(tmp_path, sync, monkeypatch)
    env.serve(None)
    try:
        yield env
    finally:
        reset_app_config()
        sync.dispose()
        if schema:
            async with get_engine().begin() as db:
                await db.execute(DropSchema(schema, cascade=True))
        await close_engine()


async def _row(client):
    answer = await client.get("/api/channels/providers")
    assert answer.status_code == 200, answer.text
    return next(item for item in answer.json()["providers"] if item["provider"] == "slack")


def _put(client, value, **extra):
    return client.put(SLACK + "/switch", json={"switched_on": value, **extra})


async def test_first_keys_record_who_switched_the_app_on(env):
    client = env.client()
    before = datetime.now(UTC)
    saved = await client.post(SLACK + "/runtime-config", json=KEYS)
    assert saved.status_code == 200, saved.text
    state = (await env.switches())["slack"]
    assert state.switched_on and state.actor == str(_user().id) and state.changed_at >= before
    for shown in (saved.json(), await _row(client)):
        assert shown["switched_on"] and shown["switched_by"] == str(_user().id) and shown["switched_at"]
        assert _user().email not in str(shown)
    # Keys replaced later say nothing about the switch.
    assert (await client.post(SLACK + "/runtime-config", json=KEYS)).status_code == 200
    assert (await env.switches())["slack"] == state


@pytest.mark.parametrize("lost", ["stored-key", "file"])
async def test_new_keys_after_the_old_ones_are_gone_switch_the_app_on(env, lost):
    if lost == "file":
        client = env.client(config=env.configured(**FILE_KEYS))
    else:
        client = env.client()
        assert (await client.post(SLACK + "/runtime-config", json=KEYS)).status_code == 200
    assert (await _put(client, False)).status_code == 200
    off = (await env.switches())["slack"]
    assert not off.switched_on
    env.cipher = _cipher()  # the stored row, if any, can no longer be opened
    client = env.client()
    assert not (await _row(client))["configured"]
    saved = await client.post(SLACK + "/runtime-config", json=KEYS)
    assert saved.status_code == 200, saved.text
    assert saved.json()["switched_on"] and saved.json()["switched_by"] == str(_user().id)
    on = (await env.switches())["slack"]
    assert on.switched_on and on.changed_at > off.changed_at


async def test_keys_saved_while_off_beside_usable_ones_leave_the_app_off(env):
    client = env.client()
    assert (await client.post(SLACK + "/runtime-config", json=KEYS)).status_code == 200
    assert (await _put(client, False)).status_code == 200
    off = await env.switches()
    saved = await client.post(SLACK + "/runtime-config", json=KEYS)
    assert saved.status_code == 200 and not saved.json()["switched_on"]
    assert await env.switches() == off


@pytest.mark.parametrize("before", ["nothing", "off"])
async def test_keys_that_do_not_start_leave_keys_and_switch_as_they_were(env, before):
    if before == "off":
        client = env.client(config=env.configured(**FILE_KEYS))
        assert (await _put(client, False)).status_code == 200
    states = await env.switches()
    env.serve(SimpleNamespace(configure_channel=AsyncMock(return_value=False)))
    refused = await env.client().post(SLACK + "/runtime-config", json=KEYS)
    assert refused.status_code == 400
    assert await env.switches() == states
    assert env.store.get_provider_config("slack") is None


async def test_first_keys_do_not_undo_a_pause_made_meanwhile(env):
    """Two people enter the first keys; the app is paused before the slower one is stored."""
    client = env.client()

    async def configure_channel(provider, config, *, persist, **_):
        env.serve(None)
        assert (await env.client().post(SLACK + "/runtime-config", json=KEYS)).status_code == 200
        assert (await _put(env.client(), False)).status_code == 200
        await persist()
        return True

    env.serve(SimpleNamespace(configure_channel=configure_channel))
    saved = await client.post(SLACK + "/runtime-config", json=KEYS)
    assert saved.status_code == 200 and not saved.json()["switched_on"]
    assert not (await env.switches())["slack"].switched_on


@pytest.mark.parametrize("off_before", [False, True])
async def test_first_keys_start_the_app_and_a_failed_save_stops_it_again(env, tmp_path, off_before):
    if off_before:
        client = env.client(config=env.configured(**FILE_KEYS))
        assert (await _put(client, False)).status_code == 200
    states = await env.switches()
    service = _single(env.sessions, tmp_path)
    service._config.clear()
    env.serve(service)
    await service.start()
    client = env.client()
    try:
        with env.monkeypatch.context() as broken:
            broken.setattr(routes, "_commit_runtime_channel_config", AsyncMock(side_effect=ConnectionError("no database")))
            with pytest.raises(ConnectionError):
                await client.post(SLACK + "/runtime-config", json=KEYS)
        assert not service._channels and "slack" not in service._config
        assert await env.switches() == states and env.store.get_provider_config("slack") is None

        saved = await client.post(SLACK + "/runtime-config", json=KEYS)
        assert saved.status_code == 200, saved.text
        assert saved.json()["switched_on"] and saved.json()["running"]
        assert (await env.switches())["slack"].switched_on
        transport = service._channels["slack"]
        assert transport.accepts_message(datetime.now(UTC))
        await service.refresh_switch()  # the next poll finds nothing left to do
        assert service._channels["slack"] is transport and transport.accepts_message(None)
    finally:
        await service.stop()


async def test_a_read_that_fails_after_the_first_keys_are_stored_leaves_the_app_running(env, tmp_path):
    """The app is stored as on by then, so it must not be stopped."""
    service = _single(env.sessions, tmp_path)
    service._config.clear()
    env.serve(service)
    await service.start()
    client = env.client()
    read = routes._get_channels_config

    async def fails_once_stored(request):
        if env.store.get_provider_config("slack"):
            raise ConnectionError("no database")
        return await read(request)

    try:
        with env.monkeypatch.context() as broken:
            broken.setattr(routes, "_get_channels_config", fails_once_stored)
            with pytest.raises(ConnectionError):
                await client.post(SLACK + "/runtime-config", json=KEYS)
        assert (await env.switches())["slack"].switched_on
        assert env.store.get_provider_config("slack")
        assert service._channels["slack"].is_running and service._config["slack"]["enabled"]
    finally:
        await service.stop()


async def test_keys_that_can_no_longer_be_read_cannot_be_switched(env):
    """The credentials key was replaced: the list shows the app as not set up."""
    client = env.client()
    assert (await client.post(SLACK + "/runtime-config", json=KEYS)).status_code == 200
    states = await env.switches()
    env.cipher = _cipher()
    client = env.client()
    assert not (await _row(client))["configured"]
    for value in (True, False):
        assert (await _put(client, value)).status_code == 409
    assert await env.switches() == states


async def test_switching_on_what_is_on_already_touches_nothing(env, tmp_path):
    client = env.client(config=env.configured(**FILE_KEYS))
    service = _single(env.sessions, tmp_path)
    env.serve(service)
    await service.start()
    await _until(lambda: "slack" in service._channels)
    transport, versions = service._channels["slack"], env.store.versions()
    question = transport._make_inbound("D1", "U1", "Question")
    try:
        answer = await _put(client, True)
        assert answer.status_code == 200 and answer.json() == {"switched_on": True}
        assert await env.switches() == {} and env.store.versions() == versions
        assert {"switched_by", "switched_at"}.isdisjoint(await _row(client))
        assert service._channels["slack"] is transport and len(Transport.started) == 1
        assert transport.accepts_reply(question)
    finally:
        await service.stop()


@pytest.mark.parametrize("body", [{"switched_on": "false"}, {"switched_on": 0}, {"switched_on": 1}, {"switched_on": None}, {}, {"switched_on": False, "provider": "slack"}])
async def test_the_switch_takes_one_real_boolean_and_nothing_else(env, body):
    client = env.client()
    assert (await client.post(SLACK + "/runtime-config", json=KEYS)).status_code == 200
    states = await env.switches()
    assert (await client.put(SLACK + "/switch", json=body)).status_code == 422
    assert await env.switches() == states


async def test_withdrawn_apps_and_telegram_are_not_switched_here(env):
    client = env.client()
    assert (await client.post(SLACK + "/runtime-config", json=KEYS)).status_code == 200
    states = await env.switches()
    reduced = env.root / "reduced"
    shutil.copytree(EXAMPLE, reduced / "channels")
    offer = json.loads((reduced / "channels" / "channels.json").read_text(encoding="utf-8"))
    offer["apps"] = [app for app in offer["apps"] if app["id"] != "slack"]
    (reduced / "channels" / "channels.json").write_text(json.dumps(offer), encoding="utf-8")
    client = env.client(config=env.configured(reduced))
    assert (await _row(client))["withdrawn"]
    assert (await _put(client, False)).status_code == 404
    assert (await client.put("/api/channels/telegram/switch", json={"switched_on": False})).status_code == 404
    assert await env.switches() == states


async def test_removing_keys_forgets_the_switch_of_a_shared_app_but_not_telegrams(env):
    """Telegram has no shared keys, so an old key being removed must not switch it on again."""
    client = env.client()
    assert (await client.post(SLACK + "/runtime-config", json=KEYS)).status_code == 200
    env.store.set_provider_config("telegram", {"enabled": True, "bot_token": "synthetic"})
    paused = await set_switch(env.sessions, "telegram", False, "admin")
    for app in ("slack", "telegram"):
        answer = await client.delete(f"/api/channels/{app}/runtime-config", headers={"X-HartMesh-Channel-Action": "disable-for-everyone"})
        assert answer.status_code == 200, answer.text
    assert await env.switches() == {"telegram": paused}


async def test_a_paused_app_is_not_reported_as_broken(env):
    client = env.client()
    env.monkeypatch.setattr(routes, "_runtime_channel_running", lambda provider: False)
    assert (await client.post(SLACK + "/runtime-config", json=KEYS)).status_code == 200
    assert "not running" in (await _row(client))["unavailable_reason"]
    assert (await _put(client, False)).status_code == 200
    saved = (await client.post(SLACK + "/runtime-config", json=KEYS)).json()
    for shown in (await _row(client), saved):
        assert shown["configured"] and not shown["switched_on"] and not shown["connectable"]
        assert shown["unavailable_reason"] is None


async def test_no_code_is_issued_when_the_pause_wins_the_race(env):
    """Keys from the configuration file have no stored version that could give the pause away."""
    ready = routes._ensure_runtime_channel_ready_if_available

    async def paused_meanwhile(*args):
        await set_switch(env.sessions, "slack", False, "admin", configured=True)
        return await ready(*args)

    env.monkeypatch.setattr(routes, "_ensure_runtime_channel_ready_if_available", paused_meanwhile)
    refused = await env.client(_non_admin_user, config=env.configured(**FILE_KEYS)).post(SLACK + "/connect")
    assert refused.status_code == 409 and "paused" in refused.text
    async with env.sessions() as db:
        assert await db.scalar(select(func.count()).select_from(ChannelOAuthStateRow)) == 0


async def test_concurrent_switches_have_one_winner(env):
    assert (await env.client().post(SLACK + "/runtime-config", json=KEYS)).status_code == 200
    version = env.store.versions()["slack"]
    states = await asyncio.gather(*(set_switch(env.sessions, "slack", False, f"admin-{index}") for index in range(8)))
    assert len(set(states)) == 1 and not states[0].switched_on
    assert env.store.versions()["slack"] == version + 1


async def test_a_pause_waits_for_a_code_being_issued_and_ends_it(env):
    if env.sync.dialect.name != "postgresql":
        pytest.skip("SQLite has one writer at a time")
    async with env.sessions.begin() as issuing:
        await issuing.run_sync(lock_runtime_provider, "telegram", shared=True)
        issuing.add(ChannelOAuthStateRow(state_hash="code", owner_user_id="one", provider="telegram", expires_at=datetime.now(UTC) + timedelta(minutes=3)))
        await issuing.flush()
        pausing = asyncio.create_task(set_switch(env.sessions, "telegram", False, "admin"))
        async with env.sessions() as db, asyncio.timeout(10):
            while not await db.scalar(text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")):
                assert not pausing.done(), "the pause did not wait for the code"
                await asyncio.sleep(0.02)
    assert not (await pausing).switched_on
    async with env.sessions() as db:
        assert await db.get(ChannelOAuthStateRow, "code") is None
        assert await db.get(ChannelRuntimeConfigRow, "telegram") is None
