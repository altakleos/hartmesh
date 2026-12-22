"""What each chat app adapter takes and sends around a pause of the app.

``retire_transport`` is what the service calls the moment an app is paused, so
an answer in several parts has to look again before each part, each file and
each reaction. The time an app gives a message decides whether it was written
before the app was resumed.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from test_feishu_card_delivery import card_channel as card_channel
from test_feishu_card_delivery import clarification_outbound, sent_button

from app.channels.dingtalk import DingTalkChannel
from app.channels.discord import DiscordChannel
from app.channels.feishu import FeishuChannel
from app.channels.message_bus import MessageBus, OutboundMessage, ResolvedAttachment
from app.channels.qq import MAX_TEXT_BYTES, QQChannel, _ReplyContext
from app.channels.slack import SlackChannel
from app.channels.wechat import WechatChannel
from app.channels.wecom import WeComChannel
from deerflow.persistence.channel_runtime_configs.switches import ChannelSwitch

RESUMED = datetime(2026, 4, 4, 12, tzinfo=UTC)
RESUMED_STATE = ChannelSwitch(True, "admin", RESUMED)


def attachment(tmp_path) -> ResolvedAttachment:
    path = tmp_path / "demo.txt"
    path.write_bytes(b"demo")
    return ResolvedAttachment("/outputs/demo.txt", path, path.name, "text/plain", 4, False)


def retiring(channel, result=None):
    """A provider call that succeeds while the app is paused behind it."""

    async def call(*args, **kwargs):
        channel.retire_transport()
        return result

    return AsyncMock(side_effect=call)


@pytest.mark.parametrize("unit", [1, 1_000, 1_000_000], ids=["seconds", "milliseconds", "microseconds"])
@pytest.mark.parametrize("kind", [int, str])
def test_the_unit_of_a_numeric_time_follows_from_its_size(unit, kind):
    channel = FeishuChannel(MessageBus(), {})
    channel.set_switch(RESUMED_STATE)
    second = int(RESUMED.timestamp())
    assert channel.accepts_message(kind((second + 1) * unit))
    assert not channel.accepts_message(kind((second - 1) * unit))


@pytest.mark.parametrize("sent", ["", "yesterday", "2026-04-04Tnoon", RESUMED.timestamp() * 1_000_000_000])
def test_a_time_nobody_can_read_does_not_make_a_resumed_app_deaf(sent):
    channel = QQChannel(MessageBus(), {})
    channel.set_switch(RESUMED_STATE)
    assert channel.accepts_message(sent)
    channel.set_switch(ChannelSwitch(False, "admin", RESUMED))
    assert not channel.accepts_message(sent)


@pytest.mark.asyncio
async def test_card_click_is_answered_only_when_it_was_made_after_resuming(card_channel):
    await card_channel.send(clarification_outbound(), _max_retries=1)
    button = sent_button(card_channel)
    card_channel._main_loop = asyncio.get_running_loop()
    card_channel.set_switch(RESUMED_STATE)

    def click(clicked: datetime):
        # Card callbacks carry microseconds, message events milliseconds.
        header = SimpleNamespace(create_time=str(int(clicked.timestamp() * 1_000_000)))
        action = SimpleNamespace(value=button)
        return card_channel._on_card_action(SimpleNamespace(header=header, event=SimpleNamespace(action=action, operator=SimpleNamespace(open_id="ou-originator"))))

    try:
        assert click(RESUMED - timedelta(seconds=1)) is None
        await asyncio.sleep(0)
        assert card_channel.bus.inbound_queue.empty()

        assert click(RESUMED + timedelta(seconds=1)).toast.type == "success"
        inbound = await asyncio.wait_for(card_channel.bus.get_inbound(), 2)
        card_channel.bus.inbound_task_done()
        assert inbound.text == "Alpha"
        assert card_channel.accepts_reply(OutboundMessage("feishu", "chat-1", "thread-1", "answer", metadata=inbound.metadata))
    finally:
        await card_channel._close_and_drain_threadsafe_futures()


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["om-source", None], ids=["reply", "new-card"])
async def test_feishu_sends_no_further_card_or_reaction_after_a_pause(card_channel, monkeypatch, source):
    monkeypatch.setattr("app.channels.feishu._split_card_text", lambda text: ["one", "two", "three"])
    send = retiring(card_channel, "om-card")
    monkeypatch.setattr(card_channel, "_reply_card" if source else "_create_card", send)
    card_channel._add_reaction = AsyncMock()
    await card_channel._on_outbound(OutboundMessage("feishu", "chat-1", "thread-1", "long", thread_ts=source))
    assert send.await_count == 1
    card_channel._add_reaction.assert_not_awaited()


@pytest.mark.asyncio
async def test_feishu_does_not_replace_a_card_that_failed_during_a_pause(card_channel):
    card_channel._running_card_ids["om-source"] = "om-running"

    async def fail(*args, **kwargs):
        card_channel.retire_transport()
        raise RuntimeError("closed")

    card_channel._update_card = AsyncMock(side_effect=fail)
    card_channel._reply_card = AsyncMock()
    await card_channel._on_outbound(OutboundMessage("feishu", "chat-1", "thread-1", "answer", thread_ts="om-source"))
    card_channel._reply_card.assert_not_awaited()


@pytest.mark.asyncio
async def test_feishu_reactions_check_the_pause_themselves(card_channel):
    card_channel._CreateMessageReactionRequest = card_channel._CreateMessageReactionRequestBody = card_channel._Emoji = Mock()
    card_channel.retire_transport()
    await card_channel._add_reaction("om-source", "OK")
    card_channel._api_client.im.v1.message_reaction.create.assert_not_called()


@pytest.mark.asyncio
async def test_discord_sends_no_further_part_after_a_pause():
    channel = DiscordChannel(MessageBus(), {})
    target = SimpleNamespace(send=retiring(channel))
    channel._run_on_discord_loop = lambda coro, **kwargs: coro
    channel._resolve_target = AsyncMock(return_value=target)
    text = "\n".join(["words " * 200] * 5)
    assert len(channel._split_text(text)) > 1
    await channel._on_outbound(OutboundMessage("discord", "C1", "thread", text))
    assert target.send.await_count == 1


@pytest.mark.asyncio
async def test_discord_typing_ends_with_the_state_it_began_in(monkeypatch):
    channel = DiscordChannel(MessageBus(), {})
    channel._running = True
    channel.set_switch(None)
    ticks = 0

    async def tick(delay):
        nonlocal ticks
        ticks += 1
        if ticks == 2:
            channel.set_switch(RESUMED_STATE)
        if ticks > 3:
            raise asyncio.CancelledError  # do not spin when it never ends

    monkeypatch.setattr("app.channels.discord.asyncio.sleep", tick)
    target = SimpleNamespace(typing=AsyncMock())
    task = await channel._start_typing(target, "C1")
    await asyncio.wait_for(task, 2)
    assert target.typing.await_count == 2


@pytest.mark.asyncio
async def test_dingtalk_does_not_fall_back_to_text_after_a_pause():
    channel = DingTalkChannel(MessageBus(), {"card_template_id": "template"})
    msg = OutboundMessage("dingtalk", "staff", "thread", "answer", metadata={"message_id": "m1"})
    channel._card_track_ids[channel._make_card_source_key_from_outbound(msg)] = "track"

    async def fail(*args, **kwargs):
        channel.retire_transport()
        raise RuntimeError("closed")

    channel._stream_update_card = fail
    channel._send_p2p_message = AsyncMock()
    await channel._on_outbound(msg)
    channel._send_p2p_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_qq_sends_no_further_part_after_a_pause():
    channel = QQChannel(MessageBus(), {})
    channel._replies[("c2c:one", "m1")] = _ReplyContext("/messages", time.monotonic() + 60, 4)
    channel._api_request = retiring(channel, {})
    await channel._on_outbound(OutboundMessage("qq", "c2c:one", "thread", "x" * (MAX_TEXT_BYTES * 3), thread_ts="m1"))
    assert channel._api_request.await_count == 1


@pytest.mark.asyncio
async def test_a_file_uploaded_when_the_app_is_paused_is_not_posted_or_reported(tmp_path, card_channel, monkeypatch):
    """The upload may finish; the message that shows it, and the sentence about a failed one, may not follow."""
    file = attachment(tmp_path)

    card_channel._upload_file = retiring(card_channel, "file-key")
    card_channel.send = AsyncMock()

    discord = DiscordChannel(MessageBus(), {})
    target = SimpleNamespace(send=AsyncMock())
    discord._discord_module = SimpleNamespace(File=Mock())
    discord._run_on_discord_loop = lambda coro, **kwargs: coro
    discord._resolve_target = AsyncMock(return_value=target)
    discord._read_attachment_bytes = lambda path: discord.retire_transport() or b"demo"
    discord.send = AsyncMock()

    dingtalk = DingTalkChannel(MessageBus(), {})
    dingtalk._upload_media = retiring(dingtalk, "media")
    dingtalk._get_access_token = AsyncMock()
    dingtalk.send = AsyncMock()

    wecom = WeComChannel(MessageBus(), {})
    wecom._ws_client = SimpleNamespace(reply=AsyncMock())
    wecom._ws_frames["m1"] = {"headers": {"req_id": "r1"}}
    wecom._upload_media_ws = retiring(wecom, "media")
    wecom.send = AsyncMock()

    wechat = WechatChannel(MessageBus(), {"bot_token": "synthetic"})
    wechat._context_tokens_by_thread["m1"] = "context"
    wechat._request_json = AsyncMock(return_value={"ret": 0, "upload_full_url": "https://example.invalid/upload"})
    wechat._upload_cdn_bytes = retiring(wechat, "param")
    wechat.send = AsyncMock()

    for channel in (card_channel, discord, dingtalk, wecom, wechat):
        msg = OutboundMessage(channel.name, "chat-1", "thread-1", "answer", thread_ts="m1", attachments=[file])
        await channel._on_outbound(msg)
        channel.send.assert_awaited_once()  # the text, sent before the pause

    card_channel._upload_file.assert_awaited_once()
    card_channel._api_client.im.v1.message.reply.assert_not_called()
    target.send.assert_not_awaited()
    dingtalk._upload_media.assert_awaited_once()
    dingtalk._get_access_token.assert_not_awaited()
    wecom._upload_media_ws.assert_awaited_once()
    wecom._ws_client.reply.assert_not_awaited()
    wechat._upload_cdn_bytes.assert_awaited_once()
    assert [call.args[0] for call in wechat._request_json.await_args_list] == ["/ilink/bot/getuploadurl"]


def _feishu_event(stamp):
    content = json.dumps({"text": "Question"})
    message = SimpleNamespace(create_time=stamp, chat_id="chat-1", message_id="m1", message_type="text", content=content, root_id=None, parent_id=None, thread_id=None, chat_type="p2p")
    return SimpleNamespace(event=SimpleNamespace(message=message, sender=SimpleNamespace(sender_id=SimpleNamespace(open_id="U1"))))


@pytest.mark.asyncio
@pytest.mark.parametrize("app", ["slack", "discord", "feishu", "dingtalk", "wechat", "wecom", "qq"])
async def test_each_app_hands_on_when_a_message_was_written(app, monkeypatch):
    """A pause this instance never saw is decided later, by the time the message carries."""
    seconds = RESUMED.timestamp()
    author = SimpleNamespace(bot=False, id=7, display_name="Sample")
    if app == "slack":
        channel, sent = SlackChannel(MessageBus(), {}), str(seconds)

        def deliver():
            channel._handle_message_event({"type": "message", "ts": sent, "channel": "D1", "user": "U1", "text": "Question"})
    elif app == "discord":
        channel, sent = DiscordChannel(MessageBus(), {}), RESUMED
        channel._running, channel._client, channel._discord_module = True, SimpleNamespace(user=None), SimpleNamespace(Thread=type("Thread", (), {}))
        room = SimpleNamespace(id=3, type=None, typing=AsyncMock())

        def deliver():
            return channel._on_message(SimpleNamespace(created_at=sent, author=author, guild=None, content="Question", attachments=[], channel=room, id=9))
    elif app == "feishu":
        channel, sent = FeishuChannel(MessageBus(), {}), str(int(seconds * 1000))

        def deliver():
            channel._on_message(_feishu_event(sent))
    elif app == "dingtalk":
        channel, sent = DingTalkChannel(MessageBus(), {}), int(seconds * 1000)
        channel._running = True
        message = SimpleNamespace(create_at=sent, sender_staff_id="U1", conversation_type="1", conversation_id="C1", message_id="m1", sender_nick="Sample", message_type="text", text=SimpleNamespace(content="Question"))

        def deliver():
            channel._on_chatbot_message(message)
    elif app == "wechat":
        channel, sent = WechatChannel(MessageBus(), {}), int(seconds * 1000)

        def deliver():
            return channel._handle_update({"create_time_ms": sent, "message_type": 1, "from_user_id": "U1", "item_list": [{"type": 1, "text_item": {"text": "Question"}}]})
    elif app == "wecom":
        pytest.importorskip("aibot")
        channel, sent = WeComChannel(MessageBus(), {}), int(seconds)
        channel._ws_client = SimpleNamespace(reply_stream=AsyncMock())

        def deliver():
            return channel._publish_ws_inbound({"body": {"create_time": sent, "msgid": "m1", "from": {"userid": "U1"}, "chattype": "single"}}, "Question")
    else:
        channel, sent = QQChannel(MessageBus(), {}), datetime.now(UTC).isoformat()

        def deliver():
            return channel._handle_inbound({"t": "C2C_MESSAGE_CREATE", "d": {"timestamp": sent, "id": "m1", "content": "Question", "author": {"user_openid": "U1"}}})

    channel.set_switch(None)
    made = []
    build = channel._make_inbound
    monkeypatch.setattr(channel, "_make_inbound", lambda *args, **kwargs: made.append(build(*args, **kwargs)) or made[-1])
    result = deliver()
    if result is not None:
        await result
    assert made
    reply = OutboundMessage(app, "chat", "thread", "answer", metadata=made[-1].metadata)
    written = datetime.fromisoformat(sent) if app == "qq" else RESUMED
    channel.set_switch(ChannelSwitch(True, "admin", written + timedelta(seconds=1)))
    assert not channel.accepts_reply(reply)
    channel.set_switch(ChannelSwitch(True, "admin", written - timedelta(seconds=1)))
    assert channel.accepts_reply(reply)
