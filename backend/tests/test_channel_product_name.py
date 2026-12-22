"""What a chat app shows a person names the product the deployment configured, or nothing at all."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.channels import manager
from app.channels.reply_locale import connect_reply_text
from app.channels.service import ChannelService
from deerflow.config.ui_config import UiConfig


def _started_config(monkeypatch, app_config) -> dict:
    captured: dict = {}

    class StubChannel:
        def __init__(self, bus, config):
            captured.update(config)
            self.is_running = True

        async def start(self):
            pass

    monkeypatch.setattr("deerflow.reflection.resolve_class", lambda path, base_class=None: StubChannel)
    service = ChannelService(channels_config={}, app_config=app_config)
    # start() marks the service running before it starts channels; a channel is
    # never started into a stopped service.
    service._running = True
    assert asyncio.run(service._start_channel("dingtalk", {"client_id": "x", "client_secret": "y"}))
    return captured


def test_each_channel_is_handed_the_configured_product_name(monkeypatch) -> None:
    assert _started_config(monkeypatch, SimpleNamespace(ui=UiConfig(product_name="Acme Assist")))["product_name"] == "Acme Assist"


def test_a_service_without_a_ui_section_hands_the_default(monkeypatch) -> None:
    assert _started_config(monkeypatch, None)["product_name"] == "HartMesh"


def test_the_binding_replies_name_no_product() -> None:
    # Sent into a chat by whichever deployment runs the bridge: they point at
    # the web app's Settings and the administrator, not at a framework's name.
    not_connected = connect_reply_text("not_connected", provider="slack", locale="en-US", product="Acme Assist")
    for message in (not_connected, manager.BOUND_IDENTITY_UNAVAILABLE_MESSAGE):
        assert "DeerFlow" not in message
    assert "Acme Assist" in not_connected and "Settings" in not_connected
    assert "administrator" in manager.BOUND_IDENTITY_UNAVAILABLE_MESSAGE


def test_pack_name_reaches_channels_before_legacy_settings(monkeypatch, tmp_path):
    from app.telegram_bots.supervisor import TelegramSupervisor
    from deerflow.config.app_config import AppConfig

    root = tmp_path / "identity"
    root.mkdir()
    (root / "identity.json").write_text('{"format":1,"product":{"name":"Example Assist"}}')
    monkeypatch.setenv("HARTMESH_PRODUCT_NAME", "Old")
    monkeypatch.setenv("HARTMESH_PRODUCT_PAYLOAD", "/missing")
    config = AppConfig(sandbox={"use": "deerflow.sandbox.local:LocalSandboxProvider"}, product_pack={"path": str(tmp_path)})
    assert _started_config(monkeypatch, config)["product_name"] == "Example Assist"
    assert TelegramSupervisor.product_name.fget(SimpleNamespace(_app_config=config)) == "Example Assist"
