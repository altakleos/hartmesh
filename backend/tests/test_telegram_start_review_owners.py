"""A stale Start's review rechecks its actual owners and keeps their records.

These cases use the journeys of test_telegram_start_review_reply. They live
apart so the two files can run in different test processes.
"""

import pytest
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from test_telegram_notification_runtime import runtime
from test_telegram_start_review_reply import foreign_promise, saved_start_refusal, submit_current_work
from test_telegram_work_preview_recovery import dispatch
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_telegram_work_start_controls import start_control
from test_work_attention_pages import work_pages as work_pages

from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow, TelegramOutboxRow


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["inspect", "manager", "handover", "cleanup", "operation", "witness_message", "witness_expiry"])
async def test_last_review_reply_fence_rechecks_actual_owners(work_delivery, monkeypatch, change, *, journal=False, composite=False):
    from app.gateway.auth.models import User

    e = work_delivery
    if journal:
        button, refused, result = await saved_start_refusal(e, monkeypatch, composite=composite)
        operation_id = refused.id
    else:
        _plans, _controller, button = await start_control(e, monkeypatch)
        result = await submit_current_work(e)
        operation_id = button.id
    owner = await runtime(e, preserve=True)
    try:
        if journal:
            await owner.chat.executions.observe(e.link, refused.id, guard=owner.chat.guard(e.channel, e.link))
        else:
            await owner.chat.start_reviews.open(
                e.link,
                button.id,
                query_id="last-review-query",
                chat_id=e.link.chat_id,
                message_id=button.message_id,
                message_thread_id=None,
                guard=owner.chat.guard(e.channel, e.link),
            )
        async with e.db.sessions() as reader:
            row = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["work_start_refusal_intent"]["reason"].as_string() == "awaiting-review"))
            assert row is not None and row.parts
            e.identity = row.id
            cleanup_id = row.payload["work_start_refusal_intent"]["cleanup_id"]
            witness_id = row.payload["work_start_refusal_intent"]["gesture_id"]
        if not journal:
            e.channel.bot.request.enqueue("editMessageReplyMarkup", result=True)
            e.clock.advance(5)
            assert await e.sender.tick() == 1
            await e.sender.drain()
        sources = e.channel._services.work_result_sources
        original, changed = sources.settings.get, []

        async def retire(*args, **kwargs):
            settings = await original(*args, **kwargs)
            if not changed:
                changed.append(True)
                if change == "handover":
                    colleague = await e.live.users.create_user(User(email="current-reviewer@example.test"))
                    async with e.db.sessions.begin() as writer:
                        await e.db.hold(writer, e.instance.id, e.link.owner_user_id, "shared", next_owner=str(colleague.id))
                elif change == "operation":
                    await foreign_promise(e, operation_id)
                else:
                    async with e.db.sessions.begin() as writer:
                        if change == "cleanup":
                            (await writer.get(TelegramOutboxRow, cleanup_id)).chat_id += 1
                        elif change == "witness_message":
                            (await writer.get(TelegramCallbackRow, witness_id)).message_id += 1
                        elif change == "witness_expiry":
                            from datetime import timedelta

                            (await writer.get(TelegramCallbackRow, witness_id)).expires_at += timedelta(days=1)
                        elif change == "journal":
                            (await writer.get(TelegramActRow, operation_id)).attempts += 1
                        elif change == "origin":
                            await writer.delete(await writer.get(TelegramCallbackRow, button.id))
                        else:
                            await e.db.hold(writer, e.instance.id, e.link.owner_user_id, None if change == "inspect" else "shared")
            return settings

        monkeypatch.setattr(sources.settings, "get", retire)
        before = len(e.channel.bot.request.calls)
        e.clock.advance(5)
        assert await e.sender.tick() == 1
        await e.sender.drain()
        assert changed
        assert not [call for call in e.channel.bot.request.calls[before:] if call.endpoint in {"sendMessage", "sendDocument", "sendMediaGroup"}]
        async with e.db.sessions() as reader:
            if not journal:
                assert await reader.get(TelegramActRow, button.id) is None
            else:
                assert (await reader.get(TelegramActRow, operation_id)).body == dict(refused.body)
            promise = await reader.scalar(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.activation_id == operation_id))
            if change == "operation":
                assert promise is not None and promise.work_id != result["id"] and promise.run_id is None
            else:
                assert promise is None
        assert not e.launches
    finally:
        await owner.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("composite,change", [(False, "inspect"), (False, "operation"), (False, "journal"), (True, "manager"), (True, "handover"), (True, "origin"), (True, "witness_expiry")])
async def test_saved_refusal_review_rechecks_source_and_native_absence(work_delivery, monkeypatch, composite, change):
    await test_last_review_reply_fence_rechecks_actual_owners(work_delivery, monkeypatch, change, journal=True, composite=composite)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["expired", "late_expired", "role"])
async def test_ineligible_saved_start_commits_no_review_owner(work_delivery, monkeypatch, change):
    import app.gateway.authz as authz
    import app.telegram_bots.work_start_review_replies as module

    e = work_delivery
    _button, refused, _result = await saved_start_refusal(e, monkeypatch)
    owner = await runtime(e, preserve=True)
    prepare, resolve, active, calls = module.prepare_attention, authz.resolve_route_permissions, [], []

    async def held_permissions(*args, **kwargs):
        held = await resolve(*args, **kwargs)
        return [value for value in held if value != "agents:write"] if active and change == "role" else held

    async def prepared(*args, **kwargs):
        current = await prepare(*args, **kwargs)

        async def check(**options):
            if options.get("session") is not None:
                active.append(True)
                calls.append(True)
                if change == "expired" and len(calls) == 1 or change == "late_expired" and len(calls) == 2:
                    e.clock.advance((owner.host.callbacks.config.callbacks.max_age_days + 1) * 86400)
            try:
                return await current(**options)
            finally:
                active.clear()

        return check

    monkeypatch.setattr(authz, "resolve_route_permissions", held_permissions)
    monkeypatch.setattr(module, "prepare_attention", prepared)
    try:
        assert await owner.chat.start_reviews.from_act(e.link, refused.id, guard=owner.chat.guard(e.channel, e.link)) is None
        assert calls
        async with e.db.sessions() as reader:
            assert await reader.scalar(select(TelegramOutboxRow.id).where(TelegramOutboxRow.payload["work_start_refusal_intent"]["act_id"].as_string() == refused.id)) is None
            actual = await reader.get(TelegramActRow, refused.id)
            assert actual.body == dict(refused.body) and actual.attempts == refused.attempts
        assert not e.launches
    finally:
        await owner.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("composite", [False, True])
@pytest.mark.parametrize("missing_intent", [False, True])
async def test_aged_pending_review_keeps_actual_saved_admission_family(work_delivery, monkeypatch, composite, missing_intent):
    from datetime import timedelta

    from app.telegram_bots.retention import sweep_rows
    from app.telegram_bots.work_delegate_actions import delegate_source

    e = work_delivery
    button, refused, _result = await saved_start_refusal(e, monkeypatch, composite=composite)
    required = {refused.id}
    if composite:
        primary = await e.acts._work_record(button.id)
        required.update({primary.id, delegate_source(primary)["draft_id"]})
    owner = await runtime(e, preserve=True)

    async def interrupted(*args, **kwargs):
        raise RuntimeError("preserve the actual committed handoff before materialization")

    monkeypatch.setattr(owner.chat.start_reviews, "materialize", interrupted)
    try:
        identity = await owner.chat.executions.observe(e.link, refused.id, guard=owner.chat.guard(e.channel, e.link))
        async with e.db.sessions.begin() as writer:
            row = await writer.get(TelegramOutboxRow, identity)
            assert row.parts == []
            assert await writer.scalar(select(TelegramOutboxRow.id).where(TelegramOutboxRow.payload["work_execution_intent"]["act_id"].as_string() == refused.id)) is None
            if missing_intent:
                row.payload = {"presentation_version": 0}
        later = e.clock.now() + timedelta(days=401)
        for _ in range(2):
            await owner.host.callbacks.sweep(later)
            await sweep_rows(e.db.sessions, later, callback_max_age_days=owner.host.callbacks.config.callbacks.max_age_days)
        async with e.db.sessions() as reader:
            for actual_id in required:
                assert await reader.get(TelegramActRow, actual_id) is not None, actual_id
            assert await reader.get(TelegramCallbackRow, button.id) is not None
            assert await reader.get(TelegramOutboxRow, button.payload["anchor_outbox_id"]) is not None
            assert await reader.get(TelegramOutboxRow, identity) is not None
        assert not e.launches
    finally:
        await owner.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_intent", [False, True])
@pytest.mark.parametrize("foreign_kind", ["direct", "composite"])
async def test_saved_review_retention_rejects_another_actual_work_ack(work_delivery, monkeypatch, missing_intent, foreign_kind):
    from copy import deepcopy
    from datetime import timedelta

    from _telegram_bot_test_support import make_update
    from test_telegram_work_interaction_delivery import guard_for
    from test_telegram_work_start import prepare_startable

    from app.telegram_bots.producer import _item
    from app.telegram_bots.work_news_delivery import WorkNewsSources
    from app.telegram_bots.work_start_refresh_retention import refresh_dependencies
    from app.telegram_bots.work_view_delivery import WorkViewPlans
    from app.telegram_bots.work_view_origins import anchor_signature
    from app.telegram_bots.work_view_sources import WorkViewReader

    e = work_delivery
    _own_button, refused, _result = await saved_start_refusal(e, monkeypatch)
    owner = await runtime(e, preserve=True)

    async def interrupted(*args, **kwargs):
        raise RuntimeError("keep the actual review intent pending")

    monkeypatch.setattr(owner.chat.start_reviews, "materialize", interrupted)
    try:
        identity = await owner.chat.executions.observe(e.link, refused.id, guard=owner.chat.guard(e.channel, e.link))
        async with e.db.sessions.begin() as writer:
            for pending in await writer.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.state == "pending")):
                pending.not_before = owner.host.outbox.clock() + timedelta(hours=1)
        if foreign_kind == "composite":
            from test_telegram_assignment_card_delivery import prepare_card, save_card

            plans, _draft, _inbox = await prepare_card(e, objective="An independent assignment")
            await prepare_startable(e, monkeypatch)
            await dispatch(e, 6611)
            foreign_control, saved = await save_card(e, plans, kind="assign_start")
            primary = await e.acts.check(saved.id)
            assert primary.state == "done"
            foreign_id = foreign_control.id
        else:
            await prepare_startable(e, monkeypatch)
            plans = WorkViewPlans(reader=WorkViewReader(work=e.human.work, authority=e.live.authority, links=e.db.links, clock=e.sender.outbox.clock), outbox=e.sender.outbox, callbacks=e.channel._services.callbacks)
            e.channel._services.work_view_sources = WorkNewsSources(plans)
            inbox, _ = await e.sender.outbox.inbox.accept(e.link, make_update(6600, account=e.link.chat_id, text="/work"), sanitized_input={"command": "work"})
            e.identity = await plans.command(e.link, inbox, guard=await guard_for(e))
            await dispatch(e, 6601)
            async with e.db.sessions() as reader:
                detail = await reader.scalar(select(TelegramCallbackRow).where(TelegramCallbackRow.kind == "work_details", TelegramCallbackRow.target_id == e.work["id"]))
            e.identity = await plans.open(e.link, detail.id, query_id="independent-work-preview", chat_id=e.link.chat_id, message_id=6601, message_thread_id=None, guard=await guard_for(e))
            await dispatch(e, 6602)
            async with e.db.sessions() as reader:
                foreign_id = await reader.scalar(select(TelegramCallbackRow.id).where(TelegramCallbackRow.kind == "work_start", TelegramCallbackRow.target_id == e.work["id"]))
        assert not e.dispatch_errors, e.dispatch_errors
        async with e.db.sessions.begin() as writer:
            foreign = await writer.get(TelegramCallbackRow, foreign_id)
            parent = await writer.get(TelegramOutboxRow, foreign.payload["anchor_outbox_id"])
            reply = await writer.get(TelegramOutboxRow, identity)
            intent = deepcopy(reply.payload["work_start_refusal_intent"])
            intent.update(callback_id=foreign.id, anchor_outbox_id=parent.id, presentation_version=foreign.payload["presentation_version"], anchor_signature=anchor_signature(_item(parent)))
            witness = await writer.get(TelegramCallbackRow, intent["gesture_id"])
            witness.payload, witness.message_id = intent, foreign.message_id
            reply.payload = {"presentation_version": 0} if missing_intent else {**reply.payload, "work_start_refusal_intent": intent}
            foreign_group, foreign_parent = foreign.group_id, parent.id
        async with e.db.sessions() as reader:
            pinned = await refresh_dependencies(reader, e.sender.outbox.clock() + timedelta(days=401))
            assert foreign_group not in pinned.groups
            assert foreign_parent not in pinned.deliveries
            assert identity in pinned.deliveries
        assert not e.launches
    finally:
        await owner.stop()


async def ready_response(e, monkeypatch):
    from test_telegram_voice_continuations import pending_voice_child

    from app.gateway import work_execution

    # This existing recorded transport fails before native admission. Its
    # original intent/unknown-call count survive into the real refused retry.
    acts, primary, original = await pending_voice_child(e, monkeypatch)
    e.acts = acts
    monkeypatch.setattr(work_execution, "activate_work", original)
    record = await e.human.work.get(actor=e.actor, instance_id=e.instance.id, work_id=primary.work_id)
    return record, None, primary, primary.continuation["request_activation"]["outcome_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["decide", "respond"])
async def test_aged_request_review_handoff_retains_actual_request_confirmation(work_delivery, monkeypatch, kind, *, delivered=False):
    from datetime import timedelta

    from test_telegram_request_continuations import ready_decision
    from test_telegram_work_outcome_delivery import clear_outcome_cleanup

    from app.gateway import work_execution
    from app.telegram_bots.retention import sweep_rows

    e = work_delivery
    native, results, native_errors = work_execution.activate_work, [], []

    async def submitted(*args, **kwargs):
        e.work = await e.human.work.get(actor=e.actor, instance_id=e.instance.id, work_id=kwargs["work_id"])
        results.append(await submit_current_work(e))
        assert results[-1]["status"] == "submitted", (kind, results[-1], kwargs["work_id"], e.work["id"])
        try:
            return await native(*args, **kwargs)
        except Exception as error:
            import traceback

            native_errors.append("".join(traceback.format_exception(error)))
            raise

    # The voice fixture replaces/restores this same hook while recording its
    # initial unavailable transport. One patch stack must own the whole lifetime.
    monkeypatch.setattr(work_execution, "activate_work", submitted)
    record, _request, parent, outcome_id = await (ready_decision(e, monkeypatch) if kind == "decide" else ready_response(e, monkeypatch))
    e.work, e.outcome_identity, e.identity = record, outcome_id, outcome_id
    if kind == "decide":
        from test_telegram_work_execution_outcomes import dispatch_edit

        await dispatch_edit(e, 802)
    else:
        await clear_outcome_cleanup(e)
        await dispatch(e, 6464)
    assert not e.dispatch_errors, e.dispatch_errors
    parent = await e.acts._work_record(parent.id)
    assert "work_outcome" in parent.continuation
    primary = await e.acts.resume_continuation(parent.id)
    child = await e.acts._work_record(primary.continuation["activation_continuation"]["child_id"])
    assert results
    assert results[0]["id"] == child.work_id, (results, child.work_id, e.work["id"])
    assert results[0]["status"] == "submitted", results[0]
    assert child.state in {"refused", "conflict"} and child.reason == "awaiting-review" and len(results) == 1, "\n".join(native_errors)
    owner = await runtime(e, preserve=True)

    async def interrupted(*args, **kwargs):
        raise RuntimeError("keep the real pending review handoff")

    if not delivered:
        monkeypatch.setattr(owner.chat.start_reviews, "materialize", interrupted)
    try:
        identity = await owner.chat.executions.observe(e.link, child.id, guard=owner.chat.guard(e.channel, e.link))
        async with e.db.sessions() as reader:
            row = await reader.get(TelegramOutboxRow, identity)
            assert row.payload.get("work_start_refusal_intent", {}).get("mode") == "act"
            assert bool(row.parts) is delivered
            assert await reader.scalar(select(TelegramOutboxRow.id).where(TelegramOutboxRow.payload["work_execution_intent"]["act_id"].as_string() == child.id)) is None
        if delivered:
            e.identity = identity
            await dispatch(e, 6466)
            assert not e.dispatch_errors, e.dispatch_errors
            async with e.db.sessions() as reader:
                row = await reader.get(TelegramOutboxRow, identity)
                assert row.state == "sent" and any("The complete current review result." in part.get("html", "") for part in row.parts)
                groups = [part["callback_group_id"] for part in row.parts if "callback_group_id" in part]
                controls = list(await reader.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.group_id.in_(groups))))
                assert controls and all(control.payload["presentation_pending"] is False for control in controls)
                assert await reader.get(TelegramCallbackRow, child.id) is None
            assert not e.launches
            return
        later = e.clock() + timedelta(days=401)
        for _ in range(2):
            await owner.host.callbacks.sweep(later)
            await sweep_rows(e.db.sessions, later, callback_max_age_days=owner.host.callbacks.config.callbacks.max_age_days)
        async with e.db.sessions() as reader:
            assert await reader.get(TelegramActRow, parent.id) is not None
            assert await reader.get(TelegramActRow, child.id) is not None
            for outbox_id in (identity, outcome_id, primary.continuation["request_activation"]["origin"]["anchor_outbox_id"]):
                assert await reader.get(TelegramOutboxRow, outbox_id) is not None
            assert await reader.get(TelegramCallbackRow, parent.id) is not None
        assert not e.launches
    finally:
        await owner.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["decide", "respond"])
async def test_request_start_refusal_delivers_actual_current_full_review(work_delivery, monkeypatch, kind):
    await test_aged_request_review_handoff_retains_actual_request_confirmation(work_delivery, monkeypatch, kind, delivered=True)
