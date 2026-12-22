"""Company pauses survive a restart, independently of credential rotation."""

from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_migration_0059_synths import template as template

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
