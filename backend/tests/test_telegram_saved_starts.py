"""A Start saved with a conversation of its own is closed, read by the person and started again."""

import hashlib
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from _telegram_repository_test_support import db as db
from sqlalchemy import func, select
from test_telegram_work_actions import actions as actions
from test_telegram_work_execution_outcomes import execution_plans
from test_telegram_work_preview_recovery import dispatch
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_telegram_work_start import start_args
from test_telegram_work_start import startable as startable
from test_telegram_work_start_controls import stage, start_control
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots.acts import ActsWorker, _snapshot
from app.telegram_bots.work_actions import thaw
from app.telegram_bots.work_start_conversations import context_child_id, require_context_child, source_signature
from deerflow.agent_instances.work import UNRESOLVED
from deerflow.persistence.agent_instances.model import AgentConversationRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow
from deerflow.persistence.telegram_bots.model import TelegramActRow


async def conversation(e):
    return (await e.http_app.state.agent_conversations.create(actor=e.actor, instance_id=e.instance.id, creation_id=uuid4().hex))["thread_id"]


async def saved_start(e, act, *, state="pending", attempts=0):
    """The act as an earlier release saved it: its body names the conversation made for it."""
    thread_id = await conversation(e)
    async with e.db.sessions.begin() as writer:
        row = await writer.get(TelegramActRow, act.id)
        row.body, row.state, row.attempts = {**thaw(row.body), "thread_id": thread_id}, state, attempts
        if state == "waiting":
            row.reason = "busy"
    return thread_id


async def saved_child(e, root):
    """The second, recovered conversation an earlier release saved beside a refused Start."""
    identity, thread_id = context_child_id(root.id), await conversation(e)
    async with e.db.sessions.begin() as writer:
        row = await writer.get(TelegramActRow, root.id)
        row.attempts, row.operation_ids = 1, [identity]
        row.continuation = {"version": 1, "activation_retry": {"answered": 1}}
        await writer.flush()
        saved = _snapshot(row)
        marker = {"version": 1, "child_id": identity, "reason": "conversation-changed", "source_signature": source_signature(saved), "answered_attempt": 1, "authorized_at": saved.first_attempt_at.isoformat(), "phase": "staged"}
        row.continuation = {**row.continuation, "activation_context": marker}
        values = {column.name: getattr(row, column.name) for column in TelegramActRow.__table__.columns}
        values.update(
            id=identity,
            kind="activate_context",
            body={**thaw(row.body), "operation_id": identity, "thread_id": thread_id},
            state="pending",
            attempts=0,
            operation_ids=[],
            continuation={"version": 1, "activation_context_parent": {"version": 1, "root_id": row.id, "source_signature": marker["source_signature"]}},
        )
        writer.add(TelegramActRow(**values))
    require_context_child(await e.acts._work_record(root.id), await e.acts._work_record(identity))
    return identity


def later(e, act):
    e.acts.outbox.clock = lambda: act.updated_at + timedelta(minutes=1)


async def counts(e):
    async with e.db.sessions() as reader:
        return tuple([await reader.scalar(select(func.count()).select_from(table)) for table in (TelegramActRow, AgentConversationRow, AgentWorkAttemptRow)])


@pytest.mark.asyncio
@pytest.mark.parametrize("state,attempts", [("pending", 0), ("pending", 1), ("waiting", 1), ("uncertain", 1)])
@pytest.mark.parametrize("how", ["worker", "press"])
async def test_a_saved_start_is_closed_without_being_sent_and_starting_again_works(startable, monkeypatch, state, attempts, how):
    from app.gateway import work_execution

    e = startable
    native, sent = work_execution.activate_work, []

    async def recorded(*args, **kwargs):
        sent.append(kwargs["body"].operation_id)
        return await native(*args, **kwargs)

    monkeypatch.setattr(work_execution, "activate_work", recorded)
    act = await e.acts.stage_activation(e.link, **start_args(e))
    thread_id = await saved_start(e, act, state=state, attempts=attempts)
    before = await counts(e)
    if how == "worker":
        later(e, act)
        worker = ActsWorker(e.acts)
        try:
            await worker.tick()
        finally:
            await worker.stop()
    else:
        await e.acts.check(act.id)
    closed = await e.acts._work_record(act.id)
    assert (closed.state, closed.reason, closed.attempts) == ("refused", "conversation-changed", attempts)
    assert closed.body["thread_id"] == thread_id and not closed.operation_ids
    assert not sent and not e.launches and await counts(e) == before

    again = await e.acts.activate(e.link, **start_args(e))
    assert again.state == "done" and sent == [again.id]
    assert [launch[0] for launch in e.launches] != [thread_id]
    async with e.db.sessions() as reader:
        assert (await reader.get(AgentConversationRow, e.launches[0][0])).work_id == e.work["id"]


@pytest.mark.asyncio
async def test_a_saved_second_conversation_is_closed_with_its_start(startable):
    e = startable
    act = await e.acts.stage_activation(e.link, **start_args(e))
    await saved_start(e, act)
    child = await saved_child(e, act)
    before = await counts(e)
    later(e, act)
    worker = ActsWorker(e.acts)
    try:
        await worker.tick()
        await worker.tick()
    finally:
        await worker.stop()
    root = await e.acts._work_record(act.id)
    ended = await e.acts._work_record(child)
    assert (root.state, root.reason) == (ended.state, ended.reason) == ("refused", "conversation-changed")
    assert root.continuation["activation_context"]["phase"] == "ended"
    assert not e.launches and await counts(e) == before
    assert (await e.acts.activate(e.link, **start_args(e))).state == "done"


@pytest.mark.asyncio
@pytest.mark.parametrize("runless", [False, True])
async def test_an_admitted_saved_start_waits_for_the_host_to_settle_its_attempt(startable, runless):
    e = startable
    act = await e.acts.stage_activation(e.link, **start_args(e))
    thread_id = await saved_start(e, act, attempts=1)
    async with e.db.sessions.begin() as writer:
        writer.add(
            AgentWorkAttemptRow(
                id=uuid4().hex,
                work_id=e.work["id"],
                activation_id=act.id,
                requester_id=e.actor.subject_id,
                assignment_revision=e.work["assignment_revision"],
                instance_generation=e.instance.generation,
                definition_revision=e.instance.definition_revision,
                status="starting" if runless else "running",
                thread_id=thread_id,
                incarnation=uuid4().hex,
                run_id=None if runless else uuid4().hex,
                request={**thaw(act.body), "thread_id": thread_id},
            )
        )
    waiting = await e.acts.check(act.id)
    assert (waiting.state, waiting.reason) == ("uncertain", "conversation-changed") and not e.launches
    async with e.db.sessions.begin() as writer:
        attempt = await writer.scalar(select(AgentWorkAttemptRow))
        assert attempt.status in UNRESOLVED and attempt.activation_id == act.id
        attempt.status = "cancelled"
    closed = await e.acts.check(act.id)
    assert (closed.state, closed.reason) == ("refused", "conversation-changed") and not e.launches


@pytest.mark.asyncio
async def test_a_saved_start_that_changed_owner_or_body_is_left_alone(startable):
    from app.telegram_bots.work_start_conversations import close_saved_start

    e = startable
    act = await e.acts.stage_activation(e.link, **start_args(e))
    await saved_start(e, act)
    captured = await e.acts._work_record(act.id)
    with pytest.raises(ValueError):
        await close_saved_start(e.acts, replace(captured, work_id=uuid4().hex))
    with pytest.raises(ValueError):
        await close_saved_start(e.acts, replace(captured, body={**thaw(captured.body), "thread_id": hashlib.sha256(b"another").hexdigest()[:32]}))
    assert (await e.acts._work_record(act.id)).state == "pending"


@pytest.mark.asyncio
async def test_the_person_reads_that_the_start_is_no_longer_current_and_starts_again(work_delivery, monkeypatch):
    from app.telegram_bots.render import render
    from app.telegram_bots.work_views import work_buttons

    e = work_delivery
    plans, controller, button = await start_control(e, monkeypatch)
    act = await stage(e, controller, button)
    await saved_start(e, act, attempts=1)
    shown = execution_plans(e)
    assert (await e.acts.check(act.id)).reason == "conversation-changed"
    e.identity = await shown.observe(e.link, act.id)
    assert e.identity is not None
    await dispatch(e, 3901)
    assert not e.dispatch_errors, e.dispatch_errors
    texts = [call.parameters["text"] for call in e.channel.bot.request.calls if call.endpoint == "sendMessage"]
    assert render("start.superseded", "en") in texts[-1]
    current = await plans.reader.detail(e.link, e.work["id"])
    controls = work_buttons(current.record, owner_id=e.link.owner_user_id, permissions=current.permissions, held=current.held, request=current.request)
    assert any(item["kind"] == "work_start" for line in controls for item in line)
    again = await e.acts.activate(e.link, **start_args(e))
    assert again.state == "done" and len(e.launches) == 1
