"""The worker binds a host capture. One use begins with a tool."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from test_resident_preparation import setup
from test_resident_registry import registry as registry

from deerflow.agent_instances import runtime
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.agent_instances.public_skills import PublicSkillCapture
from deerflow.config.app_config import AppConfig


@pytest.mark.asyncio
async def test_first_use_shared_with_helper_and_sync_tool(tmp_path, monkeypatch):
    execution, _, registry, mounts, attached, _, client = setup(tmp_path, monkeypatch)
    execution = replace(execution, owner_loop=asyncio.get_running_loop())
    monkeypatch.setattr(runtime, "current_environment", lambda: runtime._environment.get())
    capture = PublicSkillCapture("original", frozenset({"guide"}), (("public/guide/SKILL.md", b"saved"),))
    monkeypatch.setattr("deerflow.agent_instances.public_skills.capture_public_skills", lambda *_: capture)
    prepare = AsyncMock(return_value=client)
    monkeypatch.setattr(runtime, "_prepare_client", prepare)
    folder = AsyncMock()
    monkeypatch.setattr("deerflow.agent_instances.presentation.prepare_outputs", folder)
    config = AppConfig(sandbox={"use": "deerflow.sandbox.local:LocalSandboxProvider"})
    with runtime.execution_scope(execution) as env:
        env.defer_sandbox = True
        env.provider = provider = await runtime.prepare_environment(execution, app_config=config, run_id="first")
        folder.assert_awaited_once_with(execution)
        assert provider.skill_revision == "original"
        assert not registry.slots and provider.get("saved") is None
        assert provider.consume_network_policy_events("saved") == []
        mounts.resume.assert_not_called()
        from deerflow.sandbox.tools import read_current_file_content

        tool = SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: execution, "thread_id": "chat"}, state={"sandbox": {"sandbox_id": "stale"}})
        path = provider.app_config.skills.container_path + "/public/guide/SKILL.md"
        assert await asyncio.to_thread(read_current_file_content, tool, path) == "saved"
        assert not registry.slots
        helper = replace(execution)
        with runtime.helper_sandbox_scope(helper):
            child = runtime.current_environment().provider
            ids = await asyncio.gather(child.acquire_async("chat"), provider.acquire_async("chat"), asyncio.to_thread(provider.acquire, "chat"))
            assert ids == [attached.id] * 3
            assert child.sandbox is provider.sandbox is client.sandbox
        assert env.attachment_id == attached.id
        assert registry.entry(execution.instance).users == {"first"}
        mounts.attach.assert_awaited_once()
        prepare.assert_awaited_once()
        assert prepare.await_args.args[3] is capture
        await asyncio.to_thread(provider.close)
        assert provider.get(attached.id) is None
        assert provider.binding.capture is None


@pytest.mark.asyncio
@pytest.mark.parametrize("read", [False, True])
async def test_first_lookup_keeps_context_off_loop(monkeypatch, read):
    import threading

    from deerflow.agent_instances import first_tool
    from deerflow.sandbox import tools

    class Found(Exception):
        pass

    marker = object()
    thread = threading.get_ident()

    def lookup(*args):
        assert threading.get_ident() != thread
        assert runtime.current_environment() is marker
        raise Found

    async def allow(**kwargs):
        pass

    monkeypatch.setattr(tools, "authorize_sandbox_execution_async", allow)
    monkeypatch.setattr(first_tool, "is_capture_path" if read else "deferred_provider", lookup)
    tool = SimpleNamespace(context={}, state={})
    token = runtime._environment.set(marker)
    try:
        with pytest.raises(Found):
            if read:
                await tools._read_file_tool_async(tool, "/example")
            else:
                await tools._initialize_sandbox_async(tool, lazy_output=False)
    finally:
        runtime._environment.reset(token)


def test_non_mapping_command_leaves_the_next_tool_free_to_publish(monkeypatch):
    import threading

    from langgraph.types import Command

    from deerflow.sandbox.middleware import SandboxMiddleware

    provider = SimpleNamespace(get=lambda _: object(), state_published=threading.Lock())
    monkeypatch.setattr("deerflow.agent_instances.first_tool.deferred_provider", lambda: provider)
    original = Command(update=None)
    assert SandboxMiddleware.attach_sandbox_update(original, "fresh") is original
    assert "sandbox" in SandboxMiddleware.attach_sandbox_update(Command(update={}), "fresh").update


@pytest.mark.asyncio
async def test_join_during_cancelled_start_cleanup_retries(monkeypatch):
    from deerflow.agent_instances.first_tool import FirstTool
    from deerflow.sandbox.acquisition_stop import wait_unless_stopped

    loop = asyncio.get_running_loop()
    started, draining, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def acquire(*args, **kwargs):
        if started.is_set():
            assert release.is_set()
            return SimpleNamespace(sandbox=SimpleNamespace(id="fresh"))
        started.set()
        await wait_unless_stopped(loop.create_future(), 3)
        draining.set()
        await release.wait()
        raise asyncio.CancelledError

    monkeypatch.setattr("deerflow.agent_instances.first_tool.acquire_resident", acquire)
    binding = FirstTool(SimpleNamespace(execution=None), SimpleNamespace(loop=loop, provider=None), None, None, "run")
    helper = asyncio.create_task(binding.acquire())
    await started.wait()
    helper.cancel()
    await asyncio.wait_for(draining.wait(), 1)
    main = asyncio.create_task(binding.acquire())
    await asyncio.sleep(0)
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await helper
    assert await main == "fresh"


@pytest.mark.asyncio
@pytest.mark.parametrize("whole_run", [False, True])
async def test_helper_timeout_spares_the_main_tool(monkeypatch, whole_run):
    from deerflow.agent_instances.first_tool import FirstTool
    from deerflow.sandbox.acquisition_stop import acquisition_stopped, wait_unless_stopped

    loop = asyncio.get_running_loop()
    ready = loop.create_future()
    started = asyncio.Event()

    async def acquire(*args, **kwargs):
        started.set()
        await wait_unless_stopped(ready, 3)
        if acquisition_stopped():
            raise asyncio.CancelledError
        return SimpleNamespace(sandbox=SimpleNamespace(id="shared"))

    start = AsyncMock(side_effect=acquire)
    monkeypatch.setattr("deerflow.agent_instances.first_tool.acquire_resident", start)
    binding = FirstTool(SimpleNamespace(execution=None), SimpleNamespace(loop=loop, provider=None), None, None, "run")
    main = asyncio.create_task(binding.acquire())
    await started.wait()
    helper = asyncio.create_task(binding.acquire())
    await asyncio.sleep(0)
    if whole_run:
        await asyncio.wait_for(binding.finish(), 1)
        with pytest.raises(asyncio.CancelledError):
            await main
    else:
        helper.cancel()
        loop.call_later(0.05, lambda: ready.done() or ready.set_result(None))
        assert await main == "shared"
    with pytest.raises(asyncio.CancelledError):
        await helper
    start.assert_awaited_once()


@pytest.mark.asyncio
async def test_stop_cross_loop_helper_wait_and_retry(monkeypatch):
    from deerflow.agent_instances.first_tool import FirstTool
    from deerflow.sandbox.acquisition_stop import acquisition_stopped, wait_unless_stopped

    started = asyncio.Event()

    async def wait(*args, **kwargs):
        started.set()
        await wait_unless_stopped(asyncio.get_running_loop().create_future(), 1)
        if acquisition_stopped():
            raise asyncio.CancelledError
        return SimpleNamespace(sandbox=SimpleNamespace(id="missed-stop"))

    start = AsyncMock(side_effect=wait)
    monkeypatch.setattr("deerflow.agent_instances.first_tool.acquire_resident", start)
    binding = FirstTool(SimpleNamespace(execution=None), SimpleNamespace(loop=asyncio.get_running_loop(), provider=None), None, None, "run")

    async def helper():
        task = asyncio.create_task(binding.acquire())
        while not started.is_set():
            await asyncio.sleep(0.001)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    await asyncio.to_thread(asyncio.run, helper())
    assert binding.sandbox is None
    start.side_effect = None
    start.return_value = SimpleNamespace(sandbox=SimpleNamespace(id="new"))
    assert await binding.acquire() == "new"
    assert start.await_count == 2


@pytest.mark.asyncio
async def test_helper_file_checks_share_failure_and_continue(monkeypatch):
    from deerflow.agent_instances.first_tool import SetupError
    from deerflow.subagents.acceptance_checks import check_acceptance_criteria_async

    acquire = AsyncMock(side_effect=SetupError("Busy"))
    deferred = SimpleNamespace(sandbox=None, acquire_async=acquire, execution=SimpleNamespace(thread_id="chat"))
    monkeypatch.setattr("deerflow.agent_instances.first_tool.deferred_provider", lambda: deferred)
    verdict = await check_acceptance_criteria_async(["file:a exists", "file:b exists", "tests_passed:pytest"], runtime=SimpleNamespace(context={}, state={}))
    acquire.assert_awaited_once_with("chat")
    a, b, rest = verdict["leaves"]
    assert not a["checked"] and not b["checked"]
    assert "unavailable" in a["detail"]
    assert rest["family"] == "tests_passed"


@pytest.mark.asyncio
async def test_plain_admission_does_not_request_a_use(registry):
    from test_run_free_room import ENOUGH, _reply

    from app.gateway.agent_conversations import resident_run_admission

    residents, provider, _, _ = registry(max_runs_per_synth_sandbox=1)
    execution = _reply(residents, AsyncMock(return_value=ENOUGH))
    residents.claim_use(execution.instance, "other")
    async with resident_run_admission(execution, Mock(), idempotency_key=None, run_id="plain", early=False):
        assert not provider.calls and residents.entry(execution.instance).users == {"other"}


@pytest.mark.asyncio
@pytest.mark.parametrize("busy", [True, False])
async def test_oversized_answer_is_saved_or_shortened_without_replaying_tool(tmp_path, monkeypatch, busy):
    from langchain_core.messages import ToolMessage

    from deerflow.agent_instances.contract import ResidentRunLimit
    from deerflow.agent_instances.first_tool import FirstTool
    from deerflow.agents.middlewares.tool_output_budget_middleware import ToolOutputBudgetMiddleware, ToolOutputConfig

    execution, _, registry, _, attached, _, client = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(runtime, "current_environment", lambda: runtime._environment.get())
    execution = replace(execution, owner_loop=asyncio.get_running_loop())
    client.sandbox.write_file = Mock()
    client.sandbox.execute_command = Mock(return_value="OK")
    prepare = AsyncMock(side_effect=ResidentRunLimit("Test") if busy else None, return_value=client)
    monkeypatch.setattr("deerflow.agent_instances.first_tool.acquire_resident", prepare)
    middleware = ToolOutputBudgetMiddleware(ToolOutputConfig(externalize_min_chars=100, preview_head_chars=50, preview_tail_chars=30, fallback_max_chars=200, fallback_head_chars=80, fallback_tail_chars=40))
    with runtime.execution_scope(execution) as env:
        binding = FirstTool(env, registry, None, None, "run")
        env.provider = runtime.InstanceSandboxProvider(execution, None, binding=binding)
        tool = SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: execution, "thread_id": "chat"}, state={"sandbox": {"sandbox_id": "old"}}, config={})
        request = SimpleNamespace(runtime=tool, tool_call={"id": "one", "name": "search"})
        content = "plain text " * 1000
        handler = AsyncMock(return_value=ToolMessage(content, name="search", tool_call_id="one"))
        try:
            result = await middleware.awrap_tool_call(request, handler)
            handler.assert_awaited_once()
            prepare.assert_awaited_once()
            if busy:
                assert len(result.content) < len(content)
                assert "saved to" not in result.content
                client.sandbox.write_file.assert_not_called()
            else:
                assert "saved to" in result.update["messages"][0].content
                assert tool.state["sandbox"] == {"sandbox_id": attached.id}
                path, saved = client.sandbox.write_file.call_args.args
                assert path.startswith(execution.thread_paths["outputs_path"] + "/")
                assert saved == content
        finally:
            await asyncio.to_thread(env.provider.close)


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["uses", "capacity", "start", "files"])
async def test_concurrent_first_failure_is_shared_and_retry_is_fresh(monkeypatch, reason):
    from deerflow.agent_instances.contract import ResidentBusy, ResidentFilesFull, ResidentRunLimit, ResidentStartFailed
    from deerflow.agent_instances.first_tool import FirstTool, SetupError
    from deerflow.sandbox.exceptions import SandboxCapacityExceededError

    entered, release = asyncio.Event(), asyncio.Event()
    error, expected = {
        "uses": (ResidentRunLimit, "busy with other work"),
        "capacity": (ResidentBusy, "All sandbox replica slots"),
        "start": (ResidentStartFailed, "could not start"),
        "files": (ResidentFilesFull, "files are full"),
    }[reason]

    async def wait(*args, **kwargs):
        entered.set()
        await release.wait()
        raise error("Private name") from SandboxCapacityExceededError()

    start = AsyncMock(side_effect=wait)
    monkeypatch.setattr("deerflow.agent_instances.first_tool.acquire_resident", start)
    binding = FirstTool(SimpleNamespace(execution=None), SimpleNamespace(loop=asyncio.get_running_loop(), provider=None), None, None, "run")
    calls = [asyncio.create_task(binding.acquire()) for _ in range(3)]
    await entered.wait()
    release.set()
    failures = await asyncio.gather(*calls, return_exceptions=True)
    for failure in failures:
        assert isinstance(failure, SandboxCapacityExceededError if reason == "capacity" else SetupError)
        assert expected in str(failure) and "Private name" not in str(failure)
    start.assert_awaited_once()
    start.side_effect = None
    start.return_value = SimpleNamespace(sandbox=SimpleNamespace(id="ready"))
    assert await binding.acquire() == "ready"
