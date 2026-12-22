"""A subagent response cut at the provider output limit must not look like a clean completion."""

import asyncio
import importlib.util
import sys
from pathlib import Path

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import StructuredTool
from support.subagent_batches import batch_repository as batch_repository
from test_batch_dependencies import claim, create, finish

from deerflow.config.app_config import AppConfig
from deerflow.subagents.config import SubagentConfig
from deerflow.subagents.status_contract import format_subagent_result_message


@pytest.fixture
def executor_module(monkeypatch, tmp_path):
    # conftest installs an executor stub. Load the production module separately
    # so the real subagent middleware chain runs.
    path = Path(__file__).parents[1] / "packages/harness/deerflow/subagents/executor.py"
    spec = importlib.util.spec_from_file_location("_model_length_capped_executor", path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path))
    yield module
    module._shutdown_isolated_subagent_loop()


class RecordingModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def _executor(executor_module, monkeypatch, responses, tools, *, safety_config=None, model=None):
    if model is None:
        model = RecordingModel(messages=iter(responses))
    monkeypatch.setattr(executor_module, "create_chat_model", lambda **kwargs: model)
    app_config = AppConfig.model_validate(
        {
            "models": [{"name": "offline", "use": "langchain_openai:ChatOpenAI", "model": "offline"}],
            "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
            "summarization": {"enabled": False},
            "safety_finish_reason": safety_config or {},
        }
    )
    return executor_module.SubagentExecutor(
        config=SubagentConfig(name="writer", description="Offline writer", skills=[]),
        tools=tools,
        parent_model="offline",
        app_config=app_config,
        thread_id="length-thread",
        user_id="length-user",
    )


@pytest.mark.asyncio
async def test_length_capped_answer_completes_with_model_length_capped(executor_module, monkeypatch):
    responses = [AIMessage(content="## Draft\n\nSection 1 covers the", response_metadata={"finish_reason": "length"})]
    executor = _executor(executor_module, monkeypatch, responses, tools=[])

    result = await executor._aexecute("Write the long draft")

    assert result.status == executor_module.SubagentStatus.COMPLETED, result.error
    assert result.stop_reason == "model_length_capped"
    assert "Section 1 covers the" in result.result
    content, _ = format_subagent_result_message(result.status.value, result=result.result, stop_reason=result.stop_reason)
    assert content.startswith("Task Succeeded (capped: model output length limit)")


@pytest.mark.asyncio
async def test_length_capped_tool_call_is_dropped_not_executed(executor_module, monkeypatch):
    executed = []

    def write_report(content: str) -> str:
        """Write the report."""
        executed.append(content)
        return "written"

    tool = StructuredTool.from_function(write_report, name="write_report")
    responses = [
        AIMessage(
            content="",
            tool_calls=[{"name": "write_report", "args": {"content": "# Report\n\nhalf a sent"}, "id": "call-1"}],
            response_metadata={"finish_reason": "length"},
        ),
        AIMessage(content="unreachable: the capped turn must end the run"),
    ]
    executor = _executor(executor_module, monkeypatch, responses, tools=[tool])

    result = await executor._aexecute("Write the report to a file")

    assert executed == []
    assert result.status == executor_module.SubagentStatus.COMPLETED, result.error
    assert result.stop_reason == "model_length_capped"
    assert "output limit" in result.result


@pytest.mark.asyncio
async def test_interrupted_stream_produces_partial_work_and_no_retry_advice(executor_module, monkeypatch):
    from deerflow.agents.middlewares.delegation_ledger import extract_delegations, render_delegation_ledger
    from deerflow.subagents.status_contract import make_subagent_additional_kwargs

    executed = []

    def write_report(content: str) -> str:
        """Write the report."""
        executed.append(content)
        return "written"

    responses = [
        AIMessage(
            content="Draft ready.",
            tool_calls=[{"name": "write_report", "args": {"content": "partial"}, "id": "call-1"}],
            response_metadata={"stream_truncated": True},
        ),
        AIMessage(content="unexpected retry"),
    ]
    executor = _executor(executor_module, monkeypatch, responses, tools=[StructuredTool.from_function(write_report)])
    result = await executor._aexecute("Write the report to a file")

    assert not executed
    assert result.status == executor_module.SubagentStatus.COMPLETED, result.error
    assert result.stop_reason == "model_stream_interrupted"
    assert "Draft ready." in result.result
    assert "interrupted" in result.result
    content, _ = format_subagent_result_message(result.status.value, result=result.result, stop_reason=result.stop_reason)
    assert "Succeeded" not in content
    assert "interrupted" in content
    dispatch = AIMessage(content="", tool_calls=[{"name": "task", "id": "delegate", "args": {"description": "Write a report", "subagent_type": "writer"}}])
    metadata = make_subagent_additional_kwargs(result.status.value, result=result.result, stop_reason=result.stop_reason)
    reply = ToolMessage(content=content, tool_call_id="delegate", additional_kwargs=metadata)
    entries = extract_delegations([dispatch, reply])
    assert entries[0]["stop_reason"] == "model_stream_interrupted"
    guidance = render_delegation_ledger(entries)
    assert "verify" in guidance
    assert "raise the per-agent budget" not in guidance


@pytest.mark.asyncio
@pytest.mark.parametrize("allow_model_retry", [False, True])
@pytest.mark.parametrize("finish_reason", [None, "length", "MAX_TOKENS", ("error", 1), ("tool_calls", 1), (1, "tool_calls"), ("tool_calls", False), ("late",), ("legacy",)])
async def test_failed_stream_after_earlier_action_cannot_retry_batch(executor_module, monkeypatch, batch_repository, allow_model_retry, finish_reason):
    import httpx
    from test_openai_response_guard import FailingStream, _chunk, _stream_response, _tool_stream

    from deerflow.models.openai_response import GuardedChatOpenAI

    await create(batch_repository, [{"key": "write", "prompt": "Write two files"}, {"key": "read", "prompt": "Read files", "depends_on": ["write"]}], max_attempts=3)
    (item,) = await claim(batch_repository)
    executed = []

    probes = []

    def current_content(runtime, path):
        probes.append(path)
        # The recording tool starts with an empty sandbox. A second write
        # would target an existing file and require a fresh read.
        if path not in executed:
            raise FileNotFoundError(2, "File not found", path)
        return "written"

    monkeypatch.setattr("deerflow.agents.middlewares.read_before_write_middleware.read_current_file_content", current_content)

    def write_file(path: str, content: str) -> str:
        """Record committed actions without writing files."""
        executed.append(path)
        return "written"

    requests = []
    second = _tool_stream("cut_nofinish")
    if finish_reason == ("late",):
        second = _tool_stream("valid_nofinish") + (_chunk({}, "tool_calls") + _chunk({"tool_calls": [{"index": 0}]})).encode()
    elif finish_reason == ("legacy",):
        second = (_chunk({"role": "assistant", "function_call": {"name": "write_file", "arguments": "{"}}) + _chunk({"function_call": {"name": 1, "arguments": "}"}})).encode()
    elif isinstance(finish_reason, tuple):
        second += "".join(_chunk({}, reason) for reason in finish_reason).encode()
    elif finish_reason:
        second += _chunk({}, finish_reason).encode()
    stream = FailingStream(second.replace(b"call_1", b"call_2").replace(b"chatcmpl-1", b"chatcmpl-2"), httpx.ReadError("dropped connection"))

    def respond(request):
        requests.append(request)
        if len(requests) == 1:
            return _stream_response(_tool_stream("full"))
        if len(requests) == 2:
            return _stream_response(stream)
        return _stream_response(_chunk({"role": "assistant", "content": "unexpected retry"}, "stop").encode())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False) as client:
        model = GuardedChatOpenAI(model="offline", api_key="offline", base_url="https://provider.invalid/v1", streaming=True, max_retries=0, http_async_client=client)
        executor = _executor(executor_module, monkeypatch, [], tools=[StructuredTool.from_function(write_file)], model=model)
        if not allow_model_retry:
            # Expose a failed model attempt directly to the batch retry policy.
            executor.app_config.llm_call.retry_max_attempts = 1
        result = await executor._aexecute(item["prompt"])

    assert probes == executed == ["/mnt/user-data/workspace/billing.py"]
    succeeded = result.status == executor_module.SubagentStatus.COMPLETED
    assert await finish(batch_repository, item, succeeded=succeeded, result=result.result, error=result.error, stop_reason=result.stop_reason)
    assert not await claim(batch_repository)
    expected = "model_length_capped" if isinstance(finish_reason, str) else "model_stream_interrupted"
    assert succeeded and result.stop_reason == expected
    assert len(requests) == 2 and stream.closed
    parent, child = await batch_repository.list_items("batch", user_id="owner")
    assert (parent["attempt"], parent["stop_reason"]) == (1, expected)
    assert (child["attempt"], child["status"]) == (0, "failed")


@pytest.mark.asyncio
@pytest.mark.parametrize("bound", [False, True], ids=["ordinary", "bound"])
@pytest.mark.parametrize("drop", [False, True], ids=["clean", "dropped"])
@pytest.mark.parametrize("api", ["chat", "responses", "configured-text"])
async def test_safety_guard_blocks_batch_dependents(executor_module, monkeypatch, batch_repository, bound, drop, api):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    import httpx
    import test_bound_batch_lifecycle as job
    from test_openai_response_guard import FailingStream, _chunk, _responses_stream, _stream_response, _text_stream_no_finish, _tool_stream
    from test_task_tool_core_logic import _make_runtime, _make_subagent_config, task_tool_module

    from deerflow.config.subagent_batches_config import SubagentBatchesConfig
    from deerflow.config.subagent_runtime_config import SubagentRuntimeConfig
    from deerflow.models.openai_response import GuardedChatOpenAI
    from deerflow.subagents import batch_service
    from deerflow.subagents.status_contract import effective_stop_reason

    repo = batch_repository
    if bound:
        await job.start(repo, max_attempts=3)
        (item,) = await job.items(repo, "first-run")
    else:
        await create(repo, job.ITEMS, max_attempts=3)
        (item,) = await claim(repo)

    calls = []
    executed = []

    def write_file(path: str, content: str) -> str:
        """Record any attempted file write."""
        executed.append(path)
        return "written"

    safety = None
    if api == "configured-text":
        safety = {"detectors": [{"use": "deerflow.agents.middlewares.safety_termination_detectors:OpenAICompatibleContentFilterDetector", "config": {"finish_reasons": ["sensitive"]}}]}
        body = _text_stream_no_finish() + _chunk({}, "sensitive").encode()
    elif api == "responses":
        body = _responses_stream(cut=False, status="incomplete", reason="content_filter")
    else:
        body = _tool_stream("cut_nofinish") + _chunk({}, "content_filter").encode()

    def respond(request):
        calls.append(request)
        return _stream_response(FailingStream(body, httpx.ReadError("dropped after filter")) if drop else body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False) as client:
        model = GuardedChatOpenAI(model="offline", api_key="offline", base_url="https://provider.invalid/v1", streaming=True, max_retries=0, http_async_client=client, use_responses_api=api == "responses")
        executor = _executor(executor_module, monkeypatch, [], tools=[StructuredTool.from_function(write_file)], model=model, safety_config=safety)
        executor.app_config.llm_call.retry_max_attempts = 1
        result = await executor._aexecute("Write files")

    assert not executed and len(calls) == 1
    assert result.status == executor_module.SubagentStatus.COMPLETED
    assert effective_stop_reason(result) is None  # The public task vocabulary is unchanged.
    if bound:
        monkeypatch.setattr(task_tool_module, "SubagentStatus", executor_module.SubagentStatus)
        monkeypatch.setattr(task_tool_module, "SubagentExecutor", MagicMock(return_value=SimpleNamespace(execute_async=lambda prompt, task_id: task_id)))
        monkeypatch.setattr(task_tool_module, "get_subagent_config", lambda _name, **kwargs: _make_subagent_config())
        monkeypatch.setattr(task_tool_module, "get_background_task_result", lambda _: result)
        monkeypatch.setattr(task_tool_module, "get_stream_writer", lambda: lambda _: None)
        monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **kwargs: [])
        fields = await task_tool_module._execute_delegation(_make_runtime(), "Write files", "general-purpose", "task-1", result_builder=dict)
        assert fields["status"] == "completed"
        assert await job.finish(repo, item["id"], "first-run", stop_reason=fields["stop_reason"])
        assert not await job.items(repo, "first-run")
    else:
        monkeypatch.setattr(batch_service, "SubagentStatus", executor_module.SubagentStatus)
        service = batch_service.SubagentBatchService(repository=repo, config=SubagentBatchesConfig(), runtime_config=SubagentRuntimeConfig())
        fields = service._result_settlement(result, SimpleNamespace(owner="worker"), "offline")
        assert await repo.finalize_item(item["id"], **fields)
        assert not await claim(repo)
    parent, child = await repo.list_items("batch", user_id="owner")
    assert (parent["status"], parent["attempt"], parent["stop_reason"]) == ("succeeded", 1, "safety_capped")
    assert (child["status"], child["attempt"]) == ("failed", 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["close-error", "deadline", "timeout", "ordinary-error", "poll-before-guard"])
async def test_cleanup_after_an_interruption_cannot_retry_earlier_actions(executor_module, monkeypatch, batch_repository, ending):
    await create(batch_repository, [{"key": "write", "prompt": "Write both sections"}, {"key": "read", "prompt": "Read sections", "depends_on": ["write"]}], max_attempts=3)
    (item,) = await claim(batch_repository)
    executed = []

    def write_report(content: str) -> str:
        """Record an observable side effect."""
        executed.append(content)
        return "written"

    interrupted = ending != "ordinary-error"
    responses = [
        AIMessage(content="", tool_calls=[{"name": "write_report", "args": {"content": "first"}, "id": "done"}]),
        AIMessage(
            content=[{"type": "reasoning", "text": "private reasoning"}, {"type": "text", "text": "One receipt matched.<thi"}, {"type": "text", "text": "nk>unpublished"}],
            tool_calls=[{"name": "write_report", "args": {"content": "unfinished"}, "id": "cut"}],
            response_metadata={"stream_truncated": True},
        )
        if interrupted
        else AIMessage(content="Finished"),
    ]
    executor = _executor(executor_module, monkeypatch, responses, tools=[StructuredTool.from_function(write_report)])
    status = executor_module.SubagentStatus
    result = executor_module.SubagentResult(task_id=item["id"], trace_id="test", status=status.PENDING)
    timeout = executor_module._ExecutionTimeout(60, status.TIMED_OUT, "Deadline exceeded")
    result._execution_timeout = timeout
    closing = asyncio.Event()
    close = executor_module.close_agent_stream

    if ending == "poll-before-guard":
        update = result.update_knowledge_sources

        def race_poll_timeout(messages):
            # The graph yields the raw model reply before its after-model hooks.
            # Have the poller publish a timeout and stop at this very boundary.
            update(messages)
            if messages and messages[-1].response_metadata.get("stream_truncated") and messages[-1].tool_calls:
                assert result.try_set_terminal(status.TIMED_OUT, error="Polling timeout")
                result.cancel_event.set()

        monkeypatch.setattr(result, "update_knowledge_sources", race_poll_timeout)

    async def close_stream(stream):
        await close(stream)
        if ending.endswith("error"):
            raise RuntimeError("stream close failed")
        timeout.deadline = 0
        if ending == "timeout":
            closing.set()
            await asyncio.Event().wait()

    monkeypatch.setattr(executor_module, "close_agent_stream", close_stream)
    task = asyncio.create_task(executor._aexecute(item["prompt"], result))
    if ending == "timeout":
        await asyncio.wait_for(closing.wait(), timeout=10)
        outcome, detached = await executor._await_admitted_execution(task, result, timeout, execution_id=item["id"])
        assert detached and outcome is result
        await asyncio.gather(task, return_exceptions=True)
    else:
        assert await task is result
    assert executed == ["first"]
    assert result.status == (status.FAILED if ending.endswith("error") else status.TIMED_OUT)
    if ending == "poll-before-guard":
        assert result.error == "Polling timeout"
    else:
        assert result.error == ("stream close failed" if ending.endswith("error") else "Deadline exceeded")
    if interrupted:
        assert result.result == "One receipt matched."
    else:
        assert result.result is None
    assert await finish(batch_repository, item, succeeded=False, error=result.error, stop_reason=result.stop_reason, result=result.result, result_preview=result.result)
    next_items = await claim(batch_repository)
    if interrupted:
        assert not next_items
        assert result.stop_reason == "model_stream_interrupted"
        parent, child = await batch_repository.list_items("batch", user_id="owner")
        assert (parent["status"], parent["stop_reason"], parent["attempt"]) == ("failed", "model_stream_interrupted", 1)
        assert (child["status"], child["attempt"]) == ("failed", 0)
    else:
        assert result.stop_reason is None
        assert [(row["item_key"], row["attempt"]) for row in next_items] == [("write", 2)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("metadata", "safety_config", "interrupted"),
    [
        pytest.param({"object": "response", "status": "in_progress"}, None, True, id="native-unfinished"),
        pytest.param({"stream_truncated": True, "finish_reason": "content_filter", "stream_terminal_invalidated": True}, None, True, id="invalidated-safety"),
        pytest.param({"stream_truncated": True, "finish_reason": "content_filter"}, None, False, id="chat-safety"),
        pytest.param({"stream_truncated": True, "finish_reason": "content_filter"}, {"enabled": False}, True, id="disabled-safety"),
        pytest.param(
            {"stream_truncated": True, "finish_reason": "sensitive"},
            {"detectors": [{"use": "deerflow.agents.middlewares.safety_termination_detectors:OpenAICompatibleContentFilterDetector", "config": {"finish_reasons": ["sensitive"]}}]},
            False,
            id="configured-safety",
        ),
        pytest.param({"stream_truncated": True, "status": "incomplete", "incomplete_details": {"reason": "content_filter"}}, None, False, id="responses-safety"),
        pytest.param({"stream_truncated": True, "status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}, None, False, id="responses-length"),
        pytest.param({"finish_reason": "tool_calls"}, None, False, id="ordinary-call"),
    ],
)
async def test_failure_before_after_model_keeps_only_confirmed_interruptions(executor_module, monkeypatch, metadata, safety_config, interrupted):
    response = AIMessage(content="", tool_calls=[{"name": "write_report", "args": {}, "id": "pending"}], response_metadata=metadata)
    executor = _executor(executor_module, monkeypatch, [response], tools=[], safety_config=safety_config)
    status = executor_module.SubagentStatus
    result = executor_module.SubagentResult(task_id="race", trace_id="test", status=status.PENDING)

    def fail_on_model_reply(messages):
        if messages and isinstance(messages[-1], AIMessage) and messages[-1].tool_calls:
            raise RuntimeError("Stream observer failed")

    monkeypatch.setattr(result, "update_knowledge_sources", fail_on_model_reply)
    await executor._aexecute("Write sections", result)
    assert result.status == status.FAILED and result.error == "Stream observer failed"
    assert result.stream_interrupted is interrupted
    assert result.stop_reason == ("model_stream_interrupted" if interrupted else None)


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["close-error", "recursion", "hard-timeout"])
async def test_polling_backstop_can_win_between_guard_and_terminal_write(executor_module, monkeypatch, ending):
    from concurrent.futures import ThreadPoolExecutor

    from langgraph.errors import GraphRecursionError

    interrupted = AIMessage(content="Partial", tool_calls=[{"name": "write_report", "args": {}, "id": "cut"}], response_metadata={"stream_truncated": True})
    executor = _executor(executor_module, monkeypatch, [interrupted], tools=[])
    status = executor_module.SubagentStatus
    result = executor_module.SubagentResult(task_id="race", trace_id="test", status=status.PENDING)
    timeout = executor_module._ExecutionTimeout(60, status.TIMED_OUT, "Deadline exceeded")
    result._execution_timeout = timeout
    close = executor_module.close_agent_stream
    closing = asyncio.Event()

    async def close_stream(stream):
        await close(stream)
        if ending == "recursion":
            raise GraphRecursionError("No steps left")
        if ending == "close-error":
            raise RuntimeError("Stream close failed")
        timeout.deadline = 0
        closing.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(executor_module, "close_agent_stream", close_stream)
    publish = result.try_set_terminal
    with ThreadPoolExecutor(max_workers=1) as poller:

        def race_terminal(*args, **kwargs):
            # Polling timeout runs on the parent thread. Let it publish while
            # the child or hard timeout watcher is about to write its result.
            if not result.status.is_terminal:
                assert poller.submit(publish, status.TIMED_OUT, error="Polling timeout").result(timeout=5)
            return publish(*args, **kwargs)

        monkeypatch.setattr(result, "try_set_terminal", race_terminal)
        task = asyncio.create_task(executor._aexecute("Write sections", result))
        if ending == "hard-timeout":
            await asyncio.wait_for(closing.wait(), timeout=10)
            await executor._await_admitted_execution(task, result, timeout, execution_id=result.task_id)
            await asyncio.gather(task, return_exceptions=True)
        else:
            await task
    assert result.status == status.TIMED_OUT
    assert result.error == "Polling timeout"
    assert result.result == "Partial"
    assert result.stop_reason == "model_stream_interrupted"


@pytest.mark.parametrize("guarded", [True, False])
def test_expired_execution_only_keeps_interrupted_partial(executor_module, guarded):
    status = executor_module.SubagentStatus
    result = executor_module.SubagentResult("task", "trace", status.RUNNING)
    result._execution_timeout = executor_module._ExecutionTimeout(60, status.TIMED_OUT, "deadline", deadline=0)
    reason = "model_stream_interrupted" if guarded else "turn_capped"
    assert result.try_set_terminal(status.COMPLETED, result="One receipt matched.", stop_reason=reason)
    assert result.status == status.TIMED_OUT and result.error == "deadline"
    assert result.stop_reason == (reason if guarded else None)
    assert result.result == ("One receipt matched." if guarded else None)
    assert not result.try_set_terminal(status.COMPLETED, result="Late reply")
    assert result.result == ("One receipt matched." if guarded else None)


@pytest.mark.asyncio
@pytest.mark.parametrize("bound", [False, True])
@pytest.mark.parametrize("interrupted", [False, True])
async def test_failed_partial_owner_read_and_export(batch_repository, monkeypatch, bound, interrupted):
    import json
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import test_bound_batch_lifecycle as job

    from app.gateway.routers import subagent_batches as router

    repo = batch_repository
    if bound:
        await job.start(repo, max_attempts=3 if interrupted else 1)
        (item,) = await job.items(repo, "first-run")
    else:
        await create(repo, job.ITEMS, max_attempts=3 if interrupted else 1)
        (item,) = await claim(repo)
    fields = dict(
        succeeded=False,
        result="One receipt matched.",
        result_preview="One receipt",
        result_truncated=True,
        result_artifact={"report": "source"},
        error="deadline",
        stop_reason="model_stream_interrupted" if interrupted else None,
        model_name="offline",
        token_usage={"total_tokens": 11},
        completed_at=datetime.now(UTC),
    )
    if bound:
        assert not await repo.finish_bound_item("batch", item["id"], **job.CTX, run_id="first-run", lease_owner="stale", **fields)
        assert await repo.finish_bound_item("batch", item["id"], **job.CTX, run_id="first-run", lease_owner="execution", **fields)
        assert not await job.items(repo, "first-run")
    else:
        assert not await finish(repo, item, lease_owner="stale", **fields)
        assert await finish(repo, item, **fields)
        assert not await claim(repo)
    assert await repo.list_items("batch", user_id="other", include_result=True) is None
    parent, child = await repo.list_items("batch", user_id="owner", include_result=True, include_retry_token=True)
    assert (parent["status"], parent["error"], parent["stop_reason"], parent["attempt"]) == ("failed", "deadline", fields["stop_reason"], 1)
    assert (child["status"], child["attempt"]) == ("failed", 0)
    assert bool(parent.get("retry_token")) is (not bound)
    if interrupted and not bound:
        assert await repo.retry_item("batch", item["id"], user_id="owner", retry_token=parent["retry_token"]) is None
        assert not await claim(repo)
    monkeypatch.setattr(router, "get_current_user", AsyncMock(return_value="owner"))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(subagent_batch_repo=repo, subagent_batches_available=False)))
    response = await router.export_batch_results.__wrapped__(thread_id="thread", batch_id="batch", request=request)
    exported, _ = [json.loads(line) async for line in response.body_iterator]
    assert "retry_token" not in exported and "prompt" not in exported
    for row in (parent, exported):
        assert row["result"] == (fields["result"] if interrupted else None)
        assert row["result_preview"] == (fields["result_preview"] if interrupted else None)
        assert row["result_truncated"] is interrupted
        assert row["result_artifact"] == (fields["result_artifact"] if interrupted else None)
        assert row["acceptance_verdict"] is None


@pytest.mark.parametrize("status", ["FAILED", "TIMED_OUT", "CANCELLED"])
@pytest.mark.parametrize("hidden", [False, True])
def test_late_interruption_keeps_published_terminal_winner(executor_module, status, hidden):
    from deerflow.subagents.status_contract import interrupted_batch_report

    states = executor_module.SubagentStatus
    result = executor_module.SubagentResult("task", "trace", states.RUNNING)
    assert result.try_set_terminal(states[status], error="first outcome")
    result.capture_interrupted_reply(
        AIMessage(
            content=[{"type": "output_text", "text": "One receipt matched."}, {"type": "function_call", "text": "hidden arguments"}, {"type": "reasoning", "text": "private"}],
            additional_kwargs={"hide_from_ui": hidden},
        ),
        "Interrupted.",
    )
    assert result.status == states[status] and result.error == "first outcome"
    assert result.result is None and result.stop_reason is None
    assert result.stream_interrupted
    assert interrupted_batch_report(result) == (None if hidden or status == "CANCELLED" else "One receipt matched.")
    assert interrupted_batch_report(result, supervised=True) == (None if hidden else "One receipt matched.")


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["normal", "recursion"])
@pytest.mark.parametrize("hidden", [False, True])
async def test_completed_interruption_only_publishes_visible_words(executor_module, monkeypatch, batch_repository, ending, hidden):
    import json
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from langgraph.errors import GraphRecursionError
    from test_task_tool_core_logic import _make_runtime, _make_subagent_config, task_tool_module

    from deerflow.agents.middlewares.model_length_finish_reason_middleware import interrupted_reply_notice
    from deerflow.config.subagent_batches_config import SubagentBatchesConfig
    from deerflow.config.subagent_runtime_config import SubagentRuntimeConfig
    from deerflow.subagents import batch_service

    repo = batch_repository
    await create(repo, [{"key": "first", "prompt": "Write"}, {"key": "second", "prompt": "Read", "depends_on": ["first"]}], max_attempts=3)
    (item,) = await claim(repo)
    executed = []

    def write_report(content: str) -> str:
        """Record one execution."""
        executed.append(content)
        return "earlier tool result"

    responses = [
        AIMessage(id="repeated", content="Earlier step", tool_calls=[{"name": "write_report", "args": {"content": "first"}, "id": "done"}]),
        AIMessage(
            id="repeated",
            content=[{"type": "reasoning", "text": "private reasoning"}, {"type": "text", "text": "One receipt matched.<thi"}, {"type": "text", "text": "nk>unpublished"}],
            tool_calls=[{"name": "write_report", "args": {"content": "unfinished arguments"}, "id": "cut"}],
            additional_kwargs={"hide_from_ui": hidden, "reasoning_content": "private reasoning"},
            response_metadata={"stream_truncated": True},
        ),
    ]
    executor = _executor(executor_module, monkeypatch, responses, tools=[StructuredTool.from_function(write_report)])
    close = executor_module.close_agent_stream

    async def close_stream(stream):
        await close(stream)
        raise GraphRecursionError("No steps left")

    if ending == "recursion":
        monkeypatch.setattr(executor_module, "close_agent_stream", close_stream)
    result = await executor._aexecute(item["prompt"])
    assert result.status == executor_module.SubagentStatus.COMPLETED
    assert result.stop_reason == "model_stream_interrupted" and executed == ["first"]
    notice = interrupted_reply_notice(None)
    expected = notice if hidden else f"One receipt matched.\n\n{notice}"

    monkeypatch.setattr(batch_service, "SubagentStatus", executor_module.SubagentStatus)
    service = batch_service.SubagentBatchService(repository=repo, config=SubagentBatchesConfig(), runtime_config=SubagentRuntimeConfig())
    fields = service._result_settlement(result, SimpleNamespace(owner="worker"), "offline")
    assert await repo.finalize_item(item["id"], **fields)
    assert not await claim(repo)
    stored, child = await repo.list_items("batch", user_id="owner", include_result=True)
    assert child["status"] == "failed"

    events = []
    monkeypatch.setattr(task_tool_module, "SubagentStatus", executor_module.SubagentStatus)
    monkeypatch.setattr(task_tool_module, "SubagentExecutor", MagicMock(return_value=SimpleNamespace(execute_async=lambda prompt, task_id: task_id)))
    monkeypatch.setattr(task_tool_module, "get_subagent_config", lambda _name, **kwargs: _make_subagent_config())
    monkeypatch.setattr(task_tool_module, "get_background_task_result", lambda _: result)
    monkeypatch.setattr(task_tool_module, "get_stream_writer", lambda: events.append)
    monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **kwargs: [])
    await task_tool_module._execute_delegation(_make_runtime(), "Write", "general-purpose", "task-1")
    steps = [event["message"] for event in events if event["type"] == "task_running"]
    assert steps == result.ai_messages
    assert steps[0]["content"] == "Earlier step" and steps[0]["tool_calls"][0]["args"] == {"content": "first"}
    assert steps[1]["content"] == "earlier tool result"
    if hidden:
        assert "One receipt matched." not in json.dumps(steps)
    assert "private reasoning" not in json.dumps(steps)
    assert "unpublished" not in json.dumps(steps)
    assert "unfinished arguments" not in json.dumps(steps)
    assert len(steps) == 3 and not steps[-1]["tool_calls"]
    assert steps[-1]["content"] == expected
    assert result.result == stored["result"] == stored["result_preview"] == expected
