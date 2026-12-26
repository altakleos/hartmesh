"""Actual command admission, owner reads, SQL, sender and Telegram SDK."""

import asyncio

import pytest
import pytest_asyncio
from _telegram_repository_test_support import db as db
from sqlalchemy import select, update
from test_telegram_agent_list_source import lists as lists
from test_telegram_bot_handlers import message, sent
from test_telegram_callback_commands import drain
from test_telegram_instance_presentation import presentation as presentation

from app.telegram_bots.commands import CallbackCommands
from app.telegram_bots.producer import OutboxSender
from app.telegram_bots.render import render_plain
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow
from deerflow.persistence.telegram_bots.model import TelegramOutboxRow

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def delivery(lists):
    e = lists
    e.services.commands = CallbackCommands(e.services)
    e.services.eligibility = e.live.authority.delivery

    async with e.db.sessions.begin() as writer:
        for row in await writer.scalars(select(TelegramOutboxRow)):
            row.state, row.skip_reason = "skipped", "superseded"
    e.sender = OutboxSender(e.services.outbox, run_id="agent-list", deliver_part=lambda **kw: e.channel.send_part(**{key: value for key, value in kw.items() if key != "link_id"}), eligibility=e.services.eligibility)
    try:
        yield e
    finally:
        await e.sender.stop()


async def offer(e, *, topic=None):
    from telegram import Update

    incoming = message(e, 1901, content="/synths")
    if topic is not None:
        raw = incoming.to_dict()
        raw["message"]["message_thread_id"] = topic
        incoming = Update.de_json(raw, e.channel.bot)
    assert await e.channel.handle_update(incoming)
    await asyncio.gather(*tuple(e.channel._ingress_tasks))
    async with e.db.sessions() as reader:
        rows = list(await reader.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.link_id == e.link.id, TelegramOutboxRow.state == "pending")))
        assert len(rows) == 1
        assert e.instance_id in {target["id"] for target in rows[0].payload["agent_list_basis"]["targets"]}
        return rows[0].id


async def test_list_replay_sends_one_owner_bound_list_with_open_link(delivery):
    e = delivery
    identity = await offer(e)
    assert await e.channel.handle_update(message(e, 1901, content="/synths"))
    e.request.enqueue("sendMessage", result=sent(e, identity=901))
    await drain(e)
    calls = [call for call in e.request.calls if call.endpoint == "sendMessage"]
    assert len(calls) == 1
    assert calls[0].parameters["text"] == "Shared with you:\nFixture employee: nothing in progress"
    assert calls[0].parameters["reply_markup"]["inline_keyboard"][0][0]["url"] == "https://t.me/instance_fixture_bot"
    assert (await e.services.outbox.get(e.link, identity)).parts[0]["state"] == "sent"


@pytest.mark.parametrize("when", ["queued", "limiter"])
async def test_lost_use_never_reaches_the_raw_sdk(delivery, when):
    e = delivery
    await offer(e)
    changed = []

    async def withdraw(*args):
        async with e.db.sessions.begin() as writer:
            await e.db.hold_every(writer, e.link.owner_user_id, None)
        changed.append(True)
        e.channel.bot.rate_limiter._short_hold_until = 0

    if when == "queued":
        await withdraw()
    else:
        limiter = e.channel.bot.rate_limiter
        limiter._sleep = withdraw
        limiter._short_hold_until = limiter._time() + 10
    e.request.enqueue("sendMessage", result=sent(e, identity=901))
    await drain(e)
    assert changed
    assert not [call for call in e.request.calls if call.endpoint == "sendMessage"]


async def test_obsolete_list_does_not_hold_up_later_fixed_replies(delivery):
    e = delivery
    identity = await offer(e)
    async with e.db.sessions.begin() as writer:
        await e.db.hold_every(writer, e.link.owner_user_id, None)
    e.clock.advance(1)  # The later reply must sort after the list under this frozen clock.
    await e.services.outbox.plan_product(e.link, source_id="after-list", parts=[{"kind": "text", "source_ref": {"key": "hello.privacy", "values": {}}}])
    await drain(e)
    async with e.db.sessions() as reader:
        obsolete = await reader.get(TelegramOutboxRow, identity)
        assert obsolete.state == "skipped" and obsolete.skip_reason == "superseded"
    e.request.enqueue("sendMessage", result=sent(e, identity=902))
    await drain(e)
    calls = [call for call in e.request.calls if call.endpoint == "sendMessage"]
    assert len(calls) == 1 and "Fixture employee" not in calls[0].parameters["text"]


async def test_list_uses_current_language_for_text_and_url_labels(delivery):
    e = delivery
    await offer(e)
    await e.services.settings.update(e.link.owner_user_id, locale="zh-CN")
    e.request.enqueue("sendMessage", result=sent(e, identity=902))
    await drain(e)
    call = next(call for call in e.request.calls if call.endpoint == "sendMessage")
    assert call.parameters["text"] == "共享给你的：\nFixture employee：没有正在处理的事"
    assert call.parameters["reply_markup"]["inline_keyboard"][0][0]["text"] == "打开 Fixture employee"


@pytest.mark.parametrize("change", ["inspect", "deleted", "open_bot", "owner", "claim", "lifetime"])
async def test_final_sdk_fence_rechecks_the_full_list_scope(delivery, change):
    from datetime import UTC, datetime

    from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
    from deerflow.persistence.agent_instances.model import AgentInstanceRow
    from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow
    from deerflow.persistence.user.access import DisabledIdentityRow

    e = delivery
    identity = await offer(e)
    changed = []
    limiter = e.channel.bot.rate_limiter

    async def withdraw(_delay):
        limiter._short_hold_until = 0
        async with e.db.sessions.begin() as writer:
            if change == "inspect":
                await e.db.hold_every(writer, e.link.owner_user_id, None)
            elif change == "deleted":
                await writer.execute(update(AgentInstanceRow).values(status="deleted"))
            elif change == "open_bot":
                await writer.execute(update(TelegramBotLinkRow).where(TelegramBotLinkRow.id == e.instance_link.id).values(bot_username="other_bot"))
            elif change == "owner":
                writer.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=e.link.owner_user_id, disabled_at=datetime.now(UTC)))
            elif change == "claim":
                await writer.execute(update(TelegramOutboxRow).where(TelegramOutboxRow.id == identity).values(claim_id="replacement"))
        if change == "lifetime":
            e.services.send_allowed = lambda: False
        changed.append(True)

    limiter._sleep = withdraw
    limiter._short_hold_until = limiter._time() + 10
    e.request.enqueue("sendMessage", result=sent(e, identity=901))
    try:
        await drain(e)
        assert changed
        assert not [call for call in e.request.calls if call.endpoint == "sendMessage"]
    finally:
        e.services.send_allowed = lambda: True


async def many_employees(e):
    from copy import deepcopy
    from uuid import uuid4

    from deerflow.persistence.agent_instances.model import AgentInstanceRow
    from deerflow.persistence.spaces.model import SpaceRow

    e.live.config.model_extra["telegram_bots"] = {"enabled": True, "public_base_url": "https://product.example"}
    async with e.db.sessions.begin() as writer:
        original = await writer.get(AgentInstanceRow, e.instance_id)
        home = await writer.get(SpaceRow, original.home_id)
        original.name = "😀" * 128
        for _ in range(19):
            fields = {column.name: deepcopy(getattr(home, column.name)) for column in SpaceRow.__table__.columns}
            fields.update(id=uuid4().hex, backing_handle=uuid4().hex)
            writer.add(SpaceRow(**fields))
            await writer.flush()
            agent = {column.name: deepcopy(getattr(original, column.name)) for column in AgentInstanceRow.__table__.columns}
            identity = uuid4().hex
            agent.update(id=identity, principal_id="agent:" + identity, home_id=fields["id"], creation_id=uuid4().hex)
            writer.add(AgentInstanceRow(**agent))
            await writer.flush()
            writer.add(AgentInstanceGrantRow(instance_id=identity, user_id=e.link.owner_user_id))


@pytest.mark.parametrize("relocate", [False, True])
async def test_multipart_list_defers_links_and_preserves_acknowledged_lines(delivery, relocate):
    e = delivery
    await many_employees(e)
    identity = await offer(e, topic=7 if relocate else None)
    item = await e.services.outbox.get(e.link, identity)
    assert len(item.parts) == 2
    e.request.enqueue("sendMessage", result=sent(e, identity=901))
    await drain(e)
    first = next(call for call in e.request.calls if call.endpoint == "sendMessage")
    assert not first.parameters.get("reply_markup", {}).get("inline_keyboard")
    if relocate:
        e.request.enqueue("sendMessage", status=400, body={"ok": False, "error_code": 400, "description": "Bad Request: message thread not found"})
        await drain(e)
    e.request.enqueue("sendMessage", result=sent(e, identity=902))
    await drain(e)
    calls = [call for call in e.request.calls if call.endpoint == "sendMessage"]
    assert len(calls[-1].parameters["reply_markup"]["inline_keyboard"]) == 21  # Twenty synths and New synth.
    assert calls[-1].parameters["text"] != first.parameters["text"]
    if relocate:
        assert calls[-1].parameters.get("message_thread_id") is None


async def test_empty_list_keeps_owner_authority_without_any_target_rows(delivery):
    e = delivery
    async with e.db.sessions.begin() as writer:
        await e.db.hold_every(writer, e.link.owner_user_id, None)
    assert await e.channel.handle_update(message(e, 1901, content="/synths"))
    e.request.enqueue("sendMessage", result=sent(e, identity=901))
    await drain(e)
    call = next(call for call in e.request.calls if call.endpoint == "sendMessage")
    assert call.parameters["text"] == "You have no synth yet, and none is shared with you. Synths are created in HartMesh on the web."
    assert not call.parameters.get("reply_markup", {}).get("inline_keyboard")


@pytest.mark.parametrize("word", ["assistants", "employees"])
async def test_the_two_earlier_list_commands_are_unknown_commands(delivery, word):
    e = delivery
    e.live.config.model_extra["telegram_bots"] = {"enabled": True, "public_base_url": "https://product.example"}
    assert await e.channel.handle_update(message(e, 1901, content="/" + word))
    e.request.enqueue("sendMessage", result=sent(e, identity=901))
    await drain(e)
    calls = [call for call in e.request.calls if call.endpoint == "sendMessage"]
    assert [call.parameters["text"] for call in calls] == [render_plain("cmd.unknown", "en", command=word)]
    assert e.observed == []
    async with e.db.sessions() as reader:
        assert not [row for row in await reader.scalars(select(TelegramOutboxRow)) if "agent_list_basis" in row.payload]


@pytest.mark.parametrize("empty", [False, True])
async def test_the_list_reads_what_the_bound_owner_owns(delivery, empty):
    e = delivery
    async with e.db.sessions.begin() as writer:
        await e.db.hold_every(writer, e.link.owner_user_id, None if empty else "owner")
    e.live.config.model_extra["telegram_bots"] = {"enabled": True, "public_base_url": "https://product.example"}
    assert await e.channel.handle_update(message(e, 1901, content="/synths"))
    e.request.enqueue("sendMessage", result=sent(e, identity=901))
    await drain(e)
    text = next(call.parameters["text"] for call in e.request.calls if call.endpoint == "sendMessage")
    assert ("You have no synth yet" if empty else "Your synths:\nFixture employee") in text
    assert e.observed and all(entry[2] == e.link.owner_user_id for entry in e.observed)


@pytest.mark.parametrize("word", ["work", "task", "assign", "status"])
async def test_work_commands_only_point_to_the_other_chats(delivery, word):
    e = delivery
    assert await e.channel.handle_update(message(e, 1901, content="/" + word))
    e.request.enqueue("sendMessage", result=sent(e, identity=901))
    await drain(e)
    text = next(call.parameters["text"] for call in e.request.calls if call.endpoint == "sendMessage")
    assert text == "This is the ordinary chat. /synths opens the chats of synths. Give and manage tasks on the web."
    assert e.observed == []
