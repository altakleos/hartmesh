"""A canonical result suggestion becomes a private draft only on its own press."""

from uuid import uuid4

import pytest
from _telegram_repository_test_support import db as db
from _telegram_work_test_support import before_tasks, in_hand_of
from sqlalchemy import select
from test_telegram_bot_adapter import message
from test_telegram_result_notice_delivery import prepare
from test_telegram_work_file_exports import work_exports as work_exports
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow, TelegramOutboxRow


async def ready_suggestion(e):
    plans, identity = await prepare(e)
    message(e.channel.bot.request, "sendDocument", identity=910)
    message(e.channel.bot.request, identity=911)
    for _ in range(2):
        assert await e.sender.tick() == 1
        await e.sender.drain()
        e.delivery_clock.advance(2)
    async with e.db.sessions() as reader:
        control = await reader.scalar(select(TelegramCallbackRow).where(TelegramCallbackRow.payload["anchor_outbox_id"].as_string() == identity, TelegramCallbackRow.kind == "assign_from_suggestion"))
        assert control is not None and control.message_id == 911, e.dispatch_errors
    return plans, identity, control


@pytest.mark.asyncio
@pytest.mark.parametrize("work_exports", ["done_suggestion_event"], indirect=True)
async def test_actual_result_suggestion_gets_one_control_after_its_full_sdk_ack(work_exports, monkeypatch):
    e = work_exports

    async def forbidden(**_kwargs):
        raise AssertionError("rendering a result cannot extract or save an assignment")

    monkeypatch.setattr("app.telegram_bots.assign.run_oneshot_llm", forbidden)
    _plans, identity = await prepare(e)
    async with e.db.sessions() as reader:
        row = await reader.get(TelegramOutboxRow, identity)
        controls = list(await reader.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.group_id == row.parts[-1].get("callback_group_id"))))
        assert [control.kind for control in controls] == ["assign_from_suggestion"]
        assert controls[0].message_id is None and controls[0].payload["presentation_pending"]
    message(e.channel.bot.request, "sendDocument", identity=870)
    message(e.channel.bot.request, identity=871)
    for index in range(2):
        assert await e.sender.tick() == 1
        await e.sender.drain()
        e.delivery_clock.advance(2)
        async with e.db.sessions() as reader:
            control = await reader.get(TelegramCallbackRow, controls[0].id)
            assert control.message_id == (871 if index == 1 else None)
    async with e.db.sessions() as reader:
        row = await reader.get(TelegramOutboxRow, identity)
        assert row.state == "sent", e.dispatch_errors
        suggestion = row.payload["result_notice_basis"]["source"]["work"]["suggestion"]
        assert (control.target_kind, control.target_id, control.payload["work_id"], control.payload["event_id"]) == ("work", row.work_id, row.work_id, suggestion["id"])
        assert not list(await reader.scalars(select(TelegramActRow)))


@pytest.mark.asyncio
@pytest.mark.parametrize("work_exports", ["done_suggestion_event"], indirect=True)
async def test_installed_result_press_drafts_once_without_saving_work_or_inventing_inbox(work_exports, monkeypatch):
    import json

    from sqlalchemy import func
    from test_telegram_callback_commands import press
    from test_telegram_notification_runtime import runtime

    from deerflow.persistence.agent_instances.work import AgentWorkRow
    from deerflow.persistence.telegram_bots.model import TelegramInboundMarkRow

    e, calls = work_exports, []
    owner = await runtime(e)

    async def model(**kwargs):
        calls.append(kwargs)
        return json.dumps({"objective": "Review the older evidence next.", "success_criteria": "List verified references"})

    monkeypatch.setattr("app.telegram_bots.assign.run_oneshot_llm", model)
    monkeypatch.setattr("app.telegram_bots.assign.get_app_config", lambda: e.live.config)
    try:
        _plans, identity = await prepare(e)
        message(e.channel.bot.request, "sendDocument", identity=880)
        message(e.channel.bot.request, identity=881)
        for _ in range(2):
            assert await e.sender.tick() == 1
            await e.sender.drain()
            e.delivery_clock.advance(2)
        async with e.db.sessions() as reader:
            selected = await reader.scalar(select(TelegramCallbackRow).where(TelegramCallbackRow.payload["anchor_outbox_id"].as_string() == identity, TelegramCallbackRow.kind == "assign_from_suggestion"))
            before = await reader.scalar(select(func.count()).select_from(AgentWorkRow))
            before_inbox = await reader.scalar(select(func.count()).select_from(TelegramInboundMarkRow))
        assert not calls
        for update in (882, 883):
            e.channel.bot.request.enqueue("answerCallbackQuery", result=True)
            assert await e.channel.handle_update(press(e, update, selected.id, message_id=881))
            await e.channel._drain_ingress()
        assert len(calls) == 1
        assert "Review the older evidence next." in str(calls[0])
        async with e.db.sessions() as reader:
            roots = list(await reader.scalars(select(TelegramActRow)))
            assert len(roots) == 1 and roots[0].state == "draft" and roots[0].attempts == 0 and not roots[0].operation_ids
            assert roots[0].body["source"] == "suggestion"
            assert roots[0].body["origin"]["anchor_outbox_id"] == identity
            assert roots[0].body["origin"]["message_id"] == 881
            assert await reader.scalar(select(func.count()).select_from(AgentWorkRow)) == before
            assert await reader.scalar(select(func.count()).select_from(TelegramInboundMarkRow)) == before_inbox
            cards = list(await reader.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["assignment_intent"]["draft_id"].as_string() == roots[0].id)))
            assert len(cards) == 1 and cards[0].parts
        message(e.channel.bot.request, identity=884)
        assert await e.sender.tick() == 1
        await e.sender.drain()
        assert not e.dispatch_errors, e.dispatch_errors
        from app.telegram_bots.assignment_retention import assignment_dependencies

        async with e.db.sessions() as reader:
            retained = await assignment_dependencies(reader, e.sender.outbox.clock(), max_age_days=7)
            assert identity in retained.deliveries and selected.group_id in retained.groups
            assert (e.link.id, 881, e.link.chat_id) not in retained.inputs
        async with e.db.sessions() as reader:
            save = await reader.scalar(select(TelegramCallbackRow).where(TelegramCallbackRow.payload["anchor_outbox_id"].as_string() == cards[0].id, TelegramCallbackRow.kind == "assign_save"))
        e.channel.bot.request.enqueue("answerCallbackQuery", result=True)
        assert await e.channel.handle_update(press(e, 885, save.id, message_id=884))
        await e.channel._drain_ingress()
        async with e.db.sessions() as reader:
            saved = await reader.get(TelegramActRow, save.id)
            assert saved is not None and saved.state == "done" and saved.kind == "delegate"
            assert saved.body["objective"] == "Review the older evidence next."
            assert await reader.scalar(select(func.count()).select_from(AgentWorkRow)) == before + 1
            assert not list(await reader.scalars(select(TelegramActRow).where(TelegramActRow.kind == "activate")))
        assert len(calls) == 1
        e.channel.bot.request.enqueue("answerCallbackQuery", result=True)
        assert await e.channel.handle_update(press(e, 886, selected.id, message_id=881))
        await e.channel._drain_ingress()
        assert len(calls) == 1
        async with e.db.sessions() as reader:
            assert await reader.scalar(select(func.count()).select_from(AgentWorkRow)) == before + 1
    finally:
        await owner.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "work_exports,change",
    [("done_suggestion_event", "handed_over"), ("waiting_suggestion_event", "as_sent"), ("waiting_suggestion_event", "takes_over"), ("waiting_suggestion_event", "handed_over")],
    indirect=["work_exports"],
)
async def test_an_old_result_card_drafts_for_everyone_with_access_whoever_owns_the_synth(work_exports, monkeypatch, change):
    """A done card's reader owns the synth; a waiting card's reader only has access."""
    import json

    from test_telegram_callback_commands import press
    from test_telegram_notification_runtime import runtime

    from app.gateway.auth.models import User

    e, calls = work_exports, []
    owner = await runtime(e)

    async def model(**kwargs):
        calls.append(kwargs)
        return json.dumps({"objective": "Review the older evidence next.", "success_criteria": "List verified references"})

    monkeypatch.setattr("app.telegram_bots.assign.run_oneshot_llm", model)
    monkeypatch.setattr("app.telegram_bots.assign.get_app_config", lambda: e.live.config)
    try:
        with before_tasks():
            _plans, identity, selected = await ready_suggestion(e)
        if change == "takes_over":
            async with e.db.sessions.begin() as writer:
                await e.db.hold(writer, e.link.agent_ref, e.link.owner_user_id, "owner")
        elif change == "handed_over":
            other = str((await e.live.users.create_user(User(email="next-owner@example.com"))).id)
            async with e.db.sessions.begin() as writer:
                await e.db.hold(writer, e.link.agent_ref, e.link.owner_user_id, "shared")
                await e.db.hold(writer, e.link.agent_ref, other, "owner")
        e.channel.bot.request.enqueue("answerCallbackQuery", result=True)
        assert await e.channel.handle_update(press(e, 940, selected.id, message_id=911))
        await e.channel._drain_ingress()
        assert len(calls) == 1, e.channel.bot.request.calls[-1]
        async with e.db.sessions() as reader:
            root = await reader.scalar(select(TelegramActRow))
            assert root.body["source"] == "suggestion" and root.body["origin"]["anchor_outbox_id"] == identity
            card = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["assignment_intent"]["draft_id"].as_string() == root.id))
        message(e.channel.bot.request, identity=941)
        e.delivery_clock.advance(2)
        assert await e.sender.tick() == 1
        await e.sender.drain()
        assert not e.dispatch_errors, e.dispatch_errors
        async with e.db.sessions() as reader:
            assert (await reader.get(TelegramOutboxRow, card.id)).state == "sent"
    finally:
        await owner.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("work_exports", ["done_suggestion_event"], indirect=True)
async def test_every_press_without_access_says_the_synth_is_not_available(work_exports, monkeypatch):
    """Also the second press, and after the bot has noticed that access is gone."""
    from test_telegram_callback_commands import press
    from test_telegram_notification_runtime import runtime

    e = work_exports
    owner = await runtime(e)

    async def model(**_kwargs):
        raise AssertionError("a person without access cannot draft")

    monkeypatch.setattr("app.telegram_bots.assign.run_oneshot_llm", model)
    try:
        _plans, _identity, selected = await ready_suggestion(e)
        async with e.db.sessions.begin() as writer:
            await e.db.hold(writer, e.link.agent_ref, e.link.owner_user_id, None)
        for update, noticed in ((950, False), (951, False), (952, True)):
            if noticed:
                e.channel.link = await e.db.links.set_health(e.link.id, "agent_unavailable", holds=True, expected_token_revision=e.link.token_revision)
            before = len(e.channel.bot.request.calls)
            e.channel.bot.request.enqueue("answerCallbackQuery", result=True)
            assert await e.channel.handle_update(press(e, update, selected.id, message_id=911))
            await e.channel._drain_ingress()
            sent = e.channel.bot.request.calls[before:]
            assert [(call.endpoint, call.parameters.get("text")) for call in sent] == [("answerCallbackQuery", "This synth is not available to you.")], update
        async with e.db.sessions() as reader:
            assert not list(await reader.scalars(select(TelegramActRow)))
    finally:
        await owner.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("work_exports", ["done_suggestion_event"], indirect=True)
@pytest.mark.parametrize("mode", ["fallback", "edit"])
async def test_suggestion_private_draft_keeps_real_manual_criteria_and_edit_inputs(work_exports, monkeypatch, mode):
    import json

    from _telegram_bot_test_support import update_payload
    from sqlalchemy import func
    from telegram import Update
    from test_telegram_callback_commands import press
    from test_telegram_notification_runtime import runtime

    from deerflow.persistence.agent_instances.work import AgentWorkRow
    from deerflow.persistence.telegram_bots.model import TelegramInboundMarkRow

    e, calls = work_exports, []
    owner = await runtime(e)

    async def model(**kwargs):
        calls.append(kwargs)
        if mode == "fallback":
            return "invalid extraction"
        return json.dumps({"objective": "Review the older evidence next." if len(calls) == 1 else "Review both sources", "success_criteria": "List verified references"})

    monkeypatch.setattr("app.telegram_bots.assign.run_oneshot_llm", model)
    monkeypatch.setattr("app.telegram_bots.assign.get_app_config", lambda: e.live.config)
    try:
        _plans, identity = await prepare(e)
        message(e.channel.bot.request, "sendDocument", identity=890)
        message(e.channel.bot.request, identity=891)
        for _ in range(2):
            assert await e.sender.tick() == 1
            await e.sender.drain()
            e.delivery_clock.advance(2)
        async with e.db.sessions() as reader:
            selected = await reader.scalar(select(TelegramCallbackRow).where(TelegramCallbackRow.payload["anchor_outbox_id"].as_string() == identity, TelegramCallbackRow.kind == "assign_from_suggestion"))
            before = await reader.scalar(select(func.count()).select_from(AgentWorkRow))
        e.channel.bot.request.enqueue("answerCallbackQuery", result=True)
        assert await e.channel.handle_update(press(e, 892, selected.id, message_id=891))
        await e.channel._drain_ingress()
        async with e.db.sessions() as reader:
            root = await reader.scalar(select(TelegramActRow))
            assert root is not None and root.body["origin"]["message_id"] == 891
            root_id = root.id
        if mode == "edit":
            message(e.channel.bot.request, identity=893)
            assert await e.sender.tick() == 1
            await e.sender.drain()
            e.delivery_clock.advance(2)
            async with e.db.sessions() as reader:
                edit = await reader.scalar(select(TelegramCallbackRow).where(TelegramCallbackRow.target_id == root_id, TelegramCallbackRow.kind == "assign_edit"))
            e.channel.bot.request.enqueue("answerCallbackQuery", result=True)
            assert await e.channel.handle_update(press(e, 894, edit.id, message_id=893))
            await e.channel._drain_ingress()
        async with e.db.sessions() as reader:
            prompt = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["assignment_prompt_intent"]["draft_id"].as_string() == root_id))
            assert prompt is not None and prompt.parts, e.dispatch_errors
        message(e.channel.bot.request, identity=895)
        assert await e.sender.tick() == 1
        await e.sender.drain()
        e.delivery_clock.advance(2)
        text = "List every verified correction" if mode == "fallback" else "Include both sources"
        raw = update_payload(896, account=e.link.chat_id, text=text)
        raw["message"]["reply_to_message"] = {"message_id": 895, "date": raw["message"]["date"], "chat": raw["message"]["chat"], "from": {"id": e.link.bot_id, "is_bot": True, "first_name": "Fixture bot"}, "text": "Assignment prompt"}
        update = Update.de_json(raw, e.channel.bot)
        assert await e.channel.handle_update(update)
        await e.channel._drain_ingress()
        async with e.db.sessions() as reader:
            mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 896, e.link.chat_id))
            assert mark is not None and mark.route_kind == ("assignment_criteria" if mode == "fallback" else "assignment_draft")
            completed = await reader.get(TelegramActRow, mark.route_target_id)
            assert completed.body["version"] == 1 and not completed.operation_ids
            if mode == "fallback":
                assert completed.id == root_id and completed.body["source"] == "fallback"
                assert completed.body["criteria_origin"]["message_id"] == 896
                assert completed.body["draft"]["success_criteria"] == text
            else:
                assert completed.id != root_id and completed.body["source"] == "edit" and completed.body["origin"]["message_id"] == 896
                original = await reader.get(TelegramActRow, root_id)
                assert original.state == "refused" and original.reason == "replaced"
            assert await reader.scalar(select(func.count()).select_from(AgentWorkRow)) == before
            assert not list(await reader.scalars(select(TelegramInboundMarkRow).where(TelegramInboundMarkRow.message_id == 891)))
            card = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["assignment_intent"]["draft_id"].as_string() == completed.id))
            assert card.parts
        assert len(calls) == (1 if mode == "fallback" else 2)
        assert await e.channel.handle_update(update)
        await e.channel._drain_ingress()
        assert len(calls) == (1 if mode == "fallback" else 2)
        assert not e.dispatch_errors, e.dispatch_errors
    finally:
        await owner.stop()


async def accept_result(e, person):
    """The synth's owner accepts the result that is waiting for review, as the web does."""
    from deerflow.agent_instances.work_contract import WorkCommand
    from deerflow.spaces.contract import PrincipalRef

    actor = PrincipalRef("human", person)
    work = await e.human.work.get(actor=actor, instance_id=e.link.agent_ref, work_id=e.result["id"])
    request = await e.human.get(actor=actor, request_id=work["human_input_request_id"])
    await e.human.work.command(
        actor=actor,
        instance_id=e.link.agent_ref,
        work_id=work["id"],
        request=WorkCommand(
            operation_id=uuid4().hex,
            expected_revision=work["revision"],
            expected_assignment_revision=work["assignment_revision"],
            action="accept",
            outcome_id=work["outcome_id"],
            evidence_revision=work["outcome"]["evidence_revision"],
            basis="outcome_statement",
            acknowledge_unchecked_sources=True,
            request_basis=dict(id=request["id"], revision=request["revision"], request_revision=request["request_revision"], response_ids=[]),
        ),
        can_stop=False,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("work_exports", ["waiting_suggestion_event", "review_suggestion_event"], indirect=True)
@pytest.mark.parametrize("accepted_by", ["the reader as owner", "a new owner"])
async def test_an_old_result_card_whose_result_was_accepted_gives_everyone_with_access_the_same_reply(work_exports, monkeypatch, accepted_by):
    """Nobody can draft from a result that has since been accepted: the owner of the card and a person it
    was handed over from are both told that nothing is waiting, never to tap again."""
    import json

    from test_telegram_callback_commands import press
    from test_telegram_notification_runtime import runtime
    from test_telegram_work_review_event_delivery import queued

    from app.gateway.auth.models import User
    from app.telegram_bots.work_review_event_delivery import WorkReviewEventDelivery

    e, calls = work_exports, []
    owner = await runtime(e)

    async def model(**kwargs):
        calls.append(kwargs)
        return json.dumps({"objective": "Review the older evidence next.", "success_criteria": "List verified references"})

    monkeypatch.setattr("app.telegram_bots.assign.run_oneshot_llm", model)
    monkeypatch.setattr("app.telegram_bots.assign.get_app_config", lambda: e.live.config)
    try:
        if hasattr(e, "reviewer"):
            with before_tasks():
                _plans, _identity, selected = await ready_suggestion(e)
        else:
            plans, identity = await queued(e)
            assert await WorkReviewEventDelivery(plans).materialize(e.link, identity)
            for endpoint, message_id in (("sendDocument", 980), ("sendMessage", 911)):
                message(e.channel.bot.request, endpoint, identity=message_id)
                assert await e.sender.tick() == 1
                await e.sender.drain()
                e.delivery_clock.advance(2)
            async with e.db.sessions() as reader:
                selected = await reader.scalar(select(TelegramCallbackRow).where(TelegramCallbackRow.kind == "assign_from_suggestion"))
        if accepted_by == "a new owner":
            successor = getattr(e, "reviewer", None) or await e.live.users.create_user(User(email="next-owner@example.com"))
            async with e.db.sessions.begin() as writer:
                await e.db.hold(writer, e.link.agent_ref, e.link.owner_user_id, "shared")
                await e.db.hold(writer, e.link.agent_ref, str(successor.id), "owner")
                await in_hand_of(writer, e.link.agent_ref, str(successor.id))
            await accept_result(e, str(successor.id))
        else:
            async with e.db.sessions.begin() as writer:
                await e.db.hold(writer, e.link.agent_ref, e.link.owner_user_id, "owner")
            await accept_result(e, e.link.owner_user_id)
        before = len(e.channel.bot.request.calls)
        e.channel.bot.request.enqueue("answerCallbackQuery", result=True)
        assert await e.channel.handle_update(press(e, 960, selected.id, message_id=911))
        await e.channel._drain_ingress()
        for _ in range(3):
            message(e.channel.bot.request, identity=961)
            e.delivery_clock.advance(5)
            if await e.sender.tick():
                await e.sender.drain()
        told = [call.parameters["text"] for call in e.channel.bot.request.calls[before:] if call.endpoint in {"answerCallbackQuery", "sendMessage"} and call.parameters.get("text")]
        assert told == ["Nothing is waiting on this any more."], told
        assert not calls
        async with e.db.sessions() as reader:
            assert not list(await reader.scalars(select(TelegramActRow)))
    finally:
        await owner.stop()
