"""Slack connection tests for user-owned channel bindings."""

from __future__ import annotations

import asyncio
import sys
import threading
from datetime import UTC, datetime, timedelta
from types import ModuleType
from unittest.mock import AsyncMock, MagicMock

import pytest
import yaml
from test_compose_tenant_bundle import CATALOG, TEMPLATE, _environ
from test_compose_tenant_bundle import render_config as render_config

from app.channels.message_bus import MessageBus, OutboundMessage
from deerflow.persistence.engine import close_engine


async def _make_repo(tmp_path):
    from deerflow.persistence.channel_connections import ChannelConnectionRepository, ChannelCredentialCipher
    from deerflow.persistence.engine import get_session_factory, init_engine

    await init_engine("sqlite", url=f"sqlite+aiosqlite:///{tmp_path / 'slack.db'}", sqlite_dir=str(tmp_path))
    return ChannelConnectionRepository(
        get_session_factory(),
        cipher=ChannelCredentialCipher.from_key("slack-secret"),
    )


def test_slack_connect_command_binds_socket_mode_identity(tmp_path):
    import anyio

    from app.channels.slack import SlackChannel

    async def go():
        repo = await _make_repo(tmp_path)
        state = "slack-bind-code"
        await repo.create_oauth_state(
            owner_user_id="deerflow-user-1",
            provider="slack",
            state=state,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        channel = SlackChannel(
            bus=MessageBus(),
            config={"bot_token": "xoxb-operator", "app_token": "xapp-operator", "connection_repo": repo},
        )
        channel._web_client = MagicMock()

        handled = await channel._bind_connection_from_connect_code(
            event={
                "user": "U123",
                "channel": "C123",
                "ts": "1710000000.000100",
            },
            team_id="T123",
            code=state,
        )

        connections = await repo.list_connections("deerflow-user-1")
        assert handled is True
        assert len(connections) == 1
        assert connections[0]["provider"] == "slack"
        assert connections[0]["external_account_id"] == "U123"
        assert connections[0]["workspace_id"] == "T123"
        assert connections[0]["metadata"]["channel_id"] == "C123"
        channel._web_client.chat_postMessage.assert_called_once()
        await close_engine()

    anyio.run(go)


def test_slack_send_uses_connection_bot_token_when_connection_id_is_present():
    import anyio

    from app.channels.slack import SlackChannel

    async def go():
        repo = AsyncMock()
        repo.get_credentials.return_value = {"access_token": "xoxb-connection-token"}
        web_client = MagicMock()
        web_client_factory = MagicMock(return_value=web_client)
        channel = SlackChannel(
            bus=MessageBus(),
            config={
                "connection_repo": repo,
                "web_client_factory": web_client_factory,
            },
        )

        msg = OutboundMessage(
            channel_name="slack",
            chat_id="C123",
            thread_id="thread-1",
            text="hello",
            connection_id="connection-1",
        )
        await channel.send(msg)

        repo.get_credentials.assert_awaited_once_with("connection-1")
        web_client_factory.assert_called_once_with(token="xoxb-connection-token")
        web_client.chat_postMessage.assert_called_once()

    anyio.run(go)


def test_slack_http_events_mode_is_rejected(monkeypatch, caplog):
    import anyio

    from app.channels.slack import SlackChannel

    slack_sdk = ModuleType("slack_sdk")
    slack_sdk.WebClient = object
    socket_mode = ModuleType("slack_sdk.socket_mode")
    socket_mode.SocketModeClient = object
    response = ModuleType("slack_sdk.socket_mode.response")
    response.SocketModeResponse = object
    monkeypatch.setitem(sys.modules, "slack_sdk", slack_sdk)
    monkeypatch.setitem(sys.modules, "slack_sdk.socket_mode", socket_mode)
    monkeypatch.setitem(sys.modules, "slack_sdk.socket_mode.response", response)

    async def go():
        channel = SlackChannel(
            bus=MessageBus(),
            config={
                "bot_token": "xoxb-operator",
                # Provide app_token too so the missing-token early return cannot
                # fire before the HTTP-mode guard — otherwise the state assertions
                # below would hold even if the guard were deleted.
                "app_token": "xapp-token",
                "event_delivery": "http",
                "connection_repo": MagicMock(),
            },
        )

        with caplog.at_level("ERROR", logger="app.channels.slack"):
            await channel.start()

        assert channel._running is False
        assert channel._web_client is None
        assert "Slack HTTP Events mode is not supported" in caplog.text

    anyio.run(go)


def test_slack_socket_mode_connect_failure_is_logged(monkeypatch, caplog):
    import anyio

    from app.channels.slack import SlackChannel

    class FailingSocketModeClient:
        def __init__(self, *, app_token, web_client):
            self.socket_mode_request_listeners = []

        def connect(self):
            raise RuntimeError("apps.connections.open failed: invalid_auth")

        def close(self):
            pass

    slack_sdk = ModuleType("slack_sdk")
    slack_sdk.WebClient = MagicMock
    socket_mode = ModuleType("slack_sdk.socket_mode")
    socket_mode.SocketModeClient = FailingSocketModeClient
    response = ModuleType("slack_sdk.socket_mode.response")
    response.SocketModeResponse = object
    monkeypatch.setitem(sys.modules, "slack_sdk", slack_sdk)
    monkeypatch.setitem(sys.modules, "slack_sdk.socket_mode", socket_mode)
    monkeypatch.setitem(sys.modules, "slack_sdk.socket_mode.response", response)

    async def go():
        channel = SlackChannel(
            bus=MessageBus(),
            config={
                "bot_token": "xoxb-operator",
                "app_token": "xapp-token",
                # A configured bot user id skips the auth_test lookup, so the
                # only background work start() schedules is the connect.
                "bot_user_id": "UBOT",
                "connection_repo": MagicMock(),
            },
        )

        # Capture the executor-backed connect so the test can wait for the
        # failing attempt before checking its logged error.
        loop = asyncio.get_running_loop()
        real_run_in_executor = loop.run_in_executor
        connect_futures = []

        def capture_run_in_executor(executor, func, *args):
            future = real_run_in_executor(executor, func, *args)
            connect_futures.append(future)
            return future

        monkeypatch.setattr(loop, "run_in_executor", capture_run_in_executor)

        with caplog.at_level("ERROR", logger="app.channels.slack"):
            await channel.start()
            assert len(connect_futures) == 1
            await asyncio.gather(*connect_futures, return_exceptions=True)
        await channel.stop()

        assert "Socket Mode connection failed" in caplog.text

    anyio.run(go)


def test_slack_socket_mode_queued_connect_does_not_target_replacement_client(monkeypatch):
    import anyio

    from app.channels.slack import SlackChannel

    clients = []

    class RecordingSocketModeClient:
        def __init__(self, *, app_token, web_client):
            self.socket_mode_request_listeners = []
            self.connect_calls = 0
            clients.append(self)

        def connect(self):
            self.connect_calls += 1

        def close(self):
            pass

    slack_sdk = ModuleType("slack_sdk")
    slack_sdk.WebClient = MagicMock
    socket_mode = ModuleType("slack_sdk.socket_mode")
    socket_mode.SocketModeClient = RecordingSocketModeClient
    response = ModuleType("slack_sdk.socket_mode.response")
    response.SocketModeResponse = object
    monkeypatch.setitem(sys.modules, "slack_sdk", slack_sdk)
    monkeypatch.setitem(sys.modules, "slack_sdk.socket_mode", socket_mode)
    monkeypatch.setitem(sys.modules, "slack_sdk.socket_mode.response", response)

    async def go():
        channel = SlackChannel(
            bus=MessageBus(),
            config={
                "bot_token": "xoxb-operator",
                "app_token": "xapp-token",
                "bot_user_id": "UBOT",
                "connection_repo": MagicMock(),
            },
        )
        queued_callbacks = []
        loop = asyncio.get_running_loop()

        real_run_in_executor = loop.run_in_executor

        def queue_run_in_executor(executor, func, *args):
            # Hold back only the connect; stop() offloads close() through the
            # same executor path and must still run.
            if func != channel._connect_socket_mode:
                return real_run_in_executor(executor, func, *args)
            future = loop.create_future()
            queued_callbacks.append((func, args, future))
            return future

        monkeypatch.setattr(loop, "run_in_executor", queue_run_in_executor)

        await channel.start()
        stopping = asyncio.create_task(channel.stop())
        await asyncio.sleep(0)
        stale_func, stale_args, stale_future = queued_callbacks[0]
        stale_func(*stale_args)
        stale_future.set_result(None)
        await stopping
        await channel.start()

        assert len(clients) == 2
        assert len(queued_callbacks) == 2

        stale_func(*stale_args)
        assert clients[0].connect_calls == 0
        assert clients[1].connect_calls == 0

        current_func, current_args, current_future = queued_callbacks[1]
        current_func(*current_args)
        current_future.set_result(None)
        assert clients[0].connect_calls == 0
        assert clients[1].connect_calls == 1

        await channel.stop()

    anyio.run(go)


class _BlockingSocketModeClient:
    """Socket Mode stand-in whose ``close()`` blocks like the SDK's thread joins."""

    def __init__(self):
        self.close_started = threading.Event()
        self.release = threading.Event()
        self.close_calls = 0
        self.connect_calls = 0

    def connect(self):
        self.connect_calls += 1

    def close(self):
        self.close_calls += 1
        self.close_started.set()
        # Bounded so a close() run on the event loop fails the test's
        # assertions instead of deadlocking it.
        self.release.wait(timeout=2)


def test_slack_stop_closes_socket_client_off_the_event_loop():
    import anyio

    from app.channels.slack import SlackChannel

    async def go():
        channel = SlackChannel(bus=MessageBus(), config={})
        socket_client = _BlockingSocketModeClient()
        channel._socket_client = socket_client
        channel._running = True

        stop_task = asyncio.create_task(channel.stop())
        assert await asyncio.to_thread(socket_client.close_started.wait, 2)
        # close() is blocked in a worker thread, so the loop keeps running and
        # stop() is still waiting for it.
        assert not stop_task.done()
        # A connect still queued in the executor must not reopen the client
        # that is being closed.
        channel._connect_socket_mode(socket_client)
        assert socket_client.connect_calls == 0

        socket_client.release.set()
        await stop_task
        assert socket_client.close_calls == 1
        assert channel._socket_client is None

    anyio.run(go)


def test_slack_stop_retried_after_cancellation_awaits_the_same_close():
    import anyio

    from app.channels.slack import SlackChannel

    async def go():
        channel = SlackChannel(bus=MessageBus(), config={})
        socket_client = _BlockingSocketModeClient()
        channel._socket_client = socket_client
        channel._running = True

        first_stop = asyncio.create_task(channel.stop())
        assert await asyncio.to_thread(socket_client.close_started.wait, 2)
        first_stop.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first_stop

        # The Gateway retries a cancelled shutdown on the same channel. The
        # retry must wait for the close still running in the worker rather
        # than return early or start a second close.
        retry = asyncio.create_task(channel.stop())
        await asyncio.sleep(0.05)
        assert not retry.done()

        socket_client.release.set()
        await retry
        assert socket_client.close_calls == 1
        assert channel._socket_client is None

    anyio.run(go)


@pytest.mark.asyncio
@pytest.mark.parametrize("telegram", ["", "on", "off"])
async def test_slack_direct_binding_with_and_without_directory_access(tmp_path, monkeypatch, render_config, telegram):
    from pathlib import Path

    from app.channels.runtime_config_store import ChannelRuntimeConfigStore, merge_runtime_channel_configs
    from deerflow.config.app_config import AppConfig

    source = yaml.safe_load(TEMPLATE.read_text())
    source["product_pack"] = {"path": str(Path(__file__).resolve().parents[2] / "deploy/compose/examples/product")}
    rendered, _ = render_config.render_text(yaml.safe_dump(source), render_config.load_catalog(CATALOG), dict(_environ(), HARTMESH_TELEGRAM=telegram))
    document = yaml.safe_load(rendered)
    config = AppConfig.model_validate(dict(sandbox=source["sandbox"], product_pack=document["product_pack"], channel_connections=document.get("channel_connections", {})))
    path = tmp_path / "runtime.json"
    ChannelRuntimeConfigStore(path).set_provider_config("slack", {"enabled": True, "bot_token": "test", "app_token": "test"})
    channels = {}
    merge_runtime_channel_configs(channels, config.channel_connections, store=ChannelRuntimeConfigStore(path))
    import slack_sdk.socket_mode

    from app.channels.reply_locale import ReplyLocaleResolver
    from app.channels.slack import SlackChannel
    from deerflow.persistence.user.model import UserRow

    repo = await _make_repo(tmp_path)
    async with repo.session_factory.begin() as session:
        session.add(UserRow(id="alice", email="lee@example.com", display_name="Lee"))

    class Socket:
        def __init__(self, **kwargs):
            self.socket_mode_request_listeners = []
            self.live = False

        def connect(self):
            self.live = True

        def close(self):
            self.live = False

        def is_connected(self):
            return self.live

    monkeypatch.setattr(slack_sdk.socket_mode, "SocketModeClient", Socket)
    replies = asyncio.Queue()
    loop = asyncio.get_running_loop()
    web = MagicMock()
    web.chat_postMessage.side_effect = lambda **kwargs: loop.call_soon_threadsafe(replies.put_nowait, kwargs["text"])
    web.auth_test.side_effect = ValueError("refused")
    channel = SlackChannel(MessageBus(), {**channels["slack"], "connection_repo": repo, "reply_locale": ReplyLocaleResolver(repo.session_factory), "web_client_factory": lambda **kwargs: web})
    try:
        await channel.start()
        assert not channel.is_running
        web.auth_test.side_effect = None
        web.auth_test.return_value = {"user": "Sample bot", "user_id": "U2"}
        await channel.start()
        await channel.wait_for_start()
        assert channel.is_running and channel.bot_name == "Sample bot"
        for i, command in enumerate(("connect", "Connect", "/connect", "connect")):
            code = str(i) * 22
            if i < 3:
                await repo.create_oauth_state(owner_user_id="alice", provider="slack", state=code, expires_at=datetime.now(UTC) + timedelta(minutes=2))
            web.users_info.return_value = {"user": {"profile": {"display_name": "Lee A"}}}
            web.team_info.return_value = {"team": {"name": "Example workspace"}}
            if i == 2:
                web.users_info.side_effect = PermissionError()
                web.team_info.side_effect = PermissionError()
            event = {"type": "message", "channel_type": "im", "channel": "D1", "user": "U1", "text": f"{command} {code}", "ts": str(i)}
            await asyncio.to_thread(channel._handle_message_event, event, team_id="T1")
            reply = await asyncio.wait_for(replies.get(), 3)
            if i == 3:
                assert "invalid or expired" in reply
            else:
                assert "as Lee." in reply
                (row,) = await repo.list_connections("alice")
                assert row["external_account_name"] == ("Lee A" if i < 2 else None)
                assert row["workspace_name"] == ("Example workspace" if i < 2 else None)
        for name, kind in (("D1", "im"), ("C1", "channel")):
            await asyncio.to_thread(channel._handle_message_event, dict(event, channel=name, channel_type=kind, text="A question", ts=name), team_id="T1")
            inbound = await asyncio.wait_for(channel.bus.get_inbound(), 3)
            assert inbound.text == "A question" and inbound.owner_user_id == "alice" and inbound.connection_id == row["id"]
    finally:
        await channel.stop()
        await close_engine()


@pytest.mark.asyncio
async def test_slack_socket_keeps_two_accounts_through_pause_and_rotation(tmp_path, monkeypatch):
    import slack_sdk.socket_mode

    from app.channels.base import ChannelRefused
    from app.channels.service import ChannelService
    from app.channels.store import JsonChannelStore
    from deerflow.persistence.channel_runtime_configs.switches import set_switch

    class Socket:
        def __init__(self, **kwargs):
            self.on_close_listeners = []
            self.socket_mode_request_listeners = []
            self.live = False

        def connect(self):
            self.live = True

        def close(self):
            self.live = False

        def is_connected(self):
            return self.live

    async def verify(config):
        if config["app_token"] == "bad":
            raise ChannelRefused
        return "bot", "Example", "wss://example.invalid"

    monkeypatch.setattr(slack_sdk.socket_mode, "SocketModeClient", Socket)
    monkeypatch.setattr("app.channels.slack.check_sign_in", verify)
    web = MagicMock()
    web.users_info.return_value = {"user": {"profile": {"display_name": "Sample"}}}
    web.team_info.return_value = {"team": {"name": "Example workspace"}}
    repo = await _make_repo(tmp_path)
    config = {"enabled": True, "bot_token": "sample", "app_token": "first", "web_client_factory": lambda **kwargs: web}
    service = ChannelService({"slack": config}, connection_repo=repo, store=JsonChannelStore(tmp_path / "threads"))
    service.catalog_apps = {"slack"}
    service._running = True

    async def switch(enabled):
        state = await set_switch(repo.session_factory, "slack", enabled, "admin", configured=True)
        await service.refresh_switch("slack")
        return state.changed_at.timestamp()

    def event(i, stamp):
        return {"type": "message", "channel": f"D{i}", "channel_type": "im", "user": f"U{i}", "ts": str(stamp), "text": "Question"}

    try:
        assert await service._start_channel("slack", config)
        original = service.get_channel("slack")
        socket = original._socket_client
        assert socket.is_connected()
        accounts = {}
        for i in (1, 2):
            owner = f"user-{i}"
            code = str(i) * 24
            await repo.create_oauth_state(owner_user_id=owner, provider="slack", state=code, expires_at=datetime.now(UTC) + timedelta(minutes=1))
            assert await original._bind_connection_from_connect_code(event=event(i, i), team_id="T1", code=code)
            accounts[owner] = await repo.list_connections(owner)
            assert len(accounts[owner]) == 1
        paused = await switch(False)
        assert not socket.is_connected()
        web.reset_mock()
        await asyncio.to_thread(original._handle_message_event, event(1, paused), team_id="T1")
        saved = AsyncMock()
        assert not await service.configure_channel("slack", dict(config, app_token="bad"), persist=saved)
        saved.assert_not_awaited()
        assert await service.configure_channel("slack", dict(config, app_token="replacement"), persist=saved)
        saved.assert_awaited_once()
        assert service.get_channel("slack") is None
        for owner, before in accounts.items():
            assert await repo.list_connections(owner) == before
        resumed = await switch(True)
        async with asyncio.timeout(5):
            while not service._transport_running("slack"):
                await asyncio.sleep(0.01)
        current = service.get_channel("slack")
        assert current.config["app_token"] == "replacement"
        await asyncio.to_thread(current._handle_message_event, event(1, paused), team_id="T1")
        web.reactions_add.assert_not_called()
        web.chat_postMessage.assert_not_called()
        assert service.bus.inbound_queue.empty()
        for i in (1, 2):
            await asyncio.to_thread(current._handle_message_event, event(i, resumed + i), team_id="T1")
            inbound = await asyncio.wait_for(service.bus.get_inbound(), 3)
            assert inbound.owner_user_id == f"user-{i}"
            assert inbound.connection_id == accounts[inbound.owner_user_id][0]["id"]
            await service.bus.publish_outbound(OutboundMessage("slack", inbound.chat_id, "thread", f"answer-{i}", metadata=inbound.metadata, connection_id=inbound.connection_id))
            assert any(call.kwargs["text"] == f"answer-{i}" for call in web.chat_postMessage.call_args_list)
            service.bus.inbound_task_done()
    finally:
        await service.stop()
        await close_engine()
