"""A chat message is as old as its arrival, whatever its connection does before passing it on."""

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_feishu_parser import _fast_store_budgets, _GatedStore, _make_file_event, _make_text_event, _on_message_from_sdk_loop
from test_github_dispatcher import _write_agent
from test_github_dispatcher import base_dir as base_dir
from test_qq_channel import event as qq_event

from app.channels.message_bus import MessageBus
from app.channels.store import JsonChannelStore

pytestmark = pytest.mark.asyncio


class Wait:
    """Something slow in a connection, and the moment it began."""

    def __init__(self, result=None):
        self.result, self.began = result, None

    async def __call__(self, *_args, **_kwargs):
        if self.began is None:
            self.began = time.time()
        await asyncio.sleep(0.05)
        return self.result


async def test_wechat_messages_of_one_poll_came_in_together(monkeypatch):
    from app.channels.wechat import WechatChannel

    channel = WechatChannel(bus=MessageBus(), config={"bot_token": "t"})
    channel._running, download = True, Wait([])
    monkeypatch.setattr(channel, "_extract_inbound_files", download)
    monkeypatch.setattr(channel, "_ensure_authenticated", AsyncMock(return_value=True))
    messages = [{"message_type": 1, "message_id": n, "from_user_id": "ann", "item_list": [{"type": 1, "text_item": {"text": f"message {n}"}}]} for n in (1, 2)]
    polls = iter([{"ret": 0, "msgs": messages}])

    async def poll(*_args, **_kwargs):
        try:
            return next(polls)
        except StopIteration:
            channel._running = False
            return {"ret": 0}

    monkeypatch.setattr(channel, "_request_json", poll)
    await channel._poll_loop()
    first, second = channel.bus.get_inbound_nowait(), channel.bus.get_inbound_nowait()
    assert first.created_at == second.created_at <= download.began


async def test_a_feishu_file_is_as_old_as_its_arrival_when_the_store_answers_late(monkeypatch, tmp_path):
    from unittest.mock import MagicMock

    from app.channels.feishu import FeishuChannel

    _fast_store_budgets(monkeypatch)
    monkeypatch.setattr("app.channels.feishu.FEISHU_INBOUND_BATCH_WINDOW_SECONDS", 0.05)
    gate = asyncio.Event()
    channel = FeishuChannel(MessageBus(), {"app_id": "t", "app_secret": "t", "channel_store": _GatedStore(JsonChannelStore(path=tmp_path / "store.json"), gate)})
    channel._add_reaction, channel._ensure_running_card_started = AsyncMock(), MagicMock()
    # A single file outside a thread waits for others. It asks the store nothing itself, so a
    # reply that does stands before it in the same chat.
    await _on_message_from_sdk_loop(channel, _make_text_event("answer", message_id="reply", root_id="root", parent_id="card"))
    before = time.time()
    await _on_message_from_sdk_loop(channel, _make_file_event("file", message_id="file"))
    arrived = time.time()
    await asyncio.sleep(0.05)
    gate.set()
    messages = [await asyncio.wait_for(channel.bus.get_inbound(), 5) for _ in range(2)]
    [file] = [message for message in messages if message.files]
    assert before <= file.created_at <= arrived
    await channel._close_and_drain_threadsafe_futures()


async def test_a_qq_message_does_not_get_younger_in_the_line_behind_another(monkeypatch):
    from app.channels import qq

    channel = qq.QQChannel(bus=MessageBus(), config={"app_id": "app1", "client_secret": "t"})
    lookup = Wait()
    monkeypatch.setattr(qq, "attach_connection_identity", lookup)

    async def frames():
        for number in (1, 2):
            yield json.dumps(qq_event(message_id=f"message{number}"))

    await channel._read_frames(frames(), asyncio.Event())
    worker = asyncio.create_task(channel._consume_events())
    await asyncio.wait_for(channel._events.join(), 5)
    worker.cancel()
    for _ in range(2):
        assert channel.bus.get_inbound_nowait().created_at <= lookup.began
    await channel.stop()


async def test_a_buzz_message_is_older_than_the_check_for_a_repeat(monkeypatch):
    pytest.importorskip("coincurve")
    from test_buzz_channel import _event as buzz_event
    from test_buzz_channel import _started as buzz_channel

    channel, captured = buzz_channel()
    check = Wait(False)
    monkeypatch.setattr(channel, "_seen_events", SimpleNamespace(aseen=check, arecord=AsyncMock()))
    await channel.handle_relay_frame(json.dumps(["EVENT", "sub1", buzz_event()]))
    assert captured[0].created_at <= check.began


@pytest.mark.parametrize("own_app", [False, True])
async def test_a_slack_message_in_a_channel_is_older_than_the_look_for_codes(monkeypatch, own_app):
    from app.channels.slack import SlackChannel
    from app.channels.slack_intake import SlackIntake

    config = {"bot_token": "xoxb-t", "app_token": "xapp-t"}
    channel = SlackChannel(bus=MessageBus(), config=config)
    channel._running, channel._loop = True, asyncio.get_running_loop()
    channel._open_threadsafe_future_intake()
    look = Wait()
    monkeypatch.setattr(channel, "_tie_posted_codes", look)
    monkeypatch.setattr(channel, "_posted_codes", lambda _text: (["a-code"], False))
    monkeypatch.setattr(channel, "_add_reaction", lambda *_args: None)
    monkeypatch.setattr(channel, "_send_running_reply", lambda *_args: None)
    event = {"type": "app_mention", "channel": "C1", "channel_type": "channel", "user": "U1", "text": "hello", "ts": f"{time.time():.6f}"}
    if own_app:
        channel.team_id, channel.config["intake"] = "T1", SlackIntake()
        await channel._take_in(event, AsyncMock())
    else:
        channel._handle_message_event(event, team_id="T1")
    message = await asyncio.wait_for(channel.bus.get_inbound(), 5)
    assert message.created_at <= look.began
    await channel._close_and_drain_threadsafe_futures()


async def test_an_event_on_github_has_one_time_for_every_agent(base_dir, monkeypatch):
    from app.gateway.github import dispatcher

    for name in ("writer", "reviewer"):
        _write_agent(base_dir, "default", name, {"name": name, "github": {"bindings": [{"repo": "a/b", "triggers": {"issues": {"actions": ["opened"]}}}]}})
    began, read = [], dispatcher.build_github_agent_registry

    def slow_read():
        began.append(time.time())
        time.sleep(0.05)
        return read()

    monkeypatch.setattr(dispatcher, "build_github_agent_registry", slow_read)
    bus = MessageBus()
    await dispatcher.fanout_event(
        bus,
        "issues",
        "delivery",
        {
            "action": "opened",
            "issue": {"number": 7, "user": {"login": "ann"}, "author_association": "OWNER", "title": "Bug", "body": "Details"},
            "repository": {"full_name": "a/b"},
            "sender": {"login": "ann"},
        },
    )
    first, second = bus.get_inbound_nowait(), bus.get_inbound_nowait()
    assert first.created_at == second.created_at <= began[0]


async def test_telegram_messages_do_not_wait_behind_the_welcome(monkeypatch):
    import warnings

    from telegram import Chat, Message, MessageEntity, Update, User

    from app.channels.telegram import TelegramChannel

    may_reply, replied = asyncio.Event(), asyncio.Event()

    async def slow_welcome(_channel, _update, _context):
        await may_reply.wait()
        replied.set()

    monkeypatch.setattr(TelegramChannel, "_cmd_start", slow_welcome)
    monkeypatch.setattr(TelegramChannel, "_run_polling", lambda _channel: None)
    channel = TelegramChannel(bus=MessageBus(), config={"bot_token": "456:t"})
    await channel.start()
    application = channel._application
    application._initialized, application.bot._bot_user = True, User(456, "Bot", True, username="fixture_bot")
    from datetime import UTC, datetime

    message = Message(5, datetime.now(UTC), Chat(42, "private"), from_user=User(42, "Ann", False), text="/start", entities=[MessageEntity("bot_command", 0, 6)])
    message.set_bot(application.bot)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        await asyncio.wait_for(application.process_update(Update(1, message=message)), 2)
    assert not replied.is_set()
    may_reply.set()
    await asyncio.wait_for(replied.wait(), 2)
    channel._running = False
