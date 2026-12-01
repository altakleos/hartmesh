"""A known stale execution is refreshed once; an unknown admission keeps its body."""

import pytest
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from test_telegram_work_actions import actions as actions
from test_telegram_work_start import start_args
from test_telegram_work_start import startable as startable

from deerflow.agent_instances.work_execution import WorkExecution
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow
from deerflow.persistence.telegram_bots.model import TelegramActRow


@pytest.mark.asyncio
@pytest.mark.parametrize("repeated", [False, True])
async def test_actual_generation_race_gets_one_fresh_execution_with_the_same_body(startable, monkeypatch, repeated):
    e = startable
    locked, calls = WorkExecution._locked, []

    async def changed_before_native_lock(service, session, execution, work_id, **kwargs):
        calls.append(execution.instance.generation)
        if repeated or len(calls) == 1:
            current = await e.human.agents.get(actor=e.actor, instance_id=e.instance.id)
            await e.human.agents.rename(actor=e.actor, instance_id=e.instance.id, expected_generation=current.generation, name="Renamed during admission " + str(len(calls)))
        return await locked(service, session, execution, work_id, **kwargs)

    monkeypatch.setattr(WorkExecution, "_locked", changed_before_native_lock)
    act = await e.acts.activate(e.link, **start_args(e))
    assert len(calls) == 2
    assert calls[1] > calls[0]
    assert act.state == ("refused" if repeated else "done")
    assert len(e.launches) == (0 if repeated else 1)
    original_body = dict(act.body)
    again = await e.acts.check(act.id)
    assert dict(again.body) == original_body and len(calls) == 2
    async with e.db.sessions() as reader:
        attempts = list(await reader.scalars(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.activation_id == act.id)))
        assert len(attempts) == (0 if repeated else 1)
        if attempts:
            assert attempts[0].request == original_body


@pytest.mark.asyncio
@pytest.mark.parametrize("retire", ["owner", "deadline"])
async def test_execution_refresh_cannot_commit_after_its_last_owner_wait(startable, monkeypatch, retire):
    from datetime import timedelta

    from app.telegram_bots import work_start_context
    from app.telegram_bots.authority import AuthorityUnavailable

    e = startable
    locked, calls = WorkExecution._locked, []
    owner_factory = work_start_context.prepare_work_owner
    retired = False

    async def changed_before_native_lock(service, session, execution, work_id, **kwargs):
        calls.append(execution.instance.generation)
        if len(calls) == 1:
            current = await e.human.agents.get(actor=e.actor, instance_id=e.instance.id)
            await e.human.agents.rename(actor=e.actor, instance_id=e.instance.id, expected_generation=current.generation, name="Renamed before refresh")
        return await locked(service, session, execution, work_id, **kwargs)

    async def owner_wait(*args):
        owner = await owner_factory(*args)

        async def check(*values):
            nonlocal retired
            await owner(*values)
            if retire == "owner":
                retired = True
            else:
                later = e.acts.outbox.clock() + timedelta(hours=2)
                monkeypatch.setattr(e.acts.outbox, "clock", lambda: later)

        return check

    monkeypatch.setattr(WorkExecution, "_locked", changed_before_native_lock)
    monkeypatch.setattr(work_start_context, "prepare_work_owner", owner_wait)
    act = await e.acts.stage_activation(e.link, **start_args(e))
    try:
        await e.acts._attempt_activation(act, explicit=True, attempt_current=lambda: not retired)
    except AuthorityUnavailable:
        pass
    assert len(calls) == 1 and not e.launches
    async with e.db.sessions() as reader:
        saved = await reader.get(TelegramActRow, act.id)
        assert "start_context_recovery" not in (saved.continuation or {})


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["conversation", "home"])
async def test_a_refused_conversation_or_home_ends_the_start_without_another_attempt(startable, monkeypatch, change):
    from app.gateway import work_execution
    from deerflow.persistence.spaces.model import SpaceRow
    from deerflow.persistence.thread_meta.model import ThreadMetaRow

    e = startable
    native, locked, calls = work_execution.activate_work, WorkExecution._locked, []

    async def call(request, **kwargs):
        calls.append(kwargs["body"].operation_id)
        return await native(request, **kwargs)

    async def changed(service, session, execution, work_id, **kwargs):
        async with e.db.sessions.begin() as writer:
            if change == "conversation":
                await writer.delete(await writer.get(ThreadMetaRow, execution.thread_id))
            else:
                (await writer.get(SpaceRow, e.instance.home_id)).generation += 1
        return await locked(service, session, execution, work_id, **kwargs)

    monkeypatch.setattr(work_execution, "activate_work", call)
    monkeypatch.setattr(WorkExecution, "_locked", changed)
    act = await e.acts.activate(e.link, **start_args(e))
    assert act.state == "refused" and act.reason == {"conversation": "conversation-changed", "home": "space-changed"}[change]
    assert calls == [act.id] and not e.launches and not act.operation_ids
    async with e.db.sessions() as reader:
        assert [row.id for row in await reader.scalars(select(TelegramActRow))] == [act.id]
