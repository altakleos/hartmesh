"""A reopened closed assignment prompt keeps its private copy, lifetime, queue and owned history."""

import pytest
from _telegram_bot_test_support import make_update, update_payload
from _telegram_closed_prompt_support import closed_input, dispatch_reopened
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from telegram import Update
from test_telegram_assignment_entrypoints import installed_prompt
from test_telegram_assignment_typing_entrypoints import reply
from test_telegram_chat_turns import controlled_execution, until
from test_telegram_work_callback_dispatch import press_work
from test_telegram_work_preview_recovery import dispatch
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow, TelegramInboundMarkRow, TelegramOutboxRow


@pytest.mark.asyncio
async def test_expired_management_prompt_reopens_current_full_private_copy(work_delivery, monkeypatch):
    from deerflow.persistence.agent_instances.work import AgentWorkRow

    e = work_delivery
    async with closed_input(e, monkeypatch, management=True) as held:
        assert "prompt_reopen" in held.controls
        selected = held.controls["prompt_reopen"]
        async with e.db.sessions() as reader:
            before = (await reader.get(AgentWorkRow, e.work["id"])).revision
        await press_work(e, selected, message_id=6501, update_id=6502)
        async with e.db.sessions() as reader:
            fresh = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["management_prompt_intent"]["reopen"]["callback_id"].as_string() == selected.id))
            assert fresh is not None and fresh.parts
            source = fresh.payload["work_news_basis"]["source"]
            draft = source["work"]["root"]["body"]["draft"]
            preview = "".join(part["visible_text"] for part in fresh.parts)
            assert draft["objective"] in preview and draft["success_criteria"] in preview
            assert (await reader.get(AgentWorkRow, e.work["id"])).revision == before
        await dispatch_reopened(e, 6504)
        assert not e.dispatch_errors, e.dispatch_errors
        text = [call.parameters["text"] for call in e.channel.bot.request.calls if call.endpoint == "sendMessage"][-1]
        assert draft["objective"] in text and draft["success_criteria"] in text
        assert not held.calls and not held.turns._turns
        raw = update_payload(6550, account=e.link.chat_id, text="Revise the saved guide")
        raw["message"]["reply_to_message"] = {"message_id": 6504, "date": 1_893_456_000, "chat": raw["message"]["chat"], "from": {"id": e.link.bot_id, "is_bot": True, "first_name": "Fixture bot"}, "text": "Current private copy"}
        assert await e.channel.handle_update(Update.de_json(raw, e.channel.bot))
        await e.channel._drain_ingress()
        assert held.calls == ["Revise the saved guide"] and not held.turns._turns
        async with e.db.sessions() as reader:
            incoming = await reader.get(TelegramInboundMarkRow, (e.link.id, 6550, e.link.chat_id))
            assert incoming.route_kind == "management_edit"
            assert (await reader.get(AgentWorkRow, e.work["id"])).revision == before
            original = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            assert not original.operation_ids and original.thread_id is None and original.turn_id is None


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose,management", [("assign_done", False), ("assign_edit", False), (None, True)])
async def test_reopen_cannot_extend_the_original_private_draft_lifetime(work_delivery, monkeypatch, purpose, management):
    from test_telegram_bot_adapter import message

    e = work_delivery
    async with closed_input(e, monkeypatch, management=management, purpose=purpose) as held:
        baseline = tuple(held.calls)
        e.clock.advance(e.services.callbacks.config.callbacks.draft_ttl_hours * 3600)
        await press_work(e, held.controls["prompt_reopen"], message_id=held.notice_message, update_id=6502)
        async with e.db.sessions() as reader:
            incoming = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            assert not incoming.route_complete
            notice = await reader.get(TelegramOutboxRow, incoming.route_basis["work_closed"]["notice_id"])
            assert notice.id != held.notice.id
            assert {item["kind"] for line in notice.payload["product_keyboard_basis"] for item in line} == {"prompt_send_new", "prompt_discard"}
            assert notice.parts[-1]["source_ref"]["key"] == "prompt.unavailable"
        message(e.channel.bot.request, "editMessageText", identity=held.notice_message)
        e.clock.advance(2)
        assert await e.sender.tick() == 1
        await e.sender.drain()
        assert not e.dispatch_errors and tuple(held.calls) == baseline and not held.turns._turns


@pytest.mark.asyncio
@pytest.mark.parametrize("choice", ["prompt_send_new", "prompt_discard"])
@pytest.mark.parametrize("missing_prompt", [False, True])
async def test_closed_assignment_choice_owns_actual_queue_without_original_prompt(work_delivery, monkeypatch, choice, missing_prompt):
    e = work_delivery
    async with closed_input(e, monkeypatch, missing_prompt=missing_prompt) as held:
        if missing_prompt:
            assert set(held.controls) == {"prompt_send_new", "prompt_discard"}
        selected = held.controls[choice]
        await press_work(e, selected, message_id=6501, update_id=6502)
        if choice == "prompt_send_new":
            await until(lambda: held.state.posts == 1)
            record = held.state.record
            assert record.owner_callback_id == selected.id
            assert [origin.message_id for origin in record.origins] == [6151]
            await press_work(e, selected, message_id=6501, update_id=6503)
            assert held.state.posts == 1 and held.state.record.event_id == record.event_id
        else:
            assert held.state.posts == 0 and not held.turns._turns
        assert not held.calls
        async with e.db.sessions() as reader:
            mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            assert mark.sanitized_input["text"] == "Review the handbook"
            assert mark.route_complete
            assert not list(await reader.scalars(select(TelegramActRow)))


@pytest.mark.asyncio
async def test_reopen_assignment_prompt_opens_fresh_question_without_using_held_words(work_delivery, monkeypatch):
    e = work_delivery
    async with closed_input(e, monkeypatch) as held:
        selected = held.controls["prompt_reopen"]
        await press_work(e, selected, message_id=6501, update_id=6502)
        async with e.db.sessions() as reader:
            mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            fresh = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["assignment_prompt_intent"]["reopen"]["callback_id"].as_string() == selected.id))
            assert fresh is not None
            assert mark.route_complete and fresh.id in mark.delivery_ids
            assert not mark.operation_ids and mark.turn_id is None and mark.thread_id is None
            prompt = await reader.get(TelegramCallbackRow, fresh.payload["assignment_prompt_intent"]["prompt_id"])
            assert prompt.message_id is None and prompt.expires_at is None and prompt.consumed_at is None
        assert not held.calls and not held.turns._turns
        await dispatch_reopened(e, 6504)
        assert not e.dispatch_errors, e.dispatch_errors
        async with e.db.sessions() as reader:
            assert (await reader.get(TelegramOutboxRow, fresh.id)).state == "sent"
            prompt = await reader.get(TelegramCallbackRow, prompt.id)
            assert prompt.message_id == 6504 and prompt.expires_at is not None
        await press_work(e, selected, message_id=6501, update_id=6505)
        assert not held.calls and not held.turns._turns
        raw = update_payload(6506, account=e.link.chat_id, text="Review the revised handbook")
        raw["message"]["reply_to_message"] = {"message_id": 6504, "date": 1_893_456_000, "chat": raw["message"]["chat"], "from": {"id": e.link.bot_id, "is_bot": True, "first_name": "Fixture bot"}, "text": "Fresh assignment prompt"}
        assert await e.channel.handle_update(Update.de_json(raw, e.channel.bot))
        await e.channel._drain_ingress()
        assert held.calls == ["Review the revised handbook"] and not held.turns._turns
        async with e.db.sessions() as reader:
            original = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            fresh_input = await reader.get(TelegramInboundMarkRow, (e.link.id, 6506, e.link.chat_id))
            draft = await reader.get(TelegramActRow, fresh_input.route_target_id)
            assert not original.operation_ids and original.thread_id is None and original.turn_id is None
            assert draft.body["origin"]["message_id"] == 6506 and not draft.operation_ids and draft.state == "draft"


@pytest.mark.asyncio
async def test_live_reopened_assignment_retains_aged_actual_origin_and_choice(work_delivery, monkeypatch):
    from app.telegram_bots.retention import sweep_rows

    e = work_delivery
    async with closed_input(e, monkeypatch) as held:
        selected = held.controls["prompt_reopen"]
        await press_work(e, selected, message_id=6501, update_id=6502)
        # Delay the actual fresh delivery beyond history retention. Its typing
        # lifetime starts only at the eventual real SDK acknowledgement.
        e.clock.advance((e.services.callbacks.config.callbacks.max_age_days + 1) * 86400)
        await dispatch_reopened(e, 6504)
        assert not e.dispatch_errors, e.dispatch_errors
        async with e.db.sessions() as reader:
            mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            assert mark.state == "done"
            proof = mark.route_basis["closed_typing"]
            context = mark.route_basis["work_closed"]["prompt_id"]
        await e.services.callbacks.sweep(e.clock.now())
        await sweep_rows(e.db.sessions, e.clock.now(), callback_max_age_days=e.services.callbacks.config.callbacks.max_age_days)
        async with e.db.sessions() as reader:
            assert await reader.get(TelegramOutboxRow, proof["source_outbox_id"]) is not None
            assert await reader.get(TelegramOutboxRow, held.notice.id) is not None
            for identity in (proof["prompt_id"], context, *(row.id for row in held.controls.values())):
                assert await reader.get(TelegramCallbackRow, identity) is not None
            for identity in (6131, 6151):
                assert await reader.get(TelegramInboundMarkRow, (e.link.id, identity, e.link.chat_id)) is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("voice,damage", [(voice, damage) for voice in (False, True) for damage in ("descriptor", "choice", "foreign_locator", "notice", "notice_part")] + [(True, "echo_witness"), (True, "echo_missing_witness")])
async def test_damaged_reopen_retains_owned_history_behind_unfinished_actual_reply(work_delivery, monkeypatch, damage, voice):
    from _telegram_bot_test_support import make_update

    from app.telegram_bots.authority import AuthorityUnavailable
    from app.telegram_bots.retention import sweep_rows

    e = work_delivery
    async with closed_input(e, monkeypatch, voice=voice, legacy_echo=voice) as held:
        selected = held.controls["prompt_reopen"]
        await press_work(e, selected, message_id=6501, update_id=6502)
        identity = await dispatch_reopened(e, 6504)

        async def unavailable(*args, **kwargs):
            raise AuthorityUnavailable()

        raw = update_payload(6506, account=e.link.chat_id, text="An unfinished fresh answer")
        raw["message"]["reply_to_message"] = {"message_id": 6504, "date": 1_893_456_000, "chat": raw["message"]["chat"], "from": {"id": e.link.bot_id, "is_bot": True, "first_name": "Fixture bot"}, "text": "Fresh assignment prompt"}
        with monkeypatch.context() as fault:
            fault.setattr(held.owner.chat.assignment_prompts.reader, "prepare_clock", unavailable)
            with pytest.raises(AuthorityUnavailable):
                await e.channel.handle_update(Update.de_json(raw, e.channel.bot))
        await e.channel._drain_ingress()
        async with e.db.sessions() as reader:
            pending = await reader.get(TelegramInboundMarkRow, (e.link.id, 6506, e.link.chat_id))
            assert pending.route_kind == "assignment_hold" and not pending.route_complete
            assert pending.route_basis["assignment_owner"]["source_outbox_id"] == identity
        assert await e.channel.handle_update(make_update(6507, account=e.link.chat_id, text="/help"))
        await e.channel._drain_ingress()
        await dispatch(e, 6508)
        async with e.db.sessions.begin() as writer:
            help_reply = await writer.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.link_id == e.link.id, TelegramOutboxRow.message_id == 6508))
            assert help_reply is not None and help_reply.state == "sent"
            unrelated = help_reply.id
            parent = await writer.get(TelegramOutboxRow, identity)
            original = await writer.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            echo_id = original.route_basis.get("closed_voice_echo", {}).get("outbox_id")
            intent = parent.payload["assignment_prompt_intent"]
            if damage == "descriptor":
                parent.payload = {**parent.payload, "assignment_prompt_intent": {**intent, "reopen": None}}
            elif damage == "choice":
                await writer.delete(await writer.get(TelegramCallbackRow, selected.id))
            elif damage == "notice":
                await writer.delete(await writer.get(TelegramOutboxRow, held.notice.id))
            elif damage == "notice_part":
                (await writer.get(TelegramOutboxRow, held.notice.id)).parts = [None]
            elif damage in {"echo_witness", "echo_missing_witness"}:
                basis = {key: value for key, value in original.route_basis.items() if key != "closed_voice_echo"}
                original.route_basis = {**basis, **({"closed_voice_echo": {"version": True}} if damage == "echo_witness" else {})}
            else:
                parent.payload = {**parent.payload, "assignment_prompt_intent": {**intent, "reopen": {**intent["reopen"], "source_outbox_id": unrelated}}}
        e.clock.advance((e.services.callbacks.config.callbacks.max_age_days + 1) * 86400)
        await e.services.callbacks.sweep(e.clock.now())
        await sweep_rows(e.db.sessions, e.clock.now(), callback_max_age_days=e.services.callbacks.config.callbacks.max_age_days)
        async with e.db.sessions() as reader:
            for message in (6131, 6151, 6506):
                assert await reader.get(TelegramInboundMarkRow, (e.link.id, message, e.link.chat_id)) is not None
            assert await reader.get(TelegramOutboxRow, unrelated) is None
            if damage != "notice":
                assert await reader.get(TelegramOutboxRow, held.notice.id) is not None
            if voice:
                assert echo_id is not None and await reader.get(TelegramOutboxRow, echo_id) is not None
        assert not held.calls and not held.turns._turns


@pytest.mark.asyncio
async def test_reopen_recovers_the_same_committed_prompt_before_materialization(work_delivery, monkeypatch):
    from app.telegram_bots.inbox import InboxRow

    e = work_delivery
    async with closed_input(e, monkeypatch) as held:
        plans = held.owner.chat.assignment_prompts
        actual = plans.materialize

        async def interrupted(*args, **kwargs):
            raise TimeoutError("Interrupted after the original publication committed")

        selected = held.controls["prompt_reopen"]
        async with e.db.sessions() as reader:
            original = InboxRow.from_row(await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id)))
        monkeypatch.setattr(plans, "materialize", interrupted)
        await press_work(e, selected, message_id=6501, update_id=6502)
        async with e.db.sessions() as reader:
            row = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["assignment_prompt_intent"]["reopen"]["callback_id"].as_string() == selected.id))
            assert row is not None and not row.parts
            mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            assert mark.route_complete and mark.outbox_id == row.id
        monkeypatch.setattr(plans, "materialize", actual)
        guard = held.owner.chat.guard(e.channel, e.link)
        assert await held.owner.chat.closed_prompts.reopen(e.channel, e.link, selected, original, guard=guard) == row.id
        await dispatch_reopened(e, 6504)
        async with e.db.sessions() as reader:
            rows = list(await reader.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["assignment_prompt_intent"]["reopen"]["callback_id"].as_string() == selected.id)))
            assert len(rows) == 1 and rows[0].id == row.id and rows[0].state == "sent"
        assert not e.dispatch_errors and not held.calls and not held.turns._turns


@pytest.mark.asyncio
async def test_unregistered_out_of_scope_parent_offers_only_owned_input_choices(work_delivery, monkeypatch):
    e = work_delivery
    owner, calls = await installed_prompt(e, monkeypatch)
    e.services, e.request = owner.host, e.channel.bot.request
    turns, _state, _reached = await controlled_execution(e, monkeypatch)
    source_id = e.identity
    try:
        async with e.db.sessions.begin() as writer:
            (await writer.get(TelegramOutboxRow, source_id)).message_thread_id = 9901
        assert await e.channel.handle_update(reply(e, quoted=True))
        await e.channel._drain_ingress()
        async with e.db.sessions() as reader:
            held = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            assert held.route_kind == "work_card_hold" and not held.route_complete
            assert held.route_basis["closed_typing"]["source_outbox_id"] == source_id
            assert source_id not in held.delivery_ids
            notice = await reader.get(TelegramOutboxRow, held.route_basis["work_closed"]["notice_id"])
            choices = list(await reader.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.group_id == notice.parts[-1]["callback_group_id"])))
            assert {choice.kind for choice in choices} == {"prompt_send_new", "prompt_discard"}
        for index in range(len(notice.parts)):
            await dispatch(e, 6501 + index)
        assert not e.dispatch_errors, e.dispatch_errors
        assert not calls and not turns._turns
    finally:
        await turns.stop()
        await owner.stop()


@pytest.mark.asyncio
async def test_interrupted_closed_source_read_replays_original_input_after_a_new_prompt(work_delivery, monkeypatch):
    from app.telegram_bots.authority import AuthorityUnavailable

    e = work_delivery
    owner, calls = await installed_prompt(e, monkeypatch)
    e.services, e.request = owner.host, e.channel.bot.request
    turns, _state, _reached = await controlled_execution(e, monkeypatch)
    original_source = e.identity
    try:
        e.clock.advance(601)
        update = reply(e, quoted=False)

        async def unavailable(*args, **kwargs):
            raise AuthorityUnavailable()

        with monkeypatch.context() as fault:
            fault.setattr(owner.chat.assignment_prompts.reader, "read", unavailable)
            with pytest.raises(AuthorityUnavailable):
                await e.channel.handle_update(update)
        await e.channel._drain_ingress()
        async with e.db.sessions() as reader:
            original = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            captured = original.route_basis["closed_typing"]
            assert original.route_kind == "work_card_hold" and not original.route_complete
            assert captured["source_outbox_id"] == original_source
            assert "work_closed" not in original.route_basis
            assert original.sanitized_input["text"] == "Review the handbook"
        assert await e.channel.handle_update(make_update(6201, account=e.link.chat_id, text="/assign"))
        await e.channel._drain_ingress()
        await dispatch(e, 6202)
        assert await e.channel.handle_update(update)
        await e.channel._drain_ingress()
        async with e.db.sessions() as reader:
            original = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            current = await reader.scalar(select(TelegramCallbackRow).where(TelegramCallbackRow.kind == "prompt", TelegramCallbackRow.message_id == 6202))
            notice = await reader.get(TelegramOutboxRow, original.route_basis["work_closed"]["notice_id"])
            assert original.route_basis["closed_typing"] == captured
            assert notice is not None and not original.route_complete
            assert current is not None and current.consumed_at is None
            assert current.id != captured["prompt_id"]
            assert not list(await reader.scalars(select(TelegramActRow)))
        assert not calls and not turns._turns
    finally:
        await turns.stop()
        await owner.stop()


@pytest.mark.asyncio
async def test_expired_assignment_prompt_holds_actual_text_and_offers_acknowledged_choices(work_delivery, monkeypatch):
    e = work_delivery
    owner, calls = await installed_prompt(e, monkeypatch)
    e.services, e.request = owner.host, e.channel.bot.request
    turns, _state, _reached = await controlled_execution(e, monkeypatch)
    try:
        e.clock.advance(601)
        update = reply(e, quoted=False)
        assert await e.channel.handle_update(update)
        await e.channel._drain_ingress()
        assert not calls and not turns._turns
        async with e.db.sessions() as reader:
            mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            assert mark is not None and not mark.route_complete
            assert mark.sanitized_input["text"] == "Review the handbook"
            assert not list(await reader.scalars(select(TelegramActRow)))
            notice = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.id == mark.route_basis["work_closed"]["notice_id"]))
            assert notice is not None
            controls = list(await reader.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.payload["anchor_outbox_id"].as_string() == notice.id)))
            assert {row.kind for row in controls} == {"prompt_reopen", "prompt_send_new", "prompt_discard"}
            assert all(row.message_id is None for row in controls)
        await dispatch(e, 6501)
        assert not e.dispatch_errors, e.dispatch_errors
        async with e.db.sessions() as reader:
            for control in controls:
                assert (await reader.get(TelegramCallbackRow, control.id)).message_id == 6501
        assert await e.channel.handle_update(update)
        await e.channel._drain_ingress()
        async with e.db.sessions() as reader:
            mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            assert mark.route_basis["work_closed"]["notice_id"] == notice.id and not mark.route_complete
        assert not calls and not turns._turns
    finally:
        await turns.stop()
        await owner.stop()
