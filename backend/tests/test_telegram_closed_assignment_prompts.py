"""Closed assignment prompts keep their actual input until an explicit choice."""

import pytest
from _telegram_bot_test_support import update_payload
from _telegram_closed_prompt_support import closed_input, dispatch_reopened
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from telegram import Update
from test_telegram_chat_turns import until
from test_telegram_work_callback_dispatch import press_work
from test_telegram_work_preview_recovery import dispatch
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow, TelegramInboundMarkRow, TelegramOutboxRow


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose,large", [("assign_done", False), ("assign_edit", False), ("assign_edit", True)])
async def test_reopen_preserves_original_assignment_purpose_and_full_preview_ack(work_delivery, monkeypatch, purpose, large):
    e = work_delivery
    async with closed_input(e, monkeypatch, purpose=purpose, large=large) as held:
        selected = held.controls["prompt_reopen"]
        await press_work(e, selected, message_id=held.notice_message, update_id=6502)
        identity = await dispatch_reopened(e, 6504, preview=False)
        async with e.db.sessions() as reader:
            parent = await reader.get(TelegramOutboxRow, identity)
            intent = parent.payload["assignment_prompt_intent"]
            assert intent["purpose"] == purpose
            prompt = await reader.get(TelegramCallbackRow, intent["prompt_id"])
            assert prompt.message_id is None and prompt.expires_at is None
            preview = "".join(part["visible_text"] for part in parent.parts)
            if purpose == "assign_done":
                assert "Original assignment" in preview
            elif large:
                assert "o" * 3000 in preview and "c" * 3000 in preview and len(parent.parts) >= 2
        for index in range(len(parent.parts)):
            await dispatch(e, 6504 + index)
            async with e.db.sessions() as reader:
                current = await reader.get(TelegramCallbackRow, prompt.id)
                if index < len(parent.parts) - 1:
                    assert current.message_id is None and current.expires_at is None
                else:
                    assert current.message_id == 6504 + index and current.expires_at is not None
        assert tuple(held.calls) == held.baseline_calls and not held.turns._turns
        raw = update_payload(6550, account=e.link.chat_id, text="Publish verified corrections")
        raw["message"]["reply_to_message"] = {
            "message_id": 6503 + len(parent.parts),
            "date": 1_893_456_000,
            "chat": raw["message"]["chat"],
            "from": {"id": e.link.bot_id, "is_bot": True, "first_name": "Fixture bot"},
            "text": "Fresh complete prompt",
        }
        assert await e.channel.handle_update(Update.de_json(raw, e.channel.bot))
        await e.channel._drain_ingress()
        assert len(held.calls) == len(held.baseline_calls) + (purpose == "assign_edit")
        async with e.db.sessions() as reader:
            incoming = await reader.get(TelegramInboundMarkRow, (e.link.id, 6550, e.link.chat_id))
            root = await reader.get(TelegramActRow, incoming.route_target_id)
            assert root.body["draft"]["success_criteria"] == "Publish verified corrections" if purpose == "assign_done" else root.body["draft"]["objective"] == "Publish verified corrections"
            original = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            assert not original.operation_ids and original.thread_id is None and original.turn_id is None


@pytest.mark.asyncio
@pytest.mark.parametrize("management,voice", [(False, False), (True, False), (False, True), (True, True)])
async def test_ambiguous_actual_prompt_receipts_hold_input_without_picking_a_target(work_delivery, monkeypatch, management, voice):
    e = work_delivery
    async with closed_input(e, monkeypatch, management=management, voice=voice, ambiguous=True) as held:
        assert set(held.controls) == {"prompt_send_new", "prompt_discard"}
        async with e.db.sessions() as reader:
            mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            assert mark.route_basis["closed_typing"] == {"version": 1, "prompt_id": None, "source_outbox_id": None, "ambiguous": True}
        selected = held.controls["prompt_send_new"]
        await press_work(e, selected, message_id=held.notice_message, update_id=6503)
        await until(lambda: held.state.posts == 1)
        assert held.state.record.owner_callback_id == selected.id and not held.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("management", [False, True])
async def test_legacy_voice_without_uniqueness_receipt_cannot_reopen_a_target(work_delivery, monkeypatch, management):
    e = work_delivery
    async with closed_input(e, monkeypatch, management=management, voice=True, missing_selection=True) as held:
        assert set(held.controls) == {"prompt_send_new", "prompt_discard"}
        async with e.db.sessions() as reader:
            mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            assert mark.route_basis["work_voice"]["version"] == 3 and "work_voice_selection" not in mark.route_basis
            assert mark.route_basis["closed_typing"]["ambiguous"] is True
        await press_work(e, held.controls["prompt_send_new"], message_id=held.notice_message, update_id=6503)
        await until(lambda: held.state.posts == 1)
        assert len(e.transcriber.calls) == 1 and not held.calls


@pytest.mark.asyncio
async def test_retention_ignores_another_notices_callback_group_locator(work_delivery, monkeypatch):
    from app.telegram_bots.assignment_reopen_retention import ReopenDependencies
    from app.telegram_bots.closed_prompt_history import pin_owned_history

    e = work_delivery
    async with closed_input(e, monkeypatch) as held:
        selected = held.controls["prompt_reopen"]
        await press_work(e, selected, message_id=6501, update_id=6502)
        await dispatch_reopened(e, 6504)
        raw = update_payload(7001, account=e.link.chat_id, text="An independent late reply")
        raw["message"]["reply_to_message"] = {"message_id": 6132, "date": 1_893_456_000, "chat": raw["message"]["chat"], "from": {"id": e.link.bot_id, "is_bot": True, "first_name": "Fixture bot"}, "text": "Original assignment prompt"}
        assert await e.channel.handle_update(Update.de_json(raw, e.channel.bot))
        await e.channel._drain_ingress()
        await dispatch(e, 7002)
        async with e.db.sessions.begin() as writer:
            other = await writer.get(TelegramInboundMarkRow, (e.link.id, 7001, e.link.chat_id))
            foreign = await writer.get(TelegramOutboxRow, other.route_basis["work_closed"]["notice_id"])
            group = foreign.parts[-1]["callback_group_id"]
            unrelated = {row.id for row in await writer.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.group_id == group))}
            notice = await writer.get(TelegramOutboxRow, held.notice.id)
            notice.parts = [{**part, "callback_group_id": group} for part in notice.parts]
        dependencies = ReopenDependencies()
        async with e.db.sessions() as reader:
            await pin_owned_history(reader, e.clock.now(), dependencies)
        assert unrelated and unrelated.isdisjoint(dependencies.callbacks)
        assert selected.id in dependencies.callbacks


@pytest.mark.asyncio
@pytest.mark.parametrize("management", [False, True])
@pytest.mark.parametrize("choice", ["prompt_send_new", "prompt_discard", "prompt_reopen"])
async def test_late_assignment_speech_stays_held_until_actual_send_new_choice(work_delivery, monkeypatch, management, choice):
    e = work_delivery
    async with closed_input(e, monkeypatch, management=management, voice=True) as held:
        assert len(e.transcriber.calls) == 1
        assert set(held.controls) == {"prompt_reopen", "prompt_send_new", "prompt_discard"}
        selected = held.controls[choice]
        await press_work(e, selected, message_id=held.notice_message, update_id=6503)
        if choice == "prompt_send_new":
            await until(lambda: held.state.posts == 1)
            assert held.state.record.owner_callback_id == selected.id
            assert [row.message_id for row in held.state.record.origins] == [6151]
        elif choice == "prompt_reopen":
            await dispatch_reopened(e, 6505)
        await press_work(e, selected, message_id=held.notice_message, update_id=6504)
        assert held.state.posts == (1 if choice == "prompt_send_new" else 0) and len(e.transcriber.calls) == 1 and not held.calls
        async with e.db.sessions() as reader:
            recording = await reader.scalar(select(TelegramActRow).where(TelegramActRow.link_id == e.link.id, TelegramActRow.message_id == 6151, TelegramActRow.kind == "voice_note"))
            assert recording.body["used_as"] == ("message" if choice == "prompt_send_new" else "discarded")


@pytest.mark.asyncio
@pytest.mark.parametrize("management", [False, True])
@pytest.mark.parametrize("choice", ["prompt_send_new", "prompt_reopen"])
async def test_legacy_acknowledged_transcript_is_not_echoed_again_before_choices(work_delivery, monkeypatch, management, choice):
    e = work_delivery
    async with closed_input(e, monkeypatch, management=management, voice=True, legacy_echo=True) as held:
        assert len(held.notice.parts) == 1
        assert len(e.transcriber.calls) == 1
        spoken = [call for call in e.channel.bot.request.calls if call.endpoint == "sendMessage" and "Review the handbook" in call.parameters.get("text", "")]
        assert len(spoken) == 1
        selected = held.controls[choice]
        await press_work(e, selected, message_id=held.notice_message, update_id=6503)
        if choice == "prompt_send_new":
            await until(lambda: held.state.posts == 1)
            assert held.state.record.owner_callback_id == selected.id
        else:
            await dispatch_reopened(e, 6505)
        assert held.state.posts == (1 if choice == "prompt_send_new" else 0) and len(e.transcriber.calls) == 1 and not held.calls
