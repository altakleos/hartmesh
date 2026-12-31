"""A running reply can lose its adopted settings before taking a sandbox."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from test_agent_conversations import conversations, join
from test_agent_instances import create, definition, owned_by
from test_agent_instances import instances as instances
from test_telegram_manager_sentences import scoped_run

from app.channels.run_errors import _issue_run_error, error_facts, saved_run_error
from app.telegram_bots.errors import classify_saved_run
from deerflow.agent_instances import runtime
from deerflow.agent_instances.contract import AgentDenied
from deerflow.config.app_config import AppConfig
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.runs.schemas import RunStatus
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.runtime.runs.worker import RunContext, run_agent


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["generation", "attached", "definition", "pause", "locked", "revoked", "left", "other_denial"])
async def test_worker_checks_current_access_before_reporting_lifecycle_interruption(monkeypatch, change, instances):
    agents, authority, _, sf = await conversations(instances)
    instance = await create(agents, shared_with=BOB)
    chat = await authority.create(actor=ALICE, instance_id=instance.id, thread_id=operation())
    execution = await authority.execution(actor=ALICE, thread_id=chat["thread_id"])
    residents = SimpleNamespace(attachments=SimpleNamespace(fence_reason=AsyncMock(return_value=None)), run_ended=AsyncMock())
    agents.residents = residents
    config = AppConfig(sandbox={"use": "deerflow.sandbox.local.local_sandbox_provider:LocalSandboxProvider"})
    provider = runtime.InstanceSandboxProvider(execution, None, app_config=config, skill_revision="capture")
    monkeypatch.setattr(runtime, "prepare_environment", AsyncMock(return_value=provider))

    class Agent:
        async def astream(self, *_args, **_kwargs):
            assert runtime.current_environment().attachment_id is None
            if change == "attached":
                runtime.current_environment().attachment_id = "d" * 32
            if change == "other_denial":
                raise AgentDenied("Agent execution authority changed", reason="lifecycle")
            if change == "definition":
                other = await create(agents, snapshot=definition(soul="Updated instructions."))
                async with sf() as session, session.begin():
                    (await session.get(AgentInstanceRow, instance.id)).definition_revision = other.definition_revision
            else:
                await agents.rename(actor=ALICE, instance_id=instance.id, expected_generation=instance.generation, name="Renamed")
                if change == "pause":
                    async with sf() as session, session.begin():
                        (await session.get(AgentInstanceRow, instance.id)).status = "suspended"
                if change == "revoked":
                    await owned_by(agents, instance, BOB, keep_access=False)
                if change == "left":
                    await join(sf, chat, ALICE, left=True)
            if change == "locked":
                await authority.context_admission(execution)
            else:
                await execution.validate(runtime.current_environment())
            yield {"messages": []}

    manager = RunManager(store=MemoryRunStore())
    record = await manager.create(execution.thread_id, user_id=ALICE.subject_id)
    bridge = SimpleNamespace(publish=AsyncMock(), publish_end=AsyncMock(), cleanup=AsyncMock())
    ctx = RunContext(checkpointer=None, event_store=None, app_config=config, agent_execution=execution)
    await run_agent(bridge, manager, record, ctx=ctx, agent_factory=lambda **kwargs: Agent(), graph_input={}, config={})

    assert record.status == RunStatus.error
    residents.run_ended.assert_awaited_once()
    if change == "attached":
        assert residents.run_ended.call_args.args[3] == "d" * 32
        residents.attachments.fence_reason.assert_awaited_with("d" * 32)
    else:
        assert residents.run_ended.call_args.args[3] is None
        residents.attachments.fence_reason.assert_not_awaited()
    (frame,) = [call.args[2] for call in bridge.publish.call_args_list if call.args[1] == "error"]
    if change in ("generation", "attached", "definition", "pause", "locked"):
        assert error_facts(frame) == {"name": "ResidentInterrupted", "reason": "lifecycle", "cause": None, "status": None}
        assert record.stop_reason is None
        scope, run = scoped_run()
        scope = replace(scope, instance_id=instance.id)
        run = replace(run, row={**run.row, "run_id": record.run_id})
        evidence = _issue_run_error(scope, record.run_id, error_facts(frame))
        saved = saved_run_error(evidence, scope, record.run_id)
        assert classify_saved_run(run, scope, saved).text_key == "refused.interrupted_manager"
    else:
        assert frame["name"] == ("LeftConversation" if change == "left" else "AgentDenied")
        assert frame.get("reason") != "lifecycle"
