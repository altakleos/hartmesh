"""Channel availability checks with no outbound traffic."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.channels.service import ChannelService
from app.gateway.routers import channel_connections as router
from deerflow import reflection

pytestmark = pytest.mark.asyncio


@pytest.fixture
def service(monkeypatch):
    service = ChannelService({"slack": {"enabled": True, "bot_token": "bot", "app_token": "app"}})
    service.manager.start = AsyncMock()
    service.manager.stop = AsyncMock()
    service.catalog_apps = frozenset(["slack"])
    monkeypatch.setattr("app.channels.service.get_channel_service", lambda: service)
    return service


class TestSocket:
    is_running = False

    async def stop(self):
        self.is_running = False


@pytest.mark.parametrize("denied", [True, False])
async def test_failed_replacement_keeps_live_transport(monkeypatch, service, denied):
    from fastapi import HTTPException
    from slack_sdk.errors import SlackApiError
    from slack_sdk.web import async_client

    monkeypatch.setattr("slack_sdk.WebClient", lambda **kwargs: None)
    error = SlackApiError("rejected", {"error": "invalid_auth"}) if denied else TimeoutError()
    fake = AsyncMock()
    fake.auth_test.side_effect = error
    monkeypatch.setattr(async_client, "AsyncWebClient", lambda **kwargs: fake)
    monkeypatch.setattr(router, "_commit_runtime_channel_config", persist := AsyncMock())
    original = TestSocket()
    original.is_running = True
    service._channels["slack"] = original
    service._running = True
    try:
        with pytest.raises(HTTPException) as failure:
            await router._change_runtime_channel(SimpleNamespace(), "slack", dict(service._config["slack"], bot_token="new"))
        assert failure.value.status_code == (400 if denied else 424)
        assert service.get_channel("slack") is original and original.is_running
        assert service._config["slack"]["bot_token"] == "bot"
        persist.assert_not_called()
    finally:
        await service.stop()


async def test_rejected_login_parks_until_a_new_key(monkeypatch, service):
    from slack_sdk.errors import SlackApiError
    from slack_sdk.web import async_client

    fake = AsyncMock()
    fake.auth_test.side_effect = SlackApiError("rejected", {"error": "invalid_auth"})
    monkeypatch.setattr(async_client, "AsyncWebClient", lambda **kwargs: fake)
    # No real SDK request even on an older synchronous transport.
    monkeypatch.setattr("slack_sdk.WebClient", lambda **kwargs: None)
    try:
        await service.start()
        await asyncio.sleep(1.3)
        assert fake.auth_test.await_count == 1
        assert not service._lease_start_due("slack")
        assert not service._lease_actions
    finally:
        await service.stop()


@pytest.mark.parametrize("stop", ["remove", "stop", "recover"])
async def test_no_network_wait_at_boot_or_on_page_reads(monkeypatch, service, stop):
    dial = asyncio.Event()
    release = asyncio.Event()
    connected = asyncio.Event()
    calls = []

    class Socket(TestSocket):
        def __init__(self, **kwargs):
            pass

        async def start(self):
            calls.append(self)
            if len(calls) == 1:
                dial.set()
                await release.wait()
                return
            self.is_running = True
            connected.set()

    monkeypatch.setattr(reflection, "resolve_class", lambda *a, **kw: Socket)
    try:
        await asyncio.wait_for(service.start(), 0.5)
        await asyncio.wait_for(dial.wait(), 0.5)
        reads = [router._ensure_runtime_channel_ready_if_available(None, "slack", service._config) for _ in range(5)]
        await asyncio.wait_for(asyncio.gather(*reads), 0.5)
        assert len(calls) == 1
        if stop == "remove":
            assert await asyncio.wait_for(service.remove_channel("slack"), 0.5)
        elif stop == "stop":
            await asyncio.wait_for(service.stop(), 0.5)
        else:
            release.set()
            await asyncio.wait_for(connected.wait(), 4)
            assert service.get_channel("slack").is_running
            assert len(calls) == 2
            return
        release.set()
        await asyncio.sleep(0)
        assert len(calls) == 1
        assert service.get_channel("slack") is None
    finally:
        release.set()
        await service.stop()


@pytest.mark.parametrize("event", ["close", "disconnect", "link_disabled"])
async def test_only_service_reconnects_catalog_socket(service, monkeypatch, event):
    from slack_sdk.socket_mode.builtin import client

    login = AsyncMock(return_value=("U77", "Station", "wss://example.invalid/socket"))
    monkeypatch.setattr("app.channels.slack.check_sign_in", login)
    issue = MagicMock(return_value="wss://example.invalid/extra")
    monkeypatch.setattr(client.SocketModeClient, "issue_new_wss_url", issue)
    monkeypatch.setattr(client.IntervalRunner, "start", lambda runner: runner)
    connection = MagicMock()
    monkeypatch.setattr(client, "Connection", connection)
    try:
        await service.start()
        async with asyncio.timeout(5):
            while not service._transport_running("slack"):
                await asyncio.sleep(0.02)
        channel = service.get_channel("slack")
        socket = channel._socket_client
        if event == "close":
            socket.current_session.is_active.return_value = False
            socket._on_close(1001)
            socket._monitor_current_session()
            connection.return_value.is_active.return_value = True
        elif event == "disconnect":
            socket.enqueue_message('{"type":"disconnect"}')
            socket.process_message()
        else:
            # The SDK's own receive path, which is where the reason can be read.
            socket._on_message('{"type":"disconnect","reason":"link_disabled"}')
            socket.process_message()
            assert service.not_running_reason("slack") == "link-disabled"
        issue.assert_not_called()
        assert not channel.is_running
        async with asyncio.timeout(5):
            while not service._transport_running("slack"):
                await asyncio.sleep(0.02)
        assert socket.closed
        assert login.await_count == 2
        assert connection.call_count == 2
        socket.run_message_listeners({"type": "disconnect"}, "{}")
        issue.assert_not_called()
    finally:
        await service.stop()


async def test_account_reads_and_delivery_during_login_recovery(service, monkeypatch):
    from slack_sdk.web import async_client

    from app.channels.message_bus import OutboundMessage
    from deerflow.config.channel_connections_config import ChannelConnectionsConfig

    config = ChannelConnectionsConfig.model_validate({"enabled": True, "slack": {"enabled": True}})
    monkeypatch.setattr(router, "_get_channel_connections_config", AsyncMock(return_value=config))
    monkeypatch.setattr(router, "_get_channels_config", AsyncMock(return_value=service._config))
    monkeypatch.setattr(router, "_get_repository", lambda *args: None)
    monkeypatch.setattr(router, "is_admin_user", AsyncMock(return_value=False))

    async def readers(running=False):
        replies = await asyncio.wait_for(asyncio.gather(*(router.get_channel_providers(SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(id=n)))) for n in range(5))), 1)
        assert len(replies) == 5
        for reply in replies:
            app = next(item for item in reply.providers if item.provider == "slack")
            assert app.configured and app.running is running and app.connectable is running

    attempted = asyncio.Event()
    online = asyncio.Event()

    async def auth():
        if not online.is_set():
            attempted.set()
            await online.wait()
            raise TimeoutError
        return {"user_id": "U77", "user": "Station"}

    api = AsyncMock()
    api.auth_test.side_effect = auth
    api.apps_connections_open.return_value = {"url": "wss://example.invalid/socket"}
    monkeypatch.setattr(async_client, "AsyncWebClient", lambda **kwargs: api)
    post = MagicMock()
    monkeypatch.setattr("slack_sdk.WebClient", lambda **kwargs: post)
    socket = MagicMock()
    socket.is_connected.return_value = True
    monkeypatch.setattr("slack_sdk.socket_mode.SocketModeClient", lambda **kwargs: socket)
    try:
        for stage in ("startup", "outage", "save"):
            attempted.clear()
            online.clear()
            if stage == "startup":
                await asyncio.wait_for(service.start(), 1)
            elif stage == "outage":
                socket.is_connected.return_value = False
            else:
                save = asyncio.create_task(service.configure_channel("slack", dict(service._config["slack"], bot_token="changed")))
            await asyncio.wait_for(attempted.wait(), 4)
            if stage != "save":
                await readers()
            else:
                # The original transport still answers during validation.
                assert service.get_channel("slack").is_running
                await readers(True)
            socket.is_connected.return_value = True
            online.set()
            if stage == "save":
                from app.channels.base import ChannelUnavailable

                with pytest.raises(ChannelUnavailable):
                    await save
            async with asyncio.timeout(5):
                while not service._transport_running("slack"):
                    await asyncio.sleep(0.02)
            channel = service.get_channel("slack")
            await channel.send(OutboundMessage(channel_name="slack", chat_id="D5", thread_id="thread", text="Welcome", connection_id="connected"))
            post.chat_postMessage.assert_called_with(channel="D5", text="Welcome")
            post.chat_postMessage.reset_mock()
        assert socket.connect.call_count == 2
    finally:
        online.set()
        await service.stop()
