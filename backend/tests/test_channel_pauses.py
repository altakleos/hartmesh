"""Admission and delivery across an installation-wide pause."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock

import pytest

from app.channels.message_bus import MessageBus, OutboundMessage
from app.channels.slack import SlackChannel
from deerflow.persistence.channel_runtime_configs.switches import ChannelSwitch

RESUMED = datetime(2026, 4, 4, 12, tzinfo=UTC)


def slack():
    return SlackChannel(MessageBus(), {"bot_token": "synthetic", "app_token": "synthetic"})


@pytest.mark.parametrize("sent", [RESUMED, RESUMED.timestamp(), str(RESUMED.timestamp()), RESUMED.timestamp() * 1000, RESUMED.isoformat()])
def test_accepts_current_messages_across_timestamp_formats(sent):
    channel = slack()
    channel.set_switch(ChannelSwitch(True, "admin", RESUMED))
    assert channel.accepts_message(sent)
    assert not channel.accepts_message(RESUMED.timestamp() - 1)
    assert not channel.accepts_message((RESUMED.timestamp() - 1) * 1000)
    assert not channel.accepts_message("2026-04-04T11:59:59Z")


def test_replayed_slack_event_cannot_trigger_binding_or_reaction():
    channel = slack()
    channel.set_switch(ChannelSwitch(True, "admin", RESUMED))
    channel._extract_inbound_files = Mock(return_value=[])
    channel._handle_message_event({"type": "message", "ts": str(RESUMED.timestamp() - 1), "channel": "D1", "user": "U1", "text": "hello"})
    channel._extract_inbound_files.assert_not_called()


@pytest.mark.asyncio
async def test_reply_started_before_pause_is_not_forwarded_after_restart():
    old = slack()
    old.send = AsyncMock()
    incoming = old._make_inbound("D1", "U1", "question")
    late = OutboundMessage("slack", "D1", "thread", "late", metadata=incoming.metadata)
    old.retire_transport()
    await old._on_outbound(late)
    old.send.assert_not_awaited()
    assert not old.accepts_message(None)
    restarted = slack()
    restarted.set_switch(ChannelSwitch(True, "admin", RESUMED))
    restarted.send = AsyncMock()
    await restarted._on_outbound(late)
    restarted.send.assert_not_awaited()
    msg = restarted._make_inbound("D1", "U1", "another question")
    current = OutboundMessage("slack", "D1", "thread", "current", metadata=msg.metadata)
    await restarted._on_outbound(current)
    restarted.send.assert_awaited_once_with(current)


@pytest.mark.asyncio
async def test_two_services_retire_slack_and_ignore_queued_messages(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app.channels.service import ChannelService
    from app.channels.store import JsonChannelStore
    from deerflow.persistence.channel_runtime_configs import switches

    states = {}
    monkeypatch.setattr(switches, "current", AsyncMock(return_value=states))
    services = []
    for i in range(2):
        repo = SimpleNamespace(session_factory=object())
        service = ChannelService({"slack": {"enabled": True}}, store=JsonChannelStore(tmp_path / str(i)), connection_repo=repo)
        service.catalog_apps = {"slack"}
        service._running = True
        service._watch_app = Mock()
        service.manager._get_bound_identity_rejection = AsyncMock(return_value=None)
        service.manager._handle_chat = AsyncMock()
        transport = slack()
        transport.stop = AsyncMock()
        service._channels["slack"] = transport
        services.append((service, transport))

    message = services[0][1]._make_inbound("D1", "U1", "before")
    states["slack"] = ChannelSwitch(False, "admin", RESUMED)
    for service, transport in services:
        await service.refresh_switch("slack")
        transport.stop.assert_awaited_once()
        assert "slack" not in service._channels
        assert not transport.accepts_message(None)
        assert not service._wants_transport("slack")
        assert not await service._start_channel("slack", {"enabled": True})
        await service.manager._dispatch_message(message)
        service.manager._handle_chat.assert_not_awaited()

    states["slack"] = ChannelSwitch(True, "admin", RESUMED)
    for service, _ in services:
        await service.refresh_switch("slack")
        assert service._wants_transport("slack")
        service._watch_app.assert_called_with("slack")
        await service.manager._dispatch_message(message)
        service.manager._handle_chat.assert_not_awaited()
        fresh = slack()
        fresh.set_switch(states["slack"])
        await service.manager._dispatch_message(fresh._make_inbound("D1", "U1", "after"))
        service.manager._handle_chat.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("checks", [[False], [True, False], [RuntimeError()]])
async def test_notification_blocked_before_or_during_delivery(checks):
    from app.scheduler.notification_delivery import NotificationDeliveryWorker

    repo = AsyncMock()
    repo.is_active_claim.return_value = True
    channel = Mock(is_running=True, send_notification_for_owner=AsyncMock())
    allowed = AsyncMock(side_effect=checks)
    worker = NotificationDeliveryWorker(delivery_repo=repo, resolve_channel=lambda _: channel, delivery_allowed=allowed)
    await worker._deliver({"provider": "wecom", "id": "queued", "claim_token": "claim", "created_at": RESUMED, "payload": {}})
    allowed.assert_awaited_with("wecom", RESUMED)
    assert allowed.await_count == len(checks)
    channel.send_notification_for_owner.assert_not_awaited()
    repo.mark_failed.assert_awaited_once()
    result = repo.mark_failed.await_args.kwargs
    assert result["claim_token"] == "claim"
    if isinstance(checks[0], Exception):
        assert result["count_attempt"] is False
    else:
        assert result["terminal"] is True


@pytest.mark.asyncio
async def test_slack_retirement_during_backoff_stops_upload_and_reaction(monkeypatch, tmp_path):
    from test_slack_send_retry_after import _api_error

    from app.channels.message_bus import ResolvedAttachment

    for upload in (False, True):
        channel = slack()
        web = channel._web_client = Mock()
        operation = web.files_upload_v2 if upload else web.chat_postMessage
        operation.side_effect = [_api_error(429, {"Retry-After": "1"}), {}]

        async def pause(delay):
            channel.retire_transport()

        monkeypatch.setattr("app.channels.slack.asyncio.sleep", pause)
        msg = OutboundMessage("slack", "D1", "thread", "answer", thread_ts="1")
        if upload:
            path = tmp_path / "demo.txt"
            path.write_bytes(b"demo")
            assert not await channel.send_file(msg, ResolvedAttachment("/outputs/demo.txt", path, path.name, "text/plain", 4, False))
        else:
            from app.channels.base import ChannelUnavailable

            with pytest.raises(ChannelUnavailable):
                await channel.send(msg)
        assert operation.call_count == 1
        web.reactions_add.assert_not_called()


@pytest.mark.asyncio
async def test_paused_qq_checks_new_keys_without_opening_listener(monkeypatch, tmp_path):
    from app.channels.qq import QQAPIError, QQChannel
    from app.channels.service import ChannelService
    from app.channels.store import JsonChannelStore

    config = {"enabled": True, "app_id": "sample", "client_secret": "old"}
    service = ChannelService({"qq": config}, store=JsonChannelStore(tmp_path / "channels"))
    service.catalog_apps = {"qq"}
    service.manager.app_switches["qq"] = ChannelSwitch(False, "admin", RESUMED)
    probe = AsyncMock(side_effect=[QQAPIError("refused"), {"url": "wss://api.sgroup.qq.com/websocket"}])
    monkeypatch.setattr(QQChannel, "_setup_transport", AsyncMock())
    monkeypatch.setattr(QQChannel, "_api_request", probe)
    listener = AsyncMock()
    monkeypatch.setattr(QQChannel, "_listen", listener)
    persist = AsyncMock()
    assert not await service.configure_channel("qq", dict(config, client_secret="wrong"), persist=persist)
    persist.assert_not_awaited()
    assert service._config["qq"] == config
    assert await service.configure_channel("qq", dict(config, client_secret="changed"), persist=persist)
    persist.assert_awaited_once()
    assert probe.await_count == 2
    listener.assert_not_awaited()


@pytest.mark.asyncio
async def test_slow_or_failed_stop_does_not_hold_another_switch(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from app.channels.service import ChannelService
    from app.channels.store import JsonChannelStore
    from deerflow.persistence.channel_runtime_configs import switches

    repo = SimpleNamespace(session_factory=object())
    service = ChannelService({}, store=JsonChannelStore(tmp_path / "switches"), connection_repo=repo)
    service.catalog_apps = ("slack", "qq")
    paused = ChannelSwitch(False, "admin", RESUMED)
    monkeypatch.setattr(switches, "current", AsyncMock(return_value={"slack": paused, "qq": paused}))
    entered, done = asyncio.Event(), asyncio.Event()

    async def stuck():
        entered.set()
        await done.wait()
        raise RuntimeError("close failed")

    first, second = slack(), slack()
    service._channels.update(slack=first, qq=second)
    first.stop = stuck
    second.stop = AsyncMock()
    pending = asyncio.create_task(service.refresh_switch())
    try:
        await asyncio.wait_for(entered.wait(), 2)
        assert not second.accepts_message(None)
    finally:
        done.set()
        await pending
    assert service._channels == {"slack": first}
    first.stop = AsyncMock()
    await service.refresh_switch()
    assert not service._channels
