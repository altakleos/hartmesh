"""Company pauses survive a restart, independently of credential rotation."""

import asyncio
import secrets
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from _telegram_repository_test_support import add_link, bind_link
from sqlalchemy import create_engine, make_url, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker
from test_channel_pause_instances import Transport, _until
from test_channel_pause_instances import transports as transports
from test_channel_runtime_config_db_store import _cipher, _store
from test_migration_0059_synths import template as template
from test_telegram_supervisor import build, per_link_factory

from app.channels.runtime_config_store import overlay_runtime_channel_configs
from app.channels.service import ChannelService
from app.channels.store import JsonChannelStore
from app.telegram_bots.cipher import token_cipher, wrap_token
from app.telegram_bots.config import TelegramBotsConfig
from app.telegram_bots.links import BotLinkRepository
from app.telegram_bots.settings import SettingsRepository
from deerflow.config.channel_connections_config import ChannelConnectionsConfig
from deerflow.persistence.channel_connections import ChannelConnectionRepository
from deerflow.persistence.channel_connections.model import ChannelOAuthStateRow
from deerflow.persistence.channel_runtime_configs import ChannelRuntimeConfigRow
from deerflow.persistence.channel_runtime_configs.switches import ChannelSwitchRow, MissingConfiguration, current, set_switch


def test_upgrade_keeps_existing_channels_and_does_not_invent_a_switch(template):
    db = template.blank()
    db.upgrade("0071_model_key_notes")
    db.write("INSERT INTO channel_runtime_configs (provider,config_ciphertext,disconnected,version,updated_at) VALUES ('slack','opaque',false,2,0),('discord',NULL,true,1,0)")
    before = db.rows("channel_runtime_configs")
    db.upgrade("head")
    assert db.rows("channel_switches") == []
    assert db.rows("channel_runtime_configs") == before
    db.write("INSERT INTO channel_switches (provider,switched_on,actor,changed_at) VALUES ('slack',false,'admin',CURRENT_TIMESTAMP)")
    with pytest.raises(RuntimeError, match="channel"):
        db.downgrade("0077_search_health")
    db.write("DELETE FROM channel_switches")
    db.downgrade("0077_search_health")
    assert db.rows("channel_runtime_configs") == before


def test_after_an_update_what_ran_runs_and_nothing_else_starts(template, tmp_path, monkeypatch):
    """A database written by the release before the switches, then updated and started."""
    db = template.blank()
    db.upgrade("0068_company_model_keys")  # the schema of release 130
    url = make_url(db.url).set(drivername="postgresql+psycopg" if db.backend == "postgres" else "sqlite")
    if ssl := url.query.get("ssl"):  # asyncpg's name for what psycopg calls sslmode
        url = url.difference_update_query(["ssl"]).update_query_dict({"sslmode": ssl})
    sync = create_engine(url)
    store = _store(sessionmaker(sync), cipher=_cipher())
    store.set_provider_config("slack", {"enabled": True, "bot_token": "xoxb-kept", "app_token": "xapp-kept"})
    store.set_provider_disconnected("discord")
    try:
        asyncio.run(_run_the_updated_installation(db, store, tmp_path, monkeypatch))
    finally:
        sync.dispose()


async def _run_the_updated_installation(db, store, tmp_path, monkeypatch):
    engine = create_async_engine(db.url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    config = TelegramBotsConfig()
    connections = ChannelConnectionRepository(factory)
    saved = SimpleNamespace(engine=engine, sessions=factory, connections=connections, config=config, settings=SettingsRepository(factory, config), links=BotLinkRepository(factory, connections, config))
    records = {}
    env = build(saved, monkeypatch, factory=per_link_factory(records))
    bot_links = []
    try:
        with monkeypatch.context() as earlier:
            earlier.setattr("app.telegram_bots.links.require_telegram", AsyncMock())  # release 130 had no switch to ask
            for index in range(2):
                bot = 9_000_000_700 + index
                link = await add_link(saved, owner=f"owner-{index}", bot=bot)
                link = await saved.links.store_token(link.id, wrap_token(token_cipher(env.env), bot, f"{bot}:{secrets.token_urlsafe(30)}"), actor_id=link.owner_user_id)
                bot_links.append(await bind_link(saved, link, account=7_000_000_001 + index))
        working, refused = bot_links
        await saved.links.set_health(refused.id, "token_rejected", holds=True)
        await asyncio.to_thread(db.upgrade, "head")

        channels = {}
        overlay_runtime_channel_configs(channels, ChannelConnectionsConfig.model_validate({"enabled": True, "slack": {"enabled": True}, "discord": {"enabled": True}}), store.load_all(), keep_disconnected=True)
        service = ChannelService(channels, store=JsonChannelStore(tmp_path / "bindings.json"))
        service.catalog_apps = frozenset({"slack", "discord"})
        service._connection_repo = SimpleNamespace(session_factory=factory)
        service.manager.start = service.manager.stop = AsyncMock()
        supervisor = env.supervisor
        await service.start()
        try:
            await supervisor.check()
            await supervisor.start()
            await _until(lambda: "slack" in service._channels and working.id in records and records[working.id].held.started.is_set())
            assert list(service._channels) == ["slack"] and len(Transport.started) == 1
            assert list(records) == [working.id] and supervisor.send_allowed()
            assert await current(factory) == {}, "the upgrade stores no switch"
        finally:
            await supervisor.begin_shutdown()
            await supervisor.stop()
            await service.stop()
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def sessions(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/apps.db")
    async with engine.begin() as db:
        for model in (ChannelRuntimeConfigRow, ChannelSwitchRow, ChannelOAuthStateRow):
            await db.run_sync(model.__table__.create)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory.begin() as db:
        db.add(ChannelRuntimeConfigRow(provider="slack", config_ciphertext="opaque", disconnected=False, version=2, updated_at=12))
        db.add(ChannelRuntimeConfigRow(provider="discord", disconnected=True, version=1, updated_at=17))
        for provider in ("slack", "telegram", "other"):
            db.add(ChannelOAuthStateRow(state_hash=provider, owner_user_id="one", provider=provider, expires_at=datetime.now(UTC) + timedelta(minutes=3)))
    try:
        yield factory
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_pause_cancels_only_its_codes_and_advances_the_runtime_version(sessions):
    assert await current(sessions) == {}
    off = await set_switch(sessions, "slack", False, "admin")
    assert not off.switched_on
    assert (await current(sessions))["slack"] == off
    assert await set_switch(sessions, "slack", False, "second") == off
    async with sessions() as db:
        assert set(await db.scalars(select(ChannelOAuthStateRow.provider))) == {"telegram", "other"}
        row = await db.get(ChannelRuntimeConfigRow, "slack")
        assert (row.version, row.updated_at, row.config_ciphertext, row.disconnected) == (3, 12, "opaque", False)
    on = await set_switch(sessions, "slack", True, "second")
    assert on.actor == "second" and on.switched_on
    assert on.changed_at > off.changed_at
    assert not on.permits(off.changed_at)
    assert on.permits(on.changed_at)
    async with sessions() as db:
        assert (await db.get(ChannelRuntimeConfigRow, "slack")).version == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["slack", "telegram"])
async def test_switching_on_what_is_on_already_names_nobody(sessions, provider):
    assert await set_switch(sessions, provider, True, "admin") is None
    assert await current(sessions) == {}
    async with sessions() as db:
        assert (await db.get(ChannelRuntimeConfigRow, "slack")).version == 2
        assert provider in set(await db.scalars(select(ChannelOAuthStateRow.provider)))


@pytest.mark.asyncio
async def test_telegram_has_no_shared_key_requirement(sessions):
    for name in ("discord", "missing"):
        with pytest.raises(MissingConfiguration):
            await set_switch(sessions, name, True, "admin")
    off = await set_switch(sessions, "telegram", False, "admin")
    assert not off.permits(datetime.now(UTC))
    assert (await current(sessions)) == {"telegram": off}
    async with sessions() as db:
        assert set(await db.scalars(select(ChannelOAuthStateRow.provider))) == {"slack", "other"}
        assert await db.get(ChannelRuntimeConfigRow, "telegram") is None


@pytest.mark.asyncio
async def test_file_configuration_cannot_override_an_explicit_removal(sessions):
    state = await set_switch(sessions, "feishu", False, "admin", configured=True)
    assert not state.switched_on
    with pytest.raises(MissingConfiguration):
        await set_switch(sessions, "discord", True, "admin", configured=True)
