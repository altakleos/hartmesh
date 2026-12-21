"""Actual SQL fixed outcomes; terminal run rows are explicit protocol fixtures."""

from copy import deepcopy
from dataclasses import replace
from types import MappingProxyType

import pytest
from _telegram_repository_test_support import db as db  # noqa: F401
from sqlalchemy import select
from test_telegram_publication_custody import publication_environment as publication_environment  # noqa: F401
from test_telegram_publication_observation import run_row
from test_telegram_publication_primary import _managed_turn, _primary

from app.channels.execution_client import ValidatedRun
from app.gateway.channel_execution import receipt_from_run_kwargs
from app.telegram_bots.callbacks import CallbackRepository
from app.telegram_bots.producer import Outbox, _item, validate_publication_outcome
from deerflow.persistence.telegram_bots.model import TelegramInboundMarkRow


@pytest.mark.asyncio
async def test_input_outcome_finishes_actual_group_without_inventing_a_thread(publication_environment):
    e = publication_environment
    box, callbacks = Outbox(e.sessions), CallbackRepository(e.sessions)
    identity = await box.plan_input_outcome(e.link, source_id="input-failed", source_ref={"key": "error.generic", "values": {}}, keyboard=[], callbacks=callbacks, guard=e.guard_factory(), inbox_rows=e.origins)
    assert await box.plan_input_outcome(e.link, source_id="input-failed", source_ref={"key": "error.generic", "values": {}}, keyboard=[], callbacks=callbacks, guard=e.guard_factory(), inbox_rows=e.origins) == identity
    async with e.sessions() as session:
        rows = list(await session.scalars(select(TelegramInboundMarkRow).where(TelegramInboundMarkRow.link_id == e.link.id, TelegramInboundMarkRow.message_id.in_([origin.message_id for origin in e.origins]))))
        assert len(rows) == len(e.origins)
        assert all(row.route_complete and identity in row.delivery_ids and row.thread_id is None and row.turn_id is None for row in rows)


@pytest.mark.asyncio
@pytest.mark.parametrize("reason,key", [(None, "error.generic"), ("files-full", "chat.files_full"), ("sandbox_capacity_exceeded", "busy.gave_up")])
async def test_terminal_outcome_is_one_exact_current_primary_with_no_fake_receipt(publication_environment, reason, key):
    e = publication_environment
    record = replace(await _managed_turn(e), dispatch_started=True, run_id="managed-primary-run")
    row = run_row(record, run_id=record.run_id)
    row.update(status="error", stop_reason=reason, metadata={"channel_turn_id": record.publication_id})
    run = ValidatedRun(MappingProxyType(row), receipt_from_run_kwargs(row["kwargs"]))
    box, callbacks = Outbox(e.sessions), CallbackRepository(e.sessions)
    identity = await box.plan_publication_outcome(record, run=run, source_ref={"key": key, "values": {}}, keyboard=[], callbacks=callbacks, guard=e.guard_factory())
    item = _item(await _primary(e.db, identity))
    proof = validate_publication_outcome(item)
    assert proof.run_id == record.run_id and proof.kind == "run"
    assert "reply_basis" not in item.payload and "delivery_kind" not in item.payload
    assert await box.plan_publication_outcome(record, run=run, source_ref={"key": key, "values": {}}, keyboard=[], callbacks=callbacks, guard=e.guard_factory()) == identity
    with pytest.raises(ValueError):
        await box.plan_publication_outcome(record, run=run, source_ref={"key": "busy.queued", "values": {}}, keyboard=[], callbacks=callbacks, guard=e.guard_factory())


@pytest.mark.asyncio
async def test_start_without_a_model_seals_a_scoped_no_run_reply(publication_environment):
    from types import SimpleNamespace

    from app.channels.execution import ChannelExecutionContext, ChannelExecutionNoModelError
    from app.channels.outcomes import capture_creation_refusal
    from app.telegram_bots.publication import channel_execution_scope

    e = publication_environment
    original = await e.reserve()
    assert await e.inbox.mark_dispatch_started(original, guard=e.guard_factory())
    record = replace(original, dispatch_started=True)
    box, callbacks = Outbox(e.sessions), CallbackRepository(e.sessions)
    context = ChannelExecutionContext(channel_execution_scope(record), SimpleNamespace(), SimpleNamespace(current=lambda operation: True))
    proof = capture_creation_refusal(context, ChannelExecutionNoModelError())
    source = {"key": "error.no_model", "values": {}}
    identity = await box.plan_publication_outcome(record, creation_refusal=proof, source_ref=source, keyboard=[], callbacks=callbacks, guard=e.guard_factory())
    item = _item(await _primary(e.db, identity))
    validated = validate_publication_outcome(item)
    assert validated.kind == "no_model" and validated.run_id is None and validated.source_ref == source
    item.payload["turn_outcome_basis"]["proof"]["scope"]["owner_user_id"] = "other"
    with pytest.raises(ValueError):
        validate_publication_outcome(item)


@pytest.mark.asyncio
async def test_a_reply_queued_with_the_former_model_sentence_still_reads(publication_environment):
    """A reply saved before an upgrade keeps its key; a new reply takes the sentence of the run's class."""
    e = publication_environment
    record = replace(await _managed_turn(e), dispatch_started=True, run_id="managed-primary-run")
    row = run_row(record, run_id=record.run_id)
    row.update(status="error", stop_reason="model_refused", metadata={"channel_turn_id": record.publication_id})
    run = ValidatedRun(MappingProxyType(row), receipt_from_run_kwargs(row["kwargs"]))
    box, callbacks = Outbox(e.sessions), CallbackRepository(e.sessions)

    with pytest.raises(ValueError):
        await box.plan_publication_outcome(record, run=run, source_ref={"key": "error.model_refused", "values": {}}, keyboard=[], callbacks=callbacks, guard=e.guard_factory())
    identity = await box.plan_publication_outcome(record, run=run, source_ref={"key": "error.model_unanswered", "values": {}}, keyboard=[], callbacks=callbacks, guard=e.guard_factory())
    item = _item(await _primary(e.db, identity))
    assert validate_publication_outcome(item).kind == "run"

    former = {"key": "error.model_refused", "values": {}}
    item.payload["turn_outcome_basis"]["source_ref"] = former
    item.payload["product_basis"]["parts"][0]["source_ref"] = deepcopy(former)
    assert validate_publication_outcome(item).source_ref == former
    item.payload["turn_outcome_basis"]["proof"]["row"]["stop_reason"] = None
    with pytest.raises(ValueError):
        validate_publication_outcome(item)


@pytest.mark.asyncio
async def test_a_successful_run_that_cannot_be_delivered_keeps_its_own_proof(publication_environment):
    e = publication_environment
    record = replace(await _managed_turn(e), dispatch_started=True, run_id="managed-primary-run")
    row = run_row(record, run_id=record.run_id)
    row.update(status="success", stop_reason=None, metadata={"channel_turn_id": record.publication_id})
    run = ValidatedRun(MappingProxyType(row), receipt_from_run_kwargs(row["kwargs"]))
    box, callbacks = Outbox(e.sessions), CallbackRepository(e.sessions)

    def plan(key, **kwargs):
        return box.plan_publication_outcome(record, run=run, source_ref={"key": key, "values": {}}, keyboard=[], callbacks=callbacks, guard=e.guard_factory(), **kwargs)

    with pytest.raises(ValueError):
        await plan("answer.on_web")
    with pytest.raises(ValueError):
        await plan("busy.gave_up", undeliverable=True)

    button = {"page": "web.conversation", "url": "https://hartmesh.example/chat"}
    identity = await plan("answer.on_web", undeliverable=True, url_button=button)
    item = _item(await _primary(e.db, identity))
    proof = validate_publication_outcome(item)
    assert proof.kind == "undeliverable" and proof.run_id == record.run_id
    assert item.parts[0]["url_button"] == button
    assert await plan("answer.on_web", undeliverable=True, url_button=button) == identity

    changed = deepcopy(item)
    changed.payload["product_basis"]["parts"][0]["url_button"] = {"page": "web.memory", "url": "https://hartmesh.example/chat"}
    with pytest.raises(ValueError):
        validate_publication_outcome(changed)

    item.payload["turn_outcome_basis"]["proof"]["row"]["status"] = "error"
    with pytest.raises(ValueError):
        validate_publication_outcome(item)


@pytest.mark.asyncio
async def test_a_failed_run_is_never_called_undeliverable(publication_environment):
    e = publication_environment
    record = replace(await _managed_turn(e), dispatch_started=True, run_id="managed-primary-run")
    row = run_row(record, run_id=record.run_id)
    row.update(status="error", stop_reason=None, metadata={"channel_turn_id": record.publication_id})
    run = ValidatedRun(MappingProxyType(row), receipt_from_run_kwargs(row["kwargs"]))
    with pytest.raises(ValueError):
        await Outbox(e.sessions).plan_publication_outcome(record, run=run, source_ref={"key": "answer.on_web", "values": {}}, keyboard=[], callbacks=CallbackRepository(e.sessions), guard=e.guard_factory(), undeliverable=True)


@pytest.mark.asyncio
async def test_waiting_auxiliary_cannot_close_unpublished_input(publication_environment):
    e = publication_environment
    with pytest.raises(ValueError):
        await Outbox(e.sessions).plan_input_outcome(e.link, source_id="still-waiting", source_ref={"key": "busy.queued", "values": {}}, keyboard=[], callbacks=CallbackRepository(e.sessions), guard=e.guard_factory(), inbox_rows=e.origins)
    async with e.sessions() as session:
        rows = list(await session.scalars(select(TelegramInboundMarkRow).where(TelegramInboundMarkRow.link_id == e.link.id, TelegramInboundMarkRow.message_id.in_([origin.message_id for origin in e.origins]))))
        assert all(not row.route_complete for row in rows)


@pytest.mark.asyncio
async def test_pre_dispatch_stop_closes_only_the_exact_false_marker(publication_environment):
    e = publication_environment
    record = await e.reserve()
    record = await e.inbox.request_publication_stop(record, stop_id="before-post", guard=e.guard_factory())
    box = Outbox(e.sessions)
    identity = await box.plan_cancelled_before_dispatch(record, stop_id="before-post", guard=e.guard_factory(), callbacks=CallbackRepository(e.sessions))
    proof = validate_publication_outcome(_item(await _primary(e.db, identity)))
    assert proof.kind == "before_dispatch_stop" and proof.run_id is None and proof.stop_id == "before-post"
    with pytest.raises(ValueError):
        await e.inbox.mark_dispatch_started(record, guard=e.guard_factory())


@pytest.mark.asyncio
async def test_valid_guard_for_another_actual_link_cannot_open_outcome_writer(publication_environment):
    from _telegram_repository_test_support import add_link, bind_link
    from sqlalchemy import event

    e = publication_environment
    record = replace(await _managed_turn(e), dispatch_started=True, run_id="managed-primary-run")
    other = await bind_link(e.db, await add_link(e.db, owner=e.owner_id, bot=e.link.bot_id + 1, target="other-target"), message=102, update=202)
    row = run_row(record, run_id=record.run_id)
    row.update(status="error", stop_reason=None, metadata={"channel_turn_id": record.publication_id})
    run = ValidatedRun(MappingProxyType(row), receipt_from_run_kwargs(row["kwargs"]))
    statements = []

    def sql(*args):
        statements.append(args[2])

    event.listen(e.db.engine.sync_engine, "before_cursor_execute", sql)
    try:
        with pytest.raises(ValueError):
            await Outbox(e.sessions).plan_publication_outcome(record, run=run, source_ref={"key": "error.generic", "values": {}}, keyboard=[], callbacks=CallbackRepository(e.sessions), guard=e.guard_factory(captured_link=other))
        assert statements == []
    finally:
        event.remove(e.db.engine.sync_engine, "before_cursor_execute", sql)
