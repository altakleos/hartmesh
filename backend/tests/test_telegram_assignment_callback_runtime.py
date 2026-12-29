"""Installed card gestures preserve original saved words and two-step starts."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256

import pytest
from _telegram_bot_test_support import make_update
from _telegram_repository_test_support import db as db
from sqlalchemy import delete, func, select
from test_telegram_assignment_entrypoints import installed_prompt
from test_telegram_callback_commands import press
from test_telegram_work_interaction_delivery import selected
from test_telegram_work_preview_recovery import dispatch
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_telegram_work_start import prepare_startable
from test_work_attention_pages import work_pages as work_pages

from deerflow.persistence.agent_instances.work import AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.channel_connections.model import ChannelConversationRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramInboundMarkRow, TelegramOutboxRow
from deerflow.persistence.thread_meta.beginning import OLD
from deerflow.persistence.thread_meta.model import ThreadMetaRow


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["assign_save", "assign_start"])
async def test_installed_assignment_card_press_saves_once_and_only_start_launches(work_delivery, monkeypatch, action):
    e = work_delivery
    owner, calls = await installed_prompt(e, monkeypatch)
    e.acts = owner.host.acts
    await prepare_startable(e, monkeypatch)
    e.clock.advance(1)
    try:
        assert await e.channel.handle_update(make_update(6141, account=e.link.chat_id, text="Review the handbook"))
        await e.channel._drain_ingress()
        async with e.db.sessions() as reader:
            mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 6141, e.link.chat_id))
            root_id = mark.route_target_id
            card = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["assignment_intent"]["draft_id"].as_string() == root_id))
            e.identity = card.id
            before = await reader.scalar(select(func.count()).select_from(AgentWorkRow))
        await dispatch(e, 6142)
        assert not e.dispatch_errors, e.dispatch_errors
        callback = await selected(e, action)
        e.channel.bot.request.enqueue("answerCallbackQuery", result=True)
        update = press(e, 6143, callback.id, message_id=6142)
        assert await e.channel.handle_update(update)
        await e.channel._drain_ingress()
        async with e.db.sessions() as reader:
            primary = await reader.get(TelegramActRow, callback.id)
            assert primary is not None and primary.kind == "delegate" and primary.state == "done"
            root = await reader.get(TelegramActRow, root_id)
            assert root.operation_ids == [primary.id] and primary.body["objective"] == root.body["draft"]["objective"]
            assert await reader.scalar(select(func.count()).select_from(AgentWorkRow)) == before + 1
            assert await reader.scalar(select(func.count()).select_from(AgentWorkEventRow).where(AgentWorkEventRow.operation_id == primary.id)) == 1
            child = await reader.get(TelegramActRow, sha256((callback.id + ":activate").encode()).hexdigest()[:32])
            if action == "assign_start":
                assert child is not None and child.kind == "activate" and child.state == "done"
                assert child.result["activation_receipt"]["operation_id"] == child.id
            else:
                assert child is None and primary.continuation["delegate_source"]["start"] is False
                assert "activation_continuation" not in primary.continuation
        assert len(e.launches) == int(action == "assign_start")
        assert calls == ["Review the handbook"]
        assert await e.channel.handle_update(update)
        await e.channel._drain_ingress()
        assert len(e.launches) == int(action == "assign_start") and calls == ["Review the handbook"]
    finally:
        await owner.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("restarted", [False, True], ids=["the same chat", "started anew since"])
async def test_an_assignment_confirmed_in_a_chat_is_as_old_as_that_chat(work_delivery, monkeypatch, restarted):
    e = work_delivery
    owner, _calls = await installed_prompt(e, monkeypatch)
    e.acts = owner.host.acts
    await prepare_startable(e, monkeypatch)
    e.clock.advance(1)
    long_ago = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    assert await e.channel.handle_update(make_update(6141, account=e.link.chat_id, text="Review the handbook"))
    await e.channel._drain_ingress()
    async with e.db.sessions() as reader:
        mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 6141, e.link.chat_id))
        card = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["assignment_intent"]["draft_id"].as_string() == mark.route_target_id))
        e.identity = card.id
        before = set(await reader.scalars(select(AgentWorkRow.id)))
    # The chat's conversation, as the first message with the synth would have made it.
    async with e.db.sessions.begin() as writer:
        await writer.execute(delete(ChannelConversationRow))
        # A chat started anew may have read something older since: its beginning does not tell.
        created = datetime.now(UTC) + timedelta(days=3650) if restarted else long_ago
        writer.add(ThreadMetaRow(thread_id="chat", user_id=e.link.owner_user_id, created_at=created, began_at=long_ago))
        writer.add(ChannelConversationRow(id="mapping", connection_id=e.link.connection_id, owner_user_id=e.link.owner_user_id, provider="telegram", external_conversation_id=str(e.link.chat_id), external_topic_id="", thread_id="chat"))
    await dispatch(e, 6142)
    callback = await selected(e, "assign_save")
    e.channel.bot.request.enqueue("answerCallbackQuery", result=True)
    assert await e.channel.handle_update(press(e, 6143, callback.id, message_id=6142))
    await e.channel._drain_ingress()

    async with e.db.sessions() as reader:
        (made,) = [row for row in await reader.scalars(select(AgentWorkRow)) if row.id not in before]
        assert made.began_at.replace(tzinfo=UTC) == (OLD if restarted else long_ago)
