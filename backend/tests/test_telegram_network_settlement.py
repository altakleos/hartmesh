"""A synth's network answer keeps its outcome across Stop, waits and restart."""

import asyncio
from types import MappingProxyType, SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from test_telegram_bot_handlers import sent
from test_telegram_callback_commands import drain
from test_telegram_instance_network_cards import network as network
from test_telegram_instance_network_cards import offer
from test_telegram_instance_publication import publication as publication
from test_telegram_publication_observation import run_row
from test_telegram_publication_primary import _primary

from app.channels.execution import ChannelExecutionBusyError
from app.channels.execution_client import ValidatedRun
from app.channels.outcomes import capture_creation_refusal
from app.gateway.channel_execution import receipt_from_run_kwargs
from app.telegram_bots.producer import _item, validate_publication_outcome
from app.telegram_bots.turns import ChatTurns, _Turn
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow, TelegramOutboxRow

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def staged(network, request):
    e = network
    e.bus.get_inbound_nowait()
    e.bus.inbound_task_done()
    await offer(e)
    e.request.enqueue("sendMessage", result=sent(e, identity=701))
    await drain(e)
    option = getattr(request, "param", "allow_temporary")
    async with e.db.sessions() as reader:
        rows = await reader.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.kind == "network"))
        identity = next(row.id for row in rows if row.payload["option_id"] == option)
    await e.services.human_inputs.execute_callback(e.channel, await e.services.callbacks.get(identity), update_id=1502)
    e.stage = e.services.turns.accept_staged.await_args.args[1]
    e.coordinator.host = e.services
    e.turns = ChatTurns(e.services)
    e.services.prepare_ingress_values = AsyncMock(return_value={"name": "Fixture employee"})
    return e


@pytest_asyncio.fixture
async def dispatched(staged):
    e = staged
    attempt = await e.host.capture(e.link, thread_id=e.thread_id, endpoint_id=e.http_client.endpoint_id)
    record = await e.inbox.reserve_callback_publication(e.link, e.stage.callback_id, thread_id=e.thread_id, endpoint_id=e.http_client.endpoint_id, guard=attempt.create_guard)
    record = await e.coordinator.dispatch_record(record, e.link)
    e.incoming = e.bus.get_inbound_nowait()
    e.bus.inbound_task_done()
    e.guard = attempt.read_guard
    e.turn = _Turn(e.channel, e.link, e.incoming, e.stage.origins, callback_id=e.stage.callback_id, record=record)
    e.turns._turns[(e.link.id, None)] = e.turn
    e.turns._observer = SimpleNamespace(watch=AsyncMock(), read_run=AsyncMock(), plan_final=AsyncMock(return_value="generic-stop"))
    e.turns._prepare = AsyncMock(return_value=True)
    e.turns._view = AsyncMock()
    e.turns._complete = AsyncMock()
    return e


async def interrupt(e, reason, status="interrupted"):
    record = await e.inbox.bind_publication_run(e.turn.record, run_id="interrupted-choice", guard=e.guard)
    row = run_row(record, run_id=record.run_id)
    row.update(status=status, stop_reason=reason, metadata={"channel_turn_id": record.publication_id})
    run = ValidatedRun(MappingProxyType(row), receipt_from_run_kwargs(row["kwargs"]))
    e.turns.observer.read_run.return_value = run
    return record, run


async def saved_outcome(e):
    async with e.db.sessions() as reader:
        identity = await reader.scalar(select(TelegramOutboxRow.id).where(TelegramOutboxRow.dedupe_key == "reply:" + e.turn.record.turn_id))
    assert identity
    item = _item(await _primary(e.db, identity))
    return validate_publication_outcome(item).source_ref["key"], bool(item.payload["product_keyboard_basis"])


@pytest.mark.parametrize("reason", [None, "network-allow-unapplied"])
async def test_operator_evidence_keeps_interruption_and_suppresses_retry(dispatched, reason):
    from dataclasses import replace

    from app.channels.run_errors import _issue_run_error
    from app.telegram_bots.publication import channel_execution_scope

    e = dispatched
    record, run = await interrupt(e, reason, "error")
    facts = dict(name="ResidentInterrupted", reason="operator", cause=None, status=None)
    evidence = _issue_run_error(channel_execution_scope(record), record.run_id, facts)
    e.turns.observer.read_run.return_value = replace(run, error_evidence=evidence)
    await asyncio.wait_for(e.turns._drive(e.turn), 4)
    assert await saved_outcome(e) == ("refused.interrupted", False)
    e.request.enqueue("editMessageText", result=sent(e, identity=701))
    e.request.enqueue("sendMessage", result=sent(e, identity=702))
    await drain(e)
    await drain(e)
    messages = [call.parameters["text"] for call in e.request.calls if call.endpoint == "sendMessage"]
    assert len(messages) == 2
    assert ("didn’t take effect" in messages[-1]) == bool(reason)


@pytest.mark.parametrize("restart", [False, True])
async def test_operator_stopped_before_allow(dispatched, restart):
    e = dispatched
    record, run = await interrupt(e, "network-allow-unapplied", "error")
    if restart:
        await e.coordinator._close_run(record, e.link, run, e.guard, answered=False)
    else:
        await asyncio.wait_for(e.turns._drive(e.turn), 4)
    assert await saved_outcome(e) == ("net.unapplied", False)


async def test_accepted_stop_keeps_proved_unapplied_guidance(dispatched):
    e = dispatched
    await interrupt(e, "network-allow-unapplied")
    e.turn.stop_requested, e.turn.stop_status, e.turn.stop_id = True, "requested", "accepted-stop"
    await asyncio.wait_for(e.turns._drive(e.turn), 4)
    e.turns.observer.plan_final.assert_not_awaited()
    assert e.turn.waiting_dropped
    assert await saved_outcome(e) == ("net.unapplied", False)


@pytest.mark.parametrize("staged,retry", [("allow_temporary", False), ("deny", True)], indirect=["staged"])
@pytest.mark.parametrize("restart", [False, True])
async def test_unknown_interruption_never_offers_an_allow_retry(dispatched, restart, retry):
    e = dispatched
    record, run = await interrupt(e, None)
    if restart:
        await e.coordinator._close_run(record, e.link, run, e.guard, answered=False)
    else:
        await asyncio.wait_for(e.turns._drive(e.turn), 4)
    assert await saved_outcome(e) == ("error.generic", retry)


async def test_expiry_during_waiting_notice_wins_at_deadline(dispatched, monkeypatch):
    e = dispatched
    e.turn.refusal = capture_creation_refusal(e.incoming.execution_context, ChannelExecutionBusyError())
    e.turns.observer.read_run.return_value = None
    conversations = e.http_app.state.agent_conversations
    monkeypatch.setattr(conversations, "execution", AsyncMock(return_value=SimpleNamespace(instance=await e.live.authority.instance_view(e.link))))
    expired = AsyncMock(return_value=False)
    monkeypatch.setattr("app.telegram_bots.network.expired_choice", expired)

    async def notice(turn, failure):
        assert failure.retry_later
        turn.waiting_since = turn.channel._time() - e.services.config.queue.max_wait_seconds
        expired.return_value = True

    e.turns._waiting_notice = notice
    await asyncio.wait_for(e.turns._drive(e.turn), 4)
    assert await saved_outcome(e) == ("net.expired", False)
    assert e.bus.inbound_queue.empty()


@pytest.mark.parametrize("expired", [False, True])
async def test_restart_rechecks_staged_choice_before_offering_retry(staged, monkeypatch, expired):
    e = staged
    prove = AsyncMock(return_value=expired)
    monkeypatch.setattr("app.telegram_bots.network.expired_choice", prove)
    page = await e.inbox.prepublication_page(link_id=e.link.id)
    entry = next(item for item in page.entries if item.input_owner_callback_id == e.stage.callback_id)
    await e.turns._recover_input(entry, lambda: True)
    async with e.db.sessions() as reader:
        act = await reader.get(TelegramActRow, e.stage.callback_id)
        rows = await reader.scalars(select(TelegramOutboxRow))
        outcome = next(row for row in rows if row.payload.get("input_owner_callback_id") == e.stage.callback_id)
        assert outcome.parts[0]["source_ref"]["key"] == ("net.expired" if expired else "chat.restarted")
        assert bool(outcome.payload["product_keyboard_basis"]) is not expired
        if expired:
            assert (act.state, act.reason, act.attempts) == ("refused", "network-request-expired", 0)
    assert e.bus.inbound_queue.empty()


@pytest.mark.parametrize("locale", ["en-US", "zh-CN"])
@pytest.mark.parametrize("option,former,current", [("allow_temporary", "net.allowed", "net.chose_allow"), ("deny", "net.kept", "net.chose_deny"), (None, "net.cancelled", "net.cancelled_request")])
async def test_queued_legacy_receipt_delivers_only_the_choice(network, monkeypatch, locale, option, former, current):
    from app.telegram_bots.human_input import render

    e = network
    await e.db.settings.update(e.link.owner_user_id, locale=locale)
    await offer(e)
    e.request.enqueue("sendMessage", result=sent(e, identity=701))
    await drain(e)

    def previous(key, language, **values):
        if key == "net.ask_instance":
            return "Allow the synth to reach example.test for 5 minutes? This would allow access from all its conversations and tasks." if locale == "en-US" else "是否允许此 AI 访问 example.test 5 分钟？此权限适用于它的所有对话和任务。"
        return render(former if key == current else key, language, **values)

    with monkeypatch.context() as old:
        old.setattr("app.telegram_bots.human_input.render", previous)
        if option is None:
            await e.services.human_inputs.before_plain_publication(e.channel, e.link, [e.origin])
        else:
            async with e.db.sessions() as reader:
                rows = await reader.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.kind == "network"))
                identity = next(row.id for row in rows if row.payload["option_id"] == option)
            await e.services.human_inputs.execute_callback(e.channel, await e.services.callbacks.get(identity), update_id=1502)
    e.request.enqueue("editMessageText", result=sent(e, identity=701))
    await drain(e)
    delivered = next(call.parameters["text"] for call in e.request.calls if call.endpoint == "editMessageText")
    values = {"host": "example.test", **({"minutes": 5} if option == "allow_temporary" else {})}
    assert render(current, locale, **values) in delivered
    assert render(former, locale, **values) not in delivered


async def test_old_interrupted_allow_button_is_neither_delivered_nor_accepted(dispatched, monkeypatch):
    e = dispatched
    record, run = await interrupt(e, None)
    # Emulate a previous release's planner, which did not consult the choice.
    with monkeypatch.context() as old:
        old.setattr(e.services.outbox.inbox, "read_publication_message", AsyncMock(return_value=("", {}, [], None)))
        result = await e.coordinator._close_run(record, e.link, run, e.guard, answered=False)
    parent = await _primary(e.db, result.outbox_id)
    assert parent.payload["product_keyboard_basis"][0][0]["kind"] == "retry_message"
    group = parent.parts[0]["callback_group_id"]
    async with e.db.sessions() as reader:
        callback_id = await reader.scalar(select(TelegramCallbackRow.id).where(TelegramCallbackRow.group_id == group))
    e.request.enqueue("editMessageText", result=sent(e, identity=701))
    e.request.enqueue("sendMessage", result=sent(e, identity=702))
    await drain(e)
    await drain(e)
    delivered = [call for call in e.request.calls if call.endpoint == "sendMessage"]
    assert len(delivered) == 2
    assert not delivered[-1].parameters.get("reply_markup", {}).get("inline_keyboard")
    with pytest.raises(ValueError, match="interrupted-network-answer"):
        await e.inbox.stage_callback_input(e.link, callback_id=callback_id, update_id=1600, chat_id=e.link.chat_id, message_id=702, message_thread_id=None, callbacks=e.services.callbacks, guard=e.guard)
    assert e.bus.inbound_queue.empty()


@pytest.mark.parametrize("staged", ["allow_temporary", "deny"], indirect=True)
async def test_busy_recheck_reads_the_original_answer_before_sandbox_capacity(dispatched, monkeypatch):
    from app.telegram_bots.instance_refusals import recheck_creation_refusal, validate_rechecked_refusal
    from app.telegram_bots.publication import channel_execution_scope
    from deerflow.agent_instances.contract import ResidentRunLimit

    e = dispatched
    refusal = capture_creation_refusal(e.incoming.execution_context, ChannelExecutionBusyError())
    conversations = e.http_app.state.agent_conversations
    monkeypatch.setattr(conversations, "execution", AsyncMock(return_value=SimpleNamespace(instance=await e.live.authority.instance_view(e.link))))
    expired = AsyncMock(return_value=False)
    monkeypatch.setattr("app.telegram_bots.network.expired_choice", expired)

    async def full(view, *, work):
        assert not work
        expired.assert_awaited_once_with(e.services.authority, e.link, e.thread_id, e.stage.human_message_kwargs)
        raise ResidentRunLimit(view.name)

    conversations.instances.residents.admit = full
    proof = await recheck_creation_refusal(e.services, e.link, e.turn.record, refusal)
    failure = validate_rechecked_refusal(proof, channel_execution_scope(e.turn.record))
    assert (failure.text_key, failure.retry_later) == ("busy.two_conversations", True)
    identity = await e.turns._publication_outcome(e.turn, "busy.gave_up", refusal=proof)
    outcome = validate_publication_outcome(_item(await _primary(e.db, identity)))
    assert outcome.source_ref["key"] == "busy.gave_up" and outcome.run_id is None
