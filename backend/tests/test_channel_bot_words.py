"""The sentences a channel bot writes itself, and when it writes them."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.schema import DropSchema
from support.postgres import asyncpg_test_url

from app.channels.message_bus import CHANNEL_ANSWER_METADATA_KEY, InboundMessage, MessageBus, OutboundMessage
from app.channels.reply_locale import ReplyLocaleResolver, connect_reply_text
from deerflow.persistence.channel_connections import ChannelConnectionRepository, ChannelCredentialCipher
from deerflow.persistence.engine import close_engine, get_engine, get_session_factory, init_engine

CODE = "Aa0_Bb1-Cc2_Dd3-Ee4_Ff"  # 22 synthetic characters, the shape of a real one
NOT_IN_A_CHANNEL = "Nothing is connected. Send this to me as a direct message, not in a channel."
NOT_IN_A_CHANNEL_ZH = "未连接任何账号。请通过私信发送给我，不要发到频道中。"
REPLY_DIRECT = "Reply in this thread to go on. A new message starts a new conversation."
REPLY_CHANNEL = "To go on, reply in this thread and mention <@UBOT> again. A new message starts a new conversation."


def _new_repo() -> ChannelConnectionRepository:
    return ChannelConnectionRepository(get_session_factory(), cipher=ChannelCredentialCipher.from_key("words-key"))


@pytest.fixture(params=["sqlite", "postgres"])
async def repo(tmp_path, request):
    schema = None
    if request.param == "postgres":
        uri = os.environ.get("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("requires TEST_POSTGRES_URI")
        schema = f"bot_words_{uuid4().hex}"
        await init_engine("postgres", url=asyncpg_test_url(uri), postgres_schema=schema)
    else:
        await init_engine("sqlite", url=f"sqlite+aiosqlite:///{tmp_path / 'words.db'}", sqlite_dir=str(tmp_path))
    try:
        yield _new_repo()
    finally:
        if schema:
            async with get_engine().begin() as connection:
                await connection.execute(DropSchema(schema, cascade=True))
        await close_engine()


async def _issue(repo, provider: str, *, owner: str = "owner-1", code: str = CODE) -> None:
    await repo.create_oauth_state(owner_user_id=owner, provider=provider, state=code, expires_at=datetime.now(UTC) + timedelta(minutes=5))


async def _confirm(repo, provider: str, account: str, workspace: str = "T1"):
    return await repo.confirm_binding(provider=provider, state=CODE, external_account_id=account, workspace_id=workspace)


async def _connect(repo, provider: str, account: str, workspace: str, owner: str = "owner-1") -> dict:
    return await repo.upsert_connection(owner_user_id=owner, provider=provider, external_account_id=account, workspace_id=workspace)


def _locale(value: str) -> ReplyLocaleResolver:
    return ReplyLocaleResolver(default_locale=value)


async def _settle(predicate) -> None:
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(0.01)


# -- the code a channel has seen ---------------------------------------------


@pytest.mark.anyio
async def test_a_posted_code_serves_its_sender_alone(repo):
    await _issue(repo, "slack")
    await repo.reserve_binding_code(provider="slack", state=CODE, workspace_id="T1", external_account_id="U-poster")

    assert await _confirm(repo, "slack", "U-other") is None
    assert await repo.list_connections("owner-1") == []
    assert await _confirm(repo, "slack", "U-poster") is not None


@pytest.mark.anyio
async def test_a_second_account_cannot_take_a_posted_code_over(repo):
    await _issue(repo, "slack")
    await repo.reserve_binding_code(provider="slack", state=CODE, workspace_id="T1", external_account_id="U-first")
    await repo.reserve_binding_code(provider="slack", state=CODE, workspace_id="T1", external_account_id="U-second")

    assert await _confirm(repo, "slack", "U-second") is None
    assert await _confirm(repo, "slack", "U-first") is not None


@pytest.mark.anyio
async def test_two_accounts_posting_at_once_leave_the_code_with_one(repo):
    await _issue(repo, "slack")
    await asyncio.gather(*(_new_repo().reserve_binding_code(provider="slack", state=CODE, workspace_id="T1", external_account_id=account) for account in ("U-a", "U-b")))

    results = [await _confirm(repo, "slack", account) for account in ("U-a", "U-b")]

    assert sum(result is not None for result in results) == 1


# -- Slack -------------------------------------------------------------------


def _slack(repo, *, locale: str = "en-US", requires: bool = True):
    from app.channels.slack import SlackChannel

    channel = SlackChannel(
        bus=MessageBus(),
        config={"connection_repo": repo, "reply_locale": _locale(locale), "requires_connection": requires},
    )
    channel._bot_user_id = "UBOT"
    channel._web_client = MagicMock()
    channel._web_client_factory = MagicMock(return_value=channel._web_client)
    channel._running = True
    channel._loop = asyncio.get_running_loop()
    channel._open_threadsafe_future_intake()
    return channel


def _posted(channel) -> list[str]:
    return [call.kwargs["text"] for call in channel._web_client.chat_postMessage.call_args_list]


def _event(text: str, *, kind: str = "message", channel_type: str | None = "channel", user: str = "U-poster") -> dict:
    event = {"type": kind, "user": user, "channel": "D1" if channel_type == "im" else "C1", "ts": "1710000000.000100", "text": text}
    if channel_type:
        event["channel_type"] = channel_type
    return event


@pytest.mark.anyio
@pytest.mark.parametrize(
    "event",
    [
        _event(f"connect {CODE}"),
        _event(f"/connect {CODE}"),
        _event(f"<@UBOT> connect {CODE}", kind="app_mention", channel_type=None),
        _event(f"<@UBOT> /connect {CODE}", kind="app_mention", channel_type=None),
        _event(f"connect {CODE}", channel_type="group"),
    ],
    ids=["bare", "slash", "mention-bare", "mention-slash", "private-channel"],
)
async def test_slack_connecting_message_in_a_channel_connects_nothing(repo, event, caplog):
    await _issue(repo, "slack")
    channel = _slack(repo)

    with caplog.at_level(logging.DEBUG, logger="app.channels"):
        channel._handle_message_event(event, team_id="T1")
        await _settle(lambda: channel._web_client.chat_postMessage.called)

    assert _posted(channel) == [NOT_IN_A_CHANNEL]
    assert channel.bus.inbound_queue.empty()
    assert await repo.list_connections("owner-1") == []
    assert CODE not in caplog.text
    assert await _confirm(repo, "slack", "U-other") is None
    assert await _confirm(repo, "slack", "U-poster") is not None


@pytest.mark.anyio
async def test_slack_same_account_then_connects_directly(repo):
    await _issue(repo, "slack")
    channel = _slack(repo)
    channel._handle_message_event(_event(f"connect {CODE}"), team_id="T1")
    await _settle(lambda: channel._web_client.chat_postMessage.called)

    channel._handle_message_event(_event(f"connect {CODE}", channel_type="im"), team_id="T1")
    await _settle(lambda: channel._web_client.chat_postMessage.call_count == 2)

    assert [row["external_account_id"] for row in await repo.list_connections("owner-1")] == ["U-poster"]


@pytest.mark.anyio
async def test_slack_channel_answer_is_in_the_default_language_for_a_stranger(repo):
    await _issue(repo, "slack")
    channel = _slack(repo, locale="zh-CN")

    channel._handle_message_event(_event(f"connect {CODE}"), team_id="T1")
    await _settle(lambda: channel._web_client.chat_postMessage.called)

    assert _posted(channel) == [NOT_IN_A_CHANNEL_ZH]


@pytest.mark.anyio
async def test_slack_that_no_longer_accepts_messages_stays_silent(repo):
    await _issue(repo, "slack")
    channel = _slack(repo)
    channel.retire_transport()

    channel._handle_message_event(_event(f"connect {CODE}"), team_id="T1")
    await asyncio.sleep(0.1)

    channel._web_client.chat_postMessage.assert_not_called()


@pytest.mark.anyio
async def test_slack_says_nothing_about_work_to_an_account_without_a_connection(repo):
    channel = _slack(repo)

    channel._handle_message_event(_event("hello", channel_type="im"), team_id="T1")
    await _settle(lambda: not channel.bus.inbound_queue.empty())

    channel._web_client.chat_postMessage.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize(("locale", "expected"), [("en-US", "Working on it..."), ("zh-CN", "正在处理…")])
async def test_slack_says_it_is_working_to_a_connected_account_first(repo, locale, expected):
    await _connect(repo, "slack", "U-poster", "T1")
    channel = _slack(repo, locale=locale)
    queued_when_posted = []
    channel._web_client.chat_postMessage.side_effect = lambda **_: queued_when_posted.append(channel.bus.inbound_queue.qsize())

    channel._handle_message_event(_event("hello", channel_type="im"), team_id="T1")
    await _settle(lambda: not channel.bus.inbound_queue.empty())

    assert _posted(channel) == [f":hourglass_flowing_sand: {expected}"]
    assert queued_when_posted == [0]


# -- how to continue, below an answer ---------------------------------------


def _answer(connection_id: str, *, chat_id: str = "D1", marked: bool = True) -> OutboundMessage:
    return OutboundMessage(
        channel_name="slack",
        chat_id=chat_id,
        thread_id="t",
        text="An answer",
        thread_ts="1.1",
        connection_id=connection_id,
        owner_user_id="owner-1",
        metadata={CHANNEL_ANSWER_METADATA_KEY: True} if marked else {},
    )


@pytest.mark.anyio
@pytest.mark.parametrize(("chat_id", "sentence"), [("D1", REPLY_DIRECT), ("C1", REPLY_CHANNEL), ("G1", REPLY_CHANNEL)])
async def test_slack_first_answer_says_once_how_to_go_on(repo, chat_id, sentence):
    connection = await _connect(repo, "slack", "U-poster", "T1")
    channel = _slack(repo)

    await channel.send(_answer(connection["id"], chat_id=chat_id, marked=False))
    await channel.send(_answer(connection["id"], chat_id=chat_id))
    await channel.send(_answer(connection["id"], chat_id=chat_id))
    # A restarted Gateway has nothing but the database.
    restarted = _slack(_new_repo())
    await restarted.send(_answer(connection["id"], chat_id=chat_id))
    await _connect(repo, "slack", "U-poster", "T1")
    await restarted.send(_answer(connection["id"], chat_id=chat_id))

    assert _posted(channel) == ["An answer", f"An answer\n\n{sentence}", "An answer"]
    assert _posted(restarted) == ["An answer", "An answer"]


@pytest.mark.anyio
async def test_slack_answer_that_was_not_delivered_keeps_the_sentence_for_the_next(repo):
    connection = await _connect(repo, "slack", "U-poster", "T1")
    channel = _slack(repo)
    channel._web_client.chat_postMessage.side_effect = RuntimeError("down")
    with pytest.raises(RuntimeError):
        await channel.send(_answer(connection["id"]), _max_retries=1)

    channel._web_client.chat_postMessage.side_effect = None
    await channel.send(_answer(connection["id"]))

    assert _posted(channel)[-1] == f"An answer\n\n{REPLY_DIRECT}"


@pytest.mark.anyio
async def test_an_app_without_a_thread_per_conversation_never_says_it(repo):
    from app.channels.telegram import TelegramChannel

    connection = await _connect(repo, "telegram", "42", "42")
    channel = TelegramChannel(bus=MessageBus(), config={"bot_token": "t", "connection_repo": repo})
    bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=1)))
    channel._application = SimpleNamespace(bot=bot)

    answer = _answer(connection["id"], chat_id="42")
    answer.channel_name = "telegram"
    answer.thread_ts = None
    await channel.send(answer)

    assert [call.kwargs["text"] for call in bot.send_message.await_args_list] == ["An answer"]


# -- the other adapters ------------------------------------------------------


def _inbound(channel_name: str, *, connected: bool, **metadata) -> InboundMessage:
    return InboundMessage(
        channel_name=channel_name,
        chat_id="1",
        user_id="u",
        text="hello",
        connection_id="c" if connected else None,
        owner_user_id="owner-1" if connected else None,
        metadata=metadata,
    )


@pytest.mark.anyio
@pytest.mark.parametrize(("connected", "requires", "said"), [(False, True, False), (True, True, True), (False, False, True)])
async def test_telegram_says_it_is_working_only_to_a_sender_it_serves(connected, requires, said):
    from app.channels.telegram import TelegramChannel

    channel = TelegramChannel(bus=MessageBus(), config={"bot_token": "t", "requires_connection": requires, "reply_locale": _locale("zh-CN")})
    bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=1)))
    channel._application = SimpleNamespace(bot=bot)

    await channel._process_incoming_with_reply("1", 7, _inbound("telegram", connected=connected))

    assert [call.kwargs["text"] for call in bot.send_message.await_args_list] == (["正在处理…"] if said else [])


@pytest.mark.anyio
@pytest.mark.parametrize("connected", [False, True])
async def test_dingtalk_says_it_is_working_only_to_a_connected_sender(connected):
    from app.channels.dingtalk import DingTalkChannel

    channel = DingTalkChannel(bus=MessageBus(), config={"requires_connection": True, "reply_locale": _locale("zh-CN")})
    channel._send_text_message_to_user = AsyncMock()
    channel._attach_connection_identity = AsyncMock(return_value=_inbound("dingtalk", connected=connected, sender_staff_id="s"))

    await channel._prepare_inbound("1", _inbound("dingtalk", connected=False))

    assert [call.args[2] for call in channel._send_text_message_to_user.await_args_list] == (["\u23f3 正在处理…"] if connected else [])


@pytest.mark.anyio
@pytest.mark.parametrize(("connected", "configured", "expected"), [(False, None, None), (True, None, "正在处理…"), (True, "One moment", "One moment")])
async def test_wecom_says_it_is_working_only_to_a_connected_sender(connected, configured, expected):
    from app.channels.wecom import WeComChannel

    channel = WeComChannel(bus=MessageBus(), config={"requires_connection": True, "reply_locale": _locale("zh-CN")})
    channel._working_message = configured
    channel._ws_client = SimpleNamespace(reply_stream=AsyncMock())

    async def attach(inbound):
        if connected:
            inbound.connection_id, inbound.owner_user_id = "c", "owner-1"
        return inbound

    channel._attach_connection_identity = attach
    await channel._publish_ws_inbound({"body": {"msgid": "m", "from": {"userid": "u"}, "chattype": "single"}}, "hello")

    assert [call.args[2] for call in channel._ws_client.reply_stream.await_args_list] == ([expected] if expected else [])


# -- WeChat, which already connects only directly ----------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("text", [f"/connect {CODE}", f"connect {CODE}"], ids=["slash", "bare"])
async def test_wechat_connecting_message_in_a_group_ties_the_code(repo, text):
    from app.channels.wechat import WechatChannel

    await _issue(repo, "wechat")
    channel = WechatChannel(bus=MessageBus(), config={"connection_repo": repo, "bot_token": "t"})
    channel._send_connection_reply = AsyncMock()

    await channel._handle_update({"message_type": 1, "from_user_id": "w-poster", "group_id": "g", "context_token": "ctx", "item_list": [{"type": 1, "text_item": {"text": text}}]})

    channel._send_connection_reply.assert_awaited_once_with("w-poster", "ctx", NOT_IN_A_CHANNEL)
    assert channel.bus.inbound_queue.empty()
    assert await _confirm(repo, "wechat", "w-other", "w-other") is None
    assert await _confirm(repo, "wechat", "w-poster", "w-poster") is not None


# -- the refusal, and which channels need a connection -------------------------


def _manager(locale: str, **kwargs):
    from app.channels.manager import ChannelManager

    manager = ChannelManager(bus=MessageBus(), store=MagicMock(), require_bound_identity=True, reply_locale=_locale(locale), **kwargs)
    sent: list[OutboundMessage] = []

    async def capture(msg):
        sent.append(msg)

    manager.bus.subscribe_outbound(capture)
    return manager, sent


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("channel_name", "locale", "expected"),
    [
        ("slack", "en-US", "This Slack account is not connected to HartMesh yet. In HartMesh, open Settings, then Channels, then Slack, and press Connect. Then write to me again."),
        ("feishu", "zh-CN", "此飞书账号尚未连接到 HartMesh。请在 HartMesh 中依次打开“设置”、“渠道”、“飞书”，然后按“连接”。完成后再给我发消息。"),
    ],
)
async def test_an_unconnected_sender_reads_how_to_connect(channel_name, locale, expected, monkeypatch):
    monkeypatch.delenv("DEER_FLOW_AUTH_DISABLED", raising=False)
    manager, sent = _manager(locale)

    await manager._handle_chat(InboundMessage(channel_name=channel_name, chat_id="1", user_id="u", text="hi"))

    assert [message.text for message in sent] == [expected]


def test_the_manager_says_which_channels_need_a_connection(monkeypatch):
    from app.channels.manager import ChannelManager

    monkeypatch.delenv("DEER_FLOW_AUTH_DISABLED", raising=False)
    assert _manager("en-US")[0].requires_connection("slack")
    open_manager = ChannelManager(bus=MessageBus(), store=MagicMock(), catalog_apps=frozenset({"telegram"}))
    assert not open_manager.requires_connection("slack")
    assert open_manager.requires_connection("telegram")
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "1")
    assert not _manager("en-US")[0].requires_connection("slack")
    assert open_manager.requires_connection("telegram")


def test_work_and_reply_sentences_exist_in_both_languages():
    assert connect_reply_text("reply_here", provider="slack", locale="zh-CN") == "在此消息列中回复即可继续。新消息会开始新的对话。"
    assert connect_reply_text("reply_here_channel", provider="slack", locale="zh-CN", bot="<@UBOT>") == "要继续，请在此消息列中回复并再次提及 <@UBOT>。新消息会开始新的对话。"


async def _handled(tmp_path, monkeypatch, run_result=None) -> list[OutboundMessage]:
    """What the manager publishes for a connected account's message."""
    from test_channels import _make_mock_langgraph_client

    from app.channels.store import JsonChannelStore

    monkeypatch.delenv("DEER_FLOW_AUTH_DISABLED", raising=False)
    await init_engine("sqlite", url=f"sqlite+aiosqlite:///{tmp_path / 'm.db'}", sqlite_dir=str(tmp_path))
    try:
        repo = _new_repo()
        connection = await _connect(repo, "slack", "u", "T1")
        manager, sent = _manager("en-US", connection_repo=repo)
        manager.store = JsonChannelStore(path=tmp_path / "store.json")
        manager._client = _make_mock_langgraph_client(run_result=run_result)

        await manager._handle_chat(InboundMessage(channel_name="slack", chat_id="D1", user_id="u", text="hi", thread_ts="1.1", connection_id=connection["id"], owner_user_id="owner-1", workspace_id="T1"))
        return sent
    finally:
        await close_engine()


@pytest.mark.anyio
async def test_the_answer_to_a_connected_account_is_marked(tmp_path, monkeypatch):
    sent = await _handled(tmp_path, monkeypatch)

    assert [message.metadata.get(CHANNEL_ANSWER_METADATA_KEY) for message in sent] == [True]


# -- a code anywhere in what others can read ----------------------------------

OTHER = "Zz9_Yy8-Xx7_Ww6-Vv5_Uu"


@pytest.mark.anyio
async def test_the_same_user_id_elsewhere_cannot_use_a_posted_code(repo):
    await _issue(repo, "slack")
    await repo.reserve_binding_code(provider="slack", state=CODE, workspace_id="T1", external_account_id="U-poster")

    assert await _confirm(repo, "slack", "U-poster", "T2") is None
    assert await _confirm(repo, "slack", "U-poster", "T1") is not None


@pytest.mark.anyio
@pytest.mark.parametrize(
    "text",
    [
        f"connect {CODE} <@UBOT>",
        f"connect {CODE} please",
        f"connect `{CODE}`",
        f"Connect: {CODE}.",
        f"connect _{CODE}_",
        f"please connect {CODE} now",
        f"/connect {CODE} thanks",
        f"connect <@UBOT> {CODE}",
    ],
    ids=["mention-after", "word-after", "backticks", "punctuation", "italic", "in-a-sentence", "slash", "mention-between"],
)
@pytest.mark.parametrize("kind", ["message", "app_mention"])
async def test_a_connecting_message_of_any_shape_in_a_channel_is_refused(repo, text, kind):
    await _issue(repo, "slack")
    channel = _slack(repo)

    channel._handle_message_event(_event(text, kind=kind, channel_type="channel" if kind == "message" else None), team_id="T1")
    await _settle(lambda: channel._web_client.chat_postMessage.called)

    assert _posted(channel) == [NOT_IN_A_CHANNEL]
    assert channel.bus.inbound_queue.empty()
    assert await _confirm(repo, "slack", "U-other") is None
    assert await _confirm(repo, "slack", "U-poster") is not None


@pytest.mark.anyio
@pytest.mark.parametrize("text", [f"is it this one: {CODE}?", f"{OTHER} and `{CODE}`"], ids=["alone", "second-of-two"])
async def test_a_code_in_ordinary_chat_is_tied_silently_before_the_chat_goes_on(repo, text):
    await _issue(repo, "slack")
    channel = _slack(repo, requires=False)

    channel._handle_message_event(_event(text), team_id="T1")
    await _settle(lambda: not channel.bus.inbound_queue.empty())

    assert await _confirm(repo, "slack", "U-other") is None
    assert NOT_IN_A_CHANNEL not in _posted(channel)


@pytest.mark.anyio
async def test_both_of_two_posted_codes_are_tied(repo):
    await _issue(repo, "slack")
    await _issue(repo, "slack", code=OTHER)
    channel = _slack(repo)

    channel._handle_message_event(_event(f"connect {CODE} or connect {OTHER}"), team_id="T1")
    await _settle(lambda: channel._web_client.chat_postMessage.called)

    for code in (CODE, OTHER):
        assert await repo.confirm_binding(provider="slack", state=code, external_account_id="U-other", workspace_id="T1") is None


@pytest.mark.anyio
@pytest.mark.parametrize("dropped", ["not-allowed", "broadcast"])
async def test_a_code_in_a_message_nobody_handles_is_still_tied(repo, dropped):
    await _issue(repo, "slack")
    channel = _slack(repo)
    event = _event(f"here: {CODE}")
    if dropped == "not-allowed":
        channel._allowed_users = frozenset()
    else:
        event["subtype"] = "thread_broadcast"

    channel._handle_message_event(event, team_id="T1")
    await asyncio.sleep(0.3)

    assert channel.bus.inbound_queue.empty()
    assert await _confirm(repo, "slack", "U-other") is None


@pytest.mark.parametrize("code", ["-" + "a" * 20 + "A", "_" + "b" * 20 + "Q", "C" * 21 + "g"])
def test_a_code_may_begin_or_end_with_a_formatting_character(code):
    from app.channels.commands import posted_connect_codes

    for text in (f"connect {code}", f"connect _{code}_", f"`{code}`"):
        assert code in posted_connect_codes(text)[0], text


def test_only_a_few_codes_of_one_message_are_followed():
    from app.channels.commands import MAX_POSTED_CODES, posted_connect_codes

    decoys = " ".join(f"{index:022d}" for index in range(30))
    codes, connecting = posted_connect_codes(f"{decoys} connect {CODE}")

    assert connecting and len(codes) == MAX_POSTED_CODES and CODE in codes


@pytest.mark.parametrize("unit", ["_", "-", "a", "A1", "_a-B", "a" * 21 + "_", "A" * 22 + " ", "<"], ids=["underscores", "dashes", "letters", "mixed", "mixture", "joined", "many-runs", "brackets"])
def test_reading_a_long_message_for_codes_is_quick(unit):
    from app.channels.commands import posted_connect_codes

    text = (unit * (200_000 // len(unit) + 1))[:200_000]
    began = time.process_time()

    posted_connect_codes(f"connect {text} {CODE}")

    assert time.process_time() - began < 5


@pytest.mark.parametrize("text", ["how do we connect\n" + "-" * 40, "connect my-service-to-database"], ids=["ruled-line", "service-name"])
def test_words_that_cannot_be_a_code_are_not_a_connecting_message(text):
    from app.channels.commands import posted_connect_codes

    assert posted_connect_codes(text) == ([], False)


@pytest.mark.parametrize("text", [f"connect_{CODE}", f"%20{CODE}", f"{CODE}_please", f"https://x.test/?c%3D{CODE}"], ids=["underscore", "encoded", "trailing", "address"])
def test_a_code_glued_to_other_characters_is_still_found(text):
    from app.channels.commands import posted_connect_codes

    assert CODE in posted_connect_codes(text)[0]


@pytest.mark.anyio
async def test_a_code_edited_into_a_message_is_tied_silently(repo):
    await _issue(repo, "slack")
    channel = _slack(repo)
    event = {"type": "message", "subtype": "message_changed", "channel": "C1", "channel_type": "channel", "ts": "1710000000.000200", "message": {"type": "message", "user": "U-poster", "ts": "1710000000.000100", "text": f"connect {CODE}"}}

    channel._handle_message_event(event, team_id="T1")
    await asyncio.sleep(0.3)

    channel._web_client.chat_postMessage.assert_not_called()
    assert channel.bus.inbound_queue.empty()
    assert await _confirm(repo, "slack", "U-other") is None
    assert await _confirm(repo, "slack", "U-poster") is not None


class _FailingStore:
    """A repository whose first ``failures`` reservations fail."""

    def __init__(self, repo, failures: int) -> None:
        self._repo, self.failures, self.calls = repo, failures, 0

    def __getattr__(self, name):
        return getattr(self._repo, name)

    async def reserve_binding_code(self, **kwargs):
        self.calls += 1
        if self.calls <= self.failures:
            raise RuntimeError(f"statement with {kwargs['state']}")
        await self._repo.reserve_binding_code(**kwargs)


@pytest.mark.anyio
@pytest.mark.parametrize(("failures", "tied"), [(2, True), (99, False)])
async def test_a_store_that_fails_is_tried_again_and_then_reported(repo, failures, tied, caplog, monkeypatch):
    monkeypatch.setattr("app.channels.base.POSTED_CODE_RETRY_PAUSES", (0, 0, 0))
    await _issue(repo, "slack")
    store = _FailingStore(repo, failures)
    channel = _slack(store)

    with caplog.at_level(logging.DEBUG, logger="app.channels"):
        channel._handle_message_event(_event(f"connect {CODE}"), team_id="T1")
        await _settle(lambda: channel._web_client.chat_postMessage.called)

    assert _posted(channel) == [NOT_IN_A_CHANNEL]
    assert (await _confirm(repo, "slack", "U-other") is None) is tied
    assert any(record.levelno == logging.ERROR for record in caplog.records) is not tied
    assert CODE not in caplog.text
    assert store.calls == (3 if tied else 4)


@pytest.mark.anyio
@pytest.mark.parametrize(("channel_id", "bound"), [("D1", True), ("C1", False)])
async def test_slack_tells_a_direct_message_by_its_id_too(repo, channel_id, bound):
    await _issue(repo, "slack")
    channel = _slack(repo)
    event = _event(f"/connect {CODE}", channel_type=None)
    event["channel"] = channel_id

    channel._handle_message_event(event, team_id="T1")
    await _settle(lambda: channel._web_client.chat_postMessage.called)

    assert bool(await repo.list_connections("owner-1")) is bound


@pytest.mark.anyio
async def test_one_refusal_for_a_message_that_arrives_twice(repo):
    await _issue(repo, "slack")
    channel = _slack(repo)

    channel._handle_message_event(_event(f"<@UBOT> connect {CODE}"), team_id="T1")
    channel._handle_message_event(_event(f"<@UBOT> connect {CODE}", kind="app_mention", channel_type=None), team_id="T1")
    await _settle(lambda: channel._web_client.chat_postMessage.called)
    await asyncio.sleep(0.3)

    assert _posted(channel) == [NOT_IN_A_CHANNEL]


@pytest.mark.anyio
async def test_slack_send_cancelled_midway_keeps_the_sentence_for_the_next(repo):
    connection = await _connect(repo, "slack", "U-poster", "T1")
    channel = _slack(repo)
    started, release = threading.Event(), threading.Event()

    def hang(**_):
        started.set()
        release.wait(5)

    channel._web_client.chat_postMessage.side_effect = hang
    sending = asyncio.create_task(channel.send(_answer(connection["id"])))
    await asyncio.to_thread(started.wait, 5)
    sending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await sending
    release.set()

    channel._web_client.chat_postMessage.side_effect = None
    await channel.send(_answer(connection["id"]))

    assert _posted(channel)[-1] == f"An answer\n\n{REPLY_DIRECT}"


@pytest.mark.anyio
async def test_a_long_answer_leaves_the_sentence_to_a_later_one(repo):
    connection = await _connect(repo, "slack", "U-poster", "T1")
    channel = _slack(repo)
    long = _answer(connection["id"])
    long.text = "a" * 39_950

    await channel.send(long)
    await channel.send(_answer(connection["id"]))

    assert _posted(channel) == [long.text, f"An answer\n\n{REPLY_DIRECT}"]


_QUESTION = [{"type": "ai", "content": "", "tool_calls": [{"name": "ask_clarification"}]}, {"type": "tool", "name": "ask_clarification", "content": "Which one?"}]
_FALLBACK = [{"type": "ai", "content": "No reply came.", "additional_kwargs": {"deerflow_error_fallback": True, "error_type": "empty_response"}}]


@pytest.mark.anyio
@pytest.mark.parametrize("turn", [_QUESTION, [{"type": "ai", "content": ""}], _FALLBACK], ids=["question-back", "no-response", "fallback"])
async def test_what_is_no_answer_is_not_marked(tmp_path, monkeypatch, turn):
    sent = await _handled(tmp_path, monkeypatch, {"messages": [{"type": "human", "content": "hi"}, *turn]})

    assert [message.metadata.get(CHANNEL_ANSWER_METADATA_KEY) for message in sent] == [None]
