"""Shared app selection is independent of other integration settings."""

import json
import os
import shutil
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import yaml
from support.slack_app import EXAMPLE, copy_example_channels
from test_compose_tenant_bundle import CATALOG, TEMPLATE, _environ
from test_compose_tenant_bundle import render_config as render_config

from deerflow.config.app_config import AppConfig
from deerflow.config.channel_catalog import load_channels


def test_model_verification_is_scoped(render_config):
    env = dict(_environ(), HARTMESH_MODEL_VERIFY="on")
    baseline = TEMPLATE.read_text()
    catalog = render_config.load_catalog(CATALOG)
    rendered, _ = render_config.render_text(baseline, catalog, env)
    document = yaml.safe_load(rendered)
    assert document["product_pack"]["model_verification"] is True
    assert not document["product_pack"].get("channel_verification")
    assert not document["connection_sign_in"]["verification"]
    for invalid in ("yes", "", "off"):
        changed = dict(env, HARTMESH_MODEL_VERIFY=invalid)
        with pytest.raises(render_config.RenderError, match="HARTMESH_MODEL_VERIFY must"):
            render_config.render_text(baseline, catalog, changed)


@pytest.fixture
def root(tmp_path):
    return copy_example_channels(tmp_path)


@pytest.mark.parametrize("telegram", ["", "on", "off"])
@pytest.mark.parametrize("flag", ["", "on"])
def test_independent_switches(root, render_config, telegram, flag):
    source = yaml.safe_load(TEMPLATE.read_text())
    source["product_pack"] = {"path": str(root)}
    env = dict(_environ(), HARTMESH_TELEGRAM=telegram, HARTMESH_CHANNEL_VERIFY=flag, HARTMESH_CONNECTION_VERIFY="" if flag else "on")
    rendered, _ = render_config.render_text(yaml.safe_dump(source), render_config.load_catalog(CATALOG), env)
    document = yaml.safe_load(rendered)
    assert document["telegram_bots"]["enabled"] is (telegram != "off")
    assert document["connection_sign_in"]["verification"] is (not flag)
    assert not document["product_pack"].get("model_verification")
    config = AppConfig.model_validate(dict(sandbox=source["sandbox"], product_pack=document["product_pack"], channel_connections=document.get("channel_connections", {})))
    assert config.channel_connections.enabled and config.channel_connections.slack.enabled
    assert config.channel_connections.discord.enabled == bool(flag)
    assert "slack" in config.channel_connections._catalog.offered and not config.channel_connections.telegram.enabled
    with pytest.raises(render_config.RenderError, match="HARTMESH_CHANNEL_VERIFY"):
        render_config.render_text(yaml.safe_dump(source), render_config.load_catalog(CATALOG), dict(env, HARTMESH_CHANNEL_VERIFY="yes"))


def test_the_example_pack_is_whole():
    catalog = load_channels(EXAMPLE.parent)
    assert catalog.problems == [] and set(catalog.guides) == set(catalog.shared) == {"slack"}
    assert catalog.shared["slack"].permissions and not catalog.shared_offered("slack") and load_channels(EXAMPLE.parent, True).shared_offered("slack")


def test_snapshot(root):
    current = load_channels(root)
    assert current.offered == ["slack"]
    assert current.pictures["slack"][0] == "image/png"
    assert load_channels(root, True).offered == ["slack", "discord"]
    old = current.urls["slack"]
    (root / "channels/sample-chat.png").write_bytes((root / "channels/sample-chat.png").read_bytes() + b" ")
    assert old == current.urls["slack"] != load_channels(root).urls["slack"]
    assert "offered: slack: 2026-12-01, no guide" in current.lines()
    assert "awaiting test: discord, no guide" in current.lines()


@pytest.mark.parametrize("change", ["fifo", "symlink", "closed", "invalid", "duplicate", "wrong-type", "missing", "number", "version", "unknown", "buzz", "day", "repeat", "field", "icon", "svg", "link", "pipe", "oversize"])
def test_bad_entries_do_not_name_input(root, change):
    folder = root / "channels"
    file = folder / "channels.json"
    doc = json.loads(file.read_text())
    app = doc["apps"][1]
    if change == "closed":
        folder.chmod(0)
    elif change in ("fifo", "symlink", "missing"):
        file.unlink()
        if change == "fifo":
            os.mkfifo(file)
        elif change == "symlink":
            file.symlink_to(EXAMPLE / "channels.json")
    elif change == "invalid":
        file.write_bytes(b"\xff")
    elif change == "duplicate":
        file.write_text('{"format":1,"format":1,"apps":[]}')
    elif change == "number":
        file.write_text("9" * 5000)
    else:
        if change == "version":
            doc["format"] = True
        if change == "wrong-type":
            doc["apps"] = {}
        if change == "unknown":
            app["id"] = "private-value"
        if change == "repeat":
            doc["apps"].append(app)
        if change == "buzz":
            app["id"] = "buzz"
        if change == "day":
            app["verified"] = "2026-02-29"
        if change == "field":
            app["private-value"] = 1
        if change == "svg":
            app["picture"] = "private-value.svg"
        if change in ("icon", "link", "pipe", "oversize"):
            icon = folder / app["picture"]
            icon.unlink()
            if change == "link":
                icon.symlink_to(EXAMPLE / icon.name)
            elif change == "pipe":
                os.mkfifo(icon)
            else:
                icon.write_bytes(b"x" * (1048577 if change == "oversize" else 4))
        file.write_text(json.dumps(doc))
    try:
        result = load_channels(root)
        assert len(result.problems) == 1
        assert "private-value" not in str(result.lines())
        assert result.offered == (["slack"] if change in ("repeat", "field", "icon", "link", "pipe", "oversize", "svg") else [])
        assert bool(result.urls) == (change in ("repeat", "field"))
    finally:
        folder.chmod(0o755)


def test_catalog_routes(root, monkeypatch):
    import anyio
    from fastapi.testclient import TestClient
    from test_channel_connections_router import _make_app, _make_repo, _non_admin_user, _user

    from app.channels.runtime_config_store import ChannelRuntimeConfigStore
    from deerflow.config.app_config import reset_app_config, set_app_config
    from deerflow.config.channel_catalog import installed
    from deerflow.persistence.engine import close_engine

    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "0")
    repo = anyio.run(_make_repo, root)
    store = ChannelRuntimeConfigStore(root / "store.json")

    def client(admin=True, verify=False):
        config = AppConfig.model_validate(
            {
                "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
                "product_pack": {"path": str(root), "channel_verification": verify},
                "channel_connections": {"discord": {"enabled": True}},
                "channels": {"discord": {"enabled": True, "bot_token": "fake"}},
            }
        )
        set_app_config(config)
        app = _make_app(config.channel_connections, repo, user_factory=_user if admin else _non_admin_user, runtime_config_store=store, set_channels_config_state=False)
        return TestClient(app)

    def rows(c):
        return c.get("/api/channels/providers").json()["providers"]

    try:
        with client() as c:
            (row,) = rows(c)
            assert row["provider"] == "slack" and not row["unverified"]
            assert c.get(row["picture_url"]).status_code == 401

            async def signed_in(request):
                return request.state.user

            monkeypatch.setattr("app.gateway.routers.connections.get_current_user_from_request", signed_in)
            picture = c.get(row["picture_url"])
            assert picture.content == (EXAMPLE / "sample-chat.png").read_bytes()
            assert picture.headers["cache-control"] == "private, max-age=300"
            assert c.get("/api/channels/discord/picture").status_code == 404
            assert c.post("/api/channels/discord/connect").status_code == 400
            assert c.post("/api/channels/discord/runtime-config", json={"values": {"bot_token": "fake"}}).status_code == 400
        with client(False) as c:
            assert rows(c) == []
        with client(verify=True) as c:
            assert [(x["provider"], x["unverified"]) for x in rows(c)] == [("slack", False), ("discord", True)]
        with client() as c:
            assert c.post("/api/channels/slack/runtime-config", json={"values": {"bot_token": "xoxb-test", "app_token": "xapp-test"}}).status_code == 200

        async def bind():
            return await repo.upsert_connection(owner_user_id=str(_non_admin_user().id), provider="slack", external_account_id="U1", workspace_id="T1")

        with client(False) as c:
            (row,) = rows(c)
            assert row["configured"] and "unverified" not in row
            assert c.post("/api/channels/slack/connect").status_code == 200
            binding = c.portal.call(bind)
        (root / "channels/channels.json").write_text('{"format":1,"apps":[]}')
        installed.cache_clear()
        with client() as c:
            (row,) = rows(c)
            assert row["withdrawn"] and not row["running"] and not row["connectable"]
            assert c.post("/api/channels/slack/connect").status_code == 400
            assert c.get("/api/channels/slack/picture").status_code == 404
            assert row["connected_count"] == 1
            assert c.post("/api/channels/slack/runtime-config", json={"values": {"bot_token": "xoxb-new", "app_token": "xapp-new"}}).status_code == 400
        with client(False) as c:
            (row,) = rows(c)
            assert row["withdrawn"] and row["connection_status"] == "connected"
            assert c.post("/api/channels/slack/connect").status_code == 400
        assert store.get_provider_config("slack")["app_token"] == "xapp-test"
        shutil.copy(EXAMPLE / "channels.json", root / "channels")
        installed.cache_clear()
        with client(False) as c:
            (row,) = rows(c)
            assert row["configured"] and row["connection_status"] == "connected" and not row["withdrawn"]
        (root / "channels/channels.json").write_text('{"format":1,"apps":[]}')
        installed.cache_clear()
        with client(False) as c:
            assert c.delete(f"/api/channels/connections/{binding['id']}").status_code == 204
            assert rows(c) == []
        with client() as c:
            assert c.delete("/api/channels/slack/runtime-config", headers={"X-HartMesh-Channel-Action": "disable-for-everyone"}).status_code == 200
            assert rows(c) == []
    finally:
        reset_app_config()
        anyio.run(close_engine)


def test_operator_report(root, tmp_path, caplog):
    import logging

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from test_service_pack_routes import build

    from deerflow.mcp.service_catalog import load_service_pack, reset_configured_service_catalog
    from deerflow.persistence.channel_runtime_configs.model import ChannelRuntimeConfigRow

    engine = create_engine("sqlite://")
    from test_service_pack_routes import ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow

    for model in (ChannelRuntimeConfigRow, ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow):
        model.__table__.create(engine)
    sessions = sessionmaker(engine)
    reset_configured_service_catalog()
    try:
        with sessions.begin() as session:
            session.add(ChannelRuntimeConfigRow(provider="slack", disconnected=False, config_ciphertext="opaque", version=1, updated_at=1))
        service = build(sessions, root)
        with caplog.at_level(logging.INFO):
            service.startup()
        assert "offered: slack: 2026-12-01" in caplog.text
        candidate = tmp_path / "next"
        candidate.mkdir()
        assert service.channel_report(load_service_pack(candidate))["lost"] == ["slack"]
        service.fallback_apps = {"slack"}
        assert service.channel_report(load_service_pack(candidate))["lost"] == []
        (candidate / "channels").mkdir(parents=True)
        (candidate / "channels/channels.json").write_text('{"format":1,"apps":[]}')
        report = service.channel_report(load_service_pack(candidate))
        assert report["verdict"] == "attention" and report["lost"] == ["slack"]
    finally:
        reset_configured_service_catalog()
        engine.dispose()


@pytest.mark.parametrize("verify", [True, False])
def test_absent_catalog_keeps_configured_switches(root, verify):
    for pack in ({}, {"path": str(root / "other"), "channel_verification": verify}):
        config = AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "product_pack": pack, "channel_connections": {"enabled": True, "discord": {"enabled": True}}})
        assert config.channel_connections.discord.enabled and not config.channel_connections.slack.enabled
        assert config.channel_connections._catalog is None


@pytest.mark.asyncio
async def test_catalog_requires_a_binding_even_in_local_mode(monkeypatch):
    from unittest.mock import MagicMock

    from app.channels.manager import ChannelManager
    from app.channels.message_bus import InboundMessage, MessageBus

    monkeypatch.setattr("app.channels.manager._auth_disabled_owner_user_id", lambda: "local")
    manager = ChannelManager(MessageBus(), MagicMock(), require_bound_identity=False, catalog_apps=frozenset({"slack"}))
    msg = InboundMessage(channel_name="slack", chat_id="D1", user_id="U1", text="hello")
    assert await manager._get_bound_identity_rejection(msg) is not None
    msg.channel_name = "telegram"
    assert await manager._get_bound_identity_rejection(msg) is None


@pytest.mark.parametrize("enabled,required", [(False, True), (True, False), (True, True)])
def test_telegram_preserves_the_prior_binding_policy(root, enabled, required):
    config = AppConfig.model_validate(
        {"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "product_pack": {"path": str(root)}, "channel_connections": {"enabled": enabled, "require_bound_identity": required, "telegram": {"enabled": True}}}
    )
    assert config.channel_connections.telegram.enabled is enabled
    assert config.channel_connections.require_bound_identity is (enabled and required)


def test_switch_keeps_bindings_and_distinguishes_a_pause_from_deleted_keys(root, monkeypatch):
    import anyio
    import sqlalchemy as sa
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker
    from test_channel_connections_router import _make_app, _make_repo, _non_admin_user, _user
    from test_channel_runtime_config_db_store import _cipher, _store

    from app.gateway.routers.channel_connections import apps_in_use
    from deerflow.config.app_config import reset_app_config, set_app_config
    from deerflow.persistence.engine import close_engine

    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "0")
    repo = anyio.run(_make_repo, root)
    sync = sa.create_engine(f"sqlite:///{root / 'router.db'}")
    store = _store(sessionmaker(sync), cipher=_cipher())
    config = AppConfig.model_validate({"sandbox": {"use": "test"}, "product_pack": {"path": str(root)}})
    set_app_config(config)
    path = "/api/channels/slack"
    keys = {"values": {"bot_token": "xoxb-test", "app_token": "xapp-test"}}

    def client(user):
        return TestClient(_make_app(config.channel_connections, repo, user_factory=user, runtime_config_store=store, set_channels_config_state=False))

    def row(c):
        (result,) = c.get("/api/channels/providers").json()["providers"]
        # The privacy page has the same list.
        on = result["configured"] and result["switched_on"] and not result.get("withdrawn")
        assert c.portal.call(apps_in_use, c.app) == ({"slack": "Slack"} if on else {})
        return result

    def switch(c, enabled):
        return c.put(path + "/switch", json={"switched_on": enabled})

    async def bind():
        return await repo.upsert_connection(owner_user_id=str(_non_admin_user().id), provider="slack", external_account_id="U1", workspace_id="T1")

    try:
        with client(_user) as c:
            assert switch(c, True).status_code == 409
            assert not row(c)["switched_on"]
            assert c.post(path + "/runtime-config", json=keys).status_code == 200
            assert row(c)["switched_on"]
            c.portal.call(bind)
            repeated = switch(c, True)
            assert repeated.status_code == 200 and repeated.json() == {"switched_on": True}
            first = row(c)
            assert first["switched_by"] == str(_user().id) and first["switched_at"]
            with monkeypatch.context() as unreachable:
                # Stored is switched off, whatever this instance manages to read back.
                service = SimpleNamespace(refresh_switch=AsyncMock(side_effect=TimeoutError))
                unreachable.setattr("app.channels.service.get_channel_service", lambda: service)
                assert switch(c, False).status_code == 200
                service.refresh_switch.assert_awaited_once_with("slack")
            paused = row(c)
            assert paused["configured"] and paused["enabled"] and not paused["switched_on"]
            assert paused["connected_count"] == 1 and not paused["connectable"] and not paused["running"]
            assert paused["switched_by"] == str(_user().id) and paused["switched_at"] > first["switched_at"]
            saved = c.post(path + "/runtime-config", json=keys)
            assert saved.status_code == 200
            assert not saved.json()["switched_on"]
            assert not row(c)["switched_on"]
        with client(_non_admin_user) as c:
            monkeypatch.setattr("app.gateway.routers.channel_connections._runtime_channel_running", lambda provider: False)
            assert switch(c, True).status_code == 403
            paused = row(c)
            assert not paused["switched_on"] and paused["connection_status"] == "connected"
            assert {"switched_at", "switched_by", "connected_count"}.isdisjoint(paused)
            assert c.post(path + "/connect").status_code == 409
        with client(_user) as c:
            assert switch(c, True).status_code == 200
            assert row(c)["connected_count"] == 1
            assert switch(c, False).status_code == 200
            removed = c.delete(path + "/runtime-config", headers={"X-HartMesh-Channel-Action": "disable-for-everyone"})
            assert removed.status_code == 200
            assert not removed.json()["switched_on"]
            assert switch(c, True).status_code == 409
            assert c.post(path + "/runtime-config", json=keys).status_code == 200
            assert row(c)["switched_on"] and row(c)["connected_count"] == 0
    finally:
        reset_app_config()
        sync.dispose()
        anyio.run(close_engine)
