"""Real worker preparation, error frames and completion with no native effects."""

import asyncio
import base64
import json
import threading
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from test_agent_execution_runtime import execution as make_execution

from deerflow.agent_instances import runtime
from deerflow.agent_instances.contract import ResidentBusy
from deerflow.agent_instances.work_execution import WorkAttempt
from deerflow.config.app_config import AppConfig
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.runs.schemas import RunStatus
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.runtime.runs.worker import RunContext, run_agent
from deerflow.spaces.service import SpaceOperationPending


@pytest.mark.anyio
@pytest.mark.parametrize("readiness_fails", [False, True])
async def test_worker_records_work_readiness_before_dispatch_and_completes_failed_readiness(monkeypatch, readiness_fails):
    order = []
    residents = SimpleNamespace(attachments=SimpleNamespace(fence_reason=AsyncMock(return_value=None)), run_ended=AsyncMock(side_effect=lambda *args, **kwargs: order.append("ended")))

    async def ready(execution, scope, attachment_id):
        order.append("ready")
        assert attachment_id == "d" * 32
        if readiness_fails:
            raise RuntimeError("readiness SQL failed")

    work_service = SimpleNamespace(bind=AsyncMock(), workspace_ready=AsyncMock(side_effect=ready), finish=AsyncMock(side_effect=lambda *args, **kwargs: order.append("finish") or "failed"))
    work = WorkAttempt(work_service, "work", "attempt")
    authority = SimpleNamespace(instances=SimpleNamespace(residents=residents), validate=AsyncMock(), update_run_metadata=AsyncMock())
    execution = replace(make_execution(), authority=authority, work=work)
    config = AppConfig(sandbox={"use": "deerflow.sandbox.local.local_sandbox_provider:LocalSandboxProvider"})
    sandbox = SimpleNamespace(id="d" * 32, requires_container_recycle=False, execution_outcome_uncertain=False)
    provider = runtime.InstanceSandboxProvider(execution, sandbox, app_config=config, skill_revision="capture")
    provider.close = Mock(side_effect=lambda: order.append("close"))

    async def prepare(bound, **_kwargs):
        runtime.current_environment().attachment_id = sandbox.id
        order.append("prepare")
        finish = runtime.current_environment().synth_start()
        await asyncio.wait_for(published.wait(), timeout=2)
        finish()
        return provider

    monkeypatch.setattr(runtime, "prepare_environment", prepare)
    manager = RunManager(store=MemoryRunStore())
    record = await manager.create("chat", user_id="requester")
    published = asyncio.Event()

    async def observe(_, kind, data):
        if kind == "custom" and data.get("type") == "synth_start" and data["active"]:
            published.set()

    bridge = SimpleNamespace(publish=AsyncMock(side_effect=observe), publish_end=AsyncMock(), cleanup=AsyncMock())

    class Agent:
        async def astream(self, *_args, **_kwargs):
            order.append("model")
            yield {"messages": []}

    await run_agent(bridge, manager, record, ctx=RunContext(checkpointer=None, event_store=None, app_config=config, agent_execution=execution), agent_factory=lambda **kwargs: Agent(), graph_input={}, config={})
    assert order == (["prepare", "ready"] + ([] if readiness_fails else ["model"]) + ["close", "finish", "ended"])
    assert record.status == (RunStatus.error if readiness_fails else RunStatus.success)
    assert [call.args[1] for call in bridge.publish.await_args_list].count("metadata") == 1
    assert bridge.publish.await_args_list[0].args[1] == "metadata"


@pytest.mark.anyio
@pytest.mark.parametrize("failure", ["refusal", "fenced", "pending", "diagnostic_cancel"])
async def test_worker_maps_workspace_error_and_always_completes_registry(monkeypatch, failure):
    attachments = SimpleNamespace(fence_reason=AsyncMock(return_value="operator" if failure == "fenced" else None))
    if failure == "diagnostic_cancel":
        attachments.fence_reason.side_effect = asyncio.CancelledError
    residents = SimpleNamespace(attachments=attachments, run_ended=AsyncMock())
    execution = replace(make_execution(), authority=SimpleNamespace(instances=SimpleNamespace(residents=residents), validate=AsyncMock()))
    config = AppConfig(sandbox={"use": "deerflow.sandbox.local.local_sandbox_provider:LocalSandboxProvider"})
    sandbox = SimpleNamespace(id="d" * 32, requires_container_recycle=False, execution_outcome_uncertain=False)
    provider = runtime.InstanceSandboxProvider(execution, sandbox, app_config=config, skill_revision="capture")
    provider.close = Mock()
    preparation_ids = []

    async def prepare(bound, **kwargs):
        assert bound is execution
        preparation_ids.append(kwargs.get("run_id"))
        runtime.current_environment().attachment_id = sandbox.id
        return provider

    monkeypatch.setattr(runtime, "prepare_environment", prepare)
    manager = RunManager(store=MemoryRunStore())
    record = await manager.create("chat", user_id="requester")
    bridge = SimpleNamespace(publish=AsyncMock(), publish_end=AsyncMock(), cleanup=AsyncMock())

    class Agent:
        async def astream(self, *_args, **_kwargs):
            if failure == "refusal":
                raise ResidentBusy("Analyst", retry="later")
            if failure == "pending":
                raise SpaceOperationPending("files changed", cause="lifecycle")
            raise RuntimeError("original failure")
            yield {}  # pragma: no cover

    await run_agent(bridge, manager, record, ctx=RunContext(checkpointer=None, event_store=None, app_config=config, agent_execution=execution), agent_factory=lambda **kwargs: Agent(), graph_input={}, config={})
    assert preparation_ids == [record.run_id]
    residents.run_ended.assert_awaited_once()
    assert residents.run_ended.call_args.args[3] == sandbox.id
    frames = [call.args[2] for call in bridge.publish.call_args_list if call.args[1] == "error"]
    if failure == "diagnostic_cancel":
        assert record.status == RunStatus.interrupted and not frames
    else:
        assert record.status == RunStatus.error and len(frames) == 1
        expected = {"refusal": ("ResidentBusy", "busy"), "fenced": ("ResidentInterrupted", "operator"), "pending": ("ResidentFilesBusy", "storage-busy")}
        name, reason = expected[failure]
        assert (frames[0]["name"], frames[0]["reason"]) == (name, reason)
        assert record.stop_reason == (None if failure == "fenced" else reason)
        if failure == "refusal":
            assert frames[0]["status"] == 409 and frames[0]["retry"] == "later"
        if failure == "pending":
            assert frames[0]["cause"] == "lifecycle"


def docker_sdk_response(data=None):
    body = json.dumps({"success": True, "data": data}).encode()
    response = {"status": 200, "headers": [], "body": base64.b64encode(body).decode()}
    return SimpleNamespace(returncode=0, stdout=json.dumps(response).encode())


@pytest.mark.anyio
@pytest.mark.parametrize("state", ["unknown", "gone", "already-fenced", "fenced-before-error"])
async def test_lost_synth_command_receipt_reaches_the_run_error(monkeypatch, tmp_path, state):
    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
    from deerflow.agent_instances.docker_transport import DockerControlTransport
    from deerflow.agent_instances.middleware import InstanceAuthorityMiddleware
    from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox
    from deerflow.sandbox.exceptions import SandboxCapacityExceededError

    attachment_id, container_id = "d" * 32, "e" * 64
    effect = tmp_path / "observations.txt"

    def lose_receipt(argv, *, input, **_kwargs):
        assert argv[:4] == ["docker", "exec", "-i", container_id]
        request = json.loads(input)
        if "/v1/shell/sessions/" in request["url"]:
            return docker_sdk_response()
        assert request["url"].endswith("/v1/shell/exec")
        command = json.loads(base64.b64decode(request["body"]))["command"]
        assert command.endswith("echo observation")
        with effect.open("a", encoding="utf-8") as output:
            output.write("observation\n")
        raise OSError("Synthetic transport interruption after the file update")

    transport = DockerControlTransport(container_id, runner=lose_receipt)
    sandbox = AioSandbox(attachment_id, "http://127.0.0.1:8080", home_dir="/home/test", control_transport=transport)
    attachments = SimpleNamespace(fence_reason=AsyncMock(return_value=None), container_state=AsyncMock(return_value=state))

    async def contain(identifier, reason):
        assert identifier == attachment_id and reason == "container-absent"
        attachments.fence_reason.return_value = reason
        return True

    attachments.contain_host = AsyncMock(side_effect=contain)
    entry = SimpleNamespace(lock=asyncio.Lock())
    residents = SimpleNamespace(attachments=attachments, entry=Mock(return_value=entry), run_ended=AsyncMock(), run_manager=SimpleNamespace(check_operator_stop=AsyncMock()))
    execution = replace(make_execution(), authority=SimpleNamespace(instances=SimpleNamespace(residents=residents), validate=AsyncMock()))
    config = AppConfig(sandbox={"use": "deerflow.community.aio_sandbox:AioSandboxProvider"})

    async def prepare(bound, **_kwargs):
        runtime.current_environment().attachment_id = attachment_id
        return runtime.InstanceSandboxProvider(bound, sandbox, app_config=config)

    monkeypatch.setattr(runtime, "prepare_environment", prepare)
    manager = RunManager(store=MemoryRunStore())
    record = await manager.create("chat", user_id="requester")
    bridge = SimpleNamespace(publish=AsyncMock(), publish_end=AsyncMock(), cleanup=AsyncMock())
    receipts = []

    class Agent:
        async def astream(self, *_args, **_kwargs):
            middleware = InstanceAuthorityMiddleware()
            request_runtime = SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: execution})
            await middleware.abefore_model({}, request_runtime)
            client = runtime.current_environment().provider.get_scoped(attachment_id, thread_id="chat", user_id="requester")
            receipts.append(await asyncio.to_thread(client.execute_command, "echo observation"))
            if state in {"already-fenced", "fenced-before-error"}:
                attachments.fence_reason.return_value = "operator"
            if state == "fenced-before-error":
                raise SandboxCapacityExceededError()
            await middleware.abefore_model({}, request_runtime)
            yield {"messages": []}

    await run_agent(bridge, manager, record, ctx=RunContext(checkpointer=None, event_store=None, app_config=config, agent_execution=execution), agent_factory=lambda **kwargs: Agent(), graph_input={}, config={})
    assert effect.read_text(encoding="utf-8").splitlines() == ["observation"]
    assert len(receipts) == 1 and "outcome is unknown" in receipts[0]
    assert sandbox.execution_outcome_uncertain
    if state == "gone":
        attachments.contain_host.assert_awaited_once_with(attachment_id, "container-absent")
    else:
        attachments.contain_host.assert_not_awaited()
    if state in {"already-fenced", "fenced-before-error"}:
        attachments.container_state.assert_not_awaited()
    assert record.status == RunStatus.error
    stored = await manager._store.get(record.run_id, user_id=record.user_id)
    assert "command outcome is unknown" in stored["error"]
    assert "Check the saved files" in stored["error"]
    frames = [call.args[2] for call in bridge.publish.call_args_list if call.args[1] == "error"]
    assert len(frames) == 1
    assert "retryable" not in frames[0] and "retry_after_seconds" not in frames[0] and "code" not in frames[0]
    assert (frames[0]["name"], frames[0]["reason"], frames[0]["execution_reason"], frames[0]["status"]) == ("ExecutionUnavailable", "execution-unavailable", "workspace-outcome-unverified", 409)
    residents.run_ended.assert_awaited_once_with(execution.instance.id, execution.instance.home_id, record.run_id, attachment_id, recycle=True, attempt_id=None)


@pytest.mark.anyio
async def test_stop_after_a_lost_synth_receipt_reaches_only_the_captured_live_container():
    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
    from deerflow.agent_instances.docker_transport import DockerControlTransport
    from deerflow.agent_instances.middleware import InstanceAuthorityMiddleware
    from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox
    from deerflow.sandbox.lease import run_sync_sandbox_command

    attachment_id, original_cid = "d" * 32, "e" * 64
    started, stopped = threading.Event(), threading.Event()
    targets, user_commands, stopped_sessions = [], [], []

    def docker_control(argv, *, input, **_kwargs):
        targets.append(argv[3])
        request = json.loads(input)
        payload = json.loads(base64.b64decode(request["body"]) or b"{}")
        if request["url"].endswith("/v1/shell/kill"):
            stopped_sessions.append(payload["id"])
            stopped.set()
        if request["url"].endswith("/v1/shell/exec"):
            command = payload["command"]
            if command.endswith("echo observation"):
                user_commands.append(("original", payload["id"]))
                raise OSError("Synthetic receipt loss")
            if command.endswith("sleep 60"):
                user_commands.append(("follow-on", payload["id"]))
                started.set()
                assert stopped.wait(timeout=5)
            return docker_sdk_response({"session_id": payload["id"], "command": command, "status": "completed", "output": "", "exit_code": 0})
        return docker_sdk_response()

    sandbox = AioSandbox(attachment_id, "http://127.0.0.1:8080", home_dir="/home/test", control_transport=DockerControlTransport(original_cid, runner=docker_control))
    attachments = SimpleNamespace(fence_reason=AsyncMock(return_value=None), container_state=AsyncMock(return_value="running"))
    residents = SimpleNamespace(attachments=attachments)
    execution = replace(make_execution(), authority=SimpleNamespace(instances=SimpleNamespace(residents=residents), validate=AsyncMock()))
    request_runtime = SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: execution})
    middleware = InstanceAuthorityMiddleware(allowed_tool_names={"bash"})
    request = SimpleNamespace(runtime=request_runtime, tool_call={"name": "bash"})

    with runtime.execution_scope(execution) as environment:
        environment.attachment_id = attachment_id
        provider = environment.provider = runtime.InstanceSandboxProvider(execution, sandbox)

        async def run_command(command):
            async def run(_request):
                client = provider.get_scoped(attachment_id, thread_id=execution.thread_id, user_id="requester")
                return await run_sync_sandbox_command(client, client.execute_command, command)

            return await middleware.awrap_tool_call(request, run)

        try:
            assert "outcome is unknown" in await run_command("echo observation")
            follow_on = asyncio.create_task(run_command("sleep 60"))
            try:
                assert await asyncio.to_thread(started.wait, 3)
                follow_on.cancel()
                assert await asyncio.to_thread(stopped.wait, 3), "Stop did not reach the admitted synth session"
                with pytest.raises(asyncio.CancelledError):
                    await follow_on
            finally:
                stopped.set()
                await asyncio.gather(follow_on, return_exceptions=True)
        finally:
            await asyncio.to_thread(provider.close)

    attachments.container_state.assert_awaited_once_with(attachment_id)
    assert [name for name, _ in user_commands] == ["original", "follow-on"]
    assert stopped_sessions == [user_commands[1][1]]
    assert user_commands[0][1] != user_commands[1][1]
    assert set(targets) == {original_cid}
    assert sandbox.command_outcome_uncertain
