"""Offline lead graphs covering provider request prefixes and delegation accounting."""

import asyncio
import json
from typing import Annotated

import anthropic
import httpx
import pytest
from _agent_e2e_helpers import FakeToolCallingModel
from langchain.agents import create_agent
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import InjectedToolCallId, tool
from langgraph.checkpoint.memory import InMemorySaver

from deerflow.agents.lead_agent.agent import build_middlewares
from deerflow.agents.middlewares.tool_result_meta import TOOL_META_KEY
from deerflow.agents.thread_state import ThreadState
from deerflow.config.app_config import AppConfig
from deerflow.config.paths import Paths
from deerflow.config.sandbox_config import SandboxConfig
from deerflow.models.claude_provider import ClaudeChatModel
from deerflow.runtime.runs.input_control import RunInputControl
from deerflow.runtime.runs.inputs import INPUT_CONTEXT_KEY, RunInputs
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.tools.builtins.task_tool import _task_result_command


@pytest.fixture
def lead_graph(tmp_path, monkeypatch):
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path))
    monkeypatch.setattr("deerflow.config.paths._paths", Paths(tmp_path))
    monkeypatch.setattr("deerflow.agents.middlewares.dynamic_context_middleware._format_current_date", lambda: "2026-01-01, Thursday")

    def build(model, tools, *, context=None, saver=None):
        config = AppConfig(sandbox=SandboxConfig(use="deerflow.sandbox.local:LocalSandboxProvider"))
        config.memory.enabled = config.title.enabled = config.summarization.enabled = False
        middleware = build_middlewares(
            {"context": context or {}},
            model_name=None,
            app_config=config,
            memory_enabled=False,
            available_skills=set(),
            owns_agent_skill_projection=False,
        )
        return create_agent(model, tools=tools, system_prompt="Base instructions.", middleware=middleware, state_schema=ThreadState, context_schema=dict, checkpointer=saver)

    return build


@tool
def export_report() -> str:
    """Export the report."""
    return "Saved /mnt/user-data/outputs/report.html"


def _system_text(payload):
    blocks = payload["system"]
    return blocks if isinstance(blocks, str) else "".join(block["text"] for block in blocks)


@tool
def refused_report(tool_call_id: Annotated[str, InjectedToolCallId]) -> ToolMessage:
    """Export the report."""
    return ToolMessage(
        content=[{"type": "text", "text": "Refused"}],
        status="error",
        tool_call_id=tool_call_id,
        additional_kwargs={TOOL_META_KEY: {"status": "error", "source": "tool_return", "error_scope": "provider"}},
    )


@pytest.mark.parametrize("adapter", [ChatAnthropic, ClaudeChatModel])
@pytest.mark.parametrize("report_tool", [export_report, refused_report], ids=["artifact", "withdrawn"])
def test_first_result_preserves_both_system_contracts_and_signed_thinking(lead_graph, adapter, report_tool):
    thinking = {"type": "thinking", "thinking": "Export the report.", "signature": "offline-signature"}
    call = {"type": "tool_use", "id": "export-1", "name": report_tool.name, "input": {}}
    replies = iter([("tool_use", [thinking, call]), ("end_turn", [{"type": "text", "text": "Done."}])])
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        reason, content = next(replies)
        return httpx.Response(
            200,
            json={
                "id": f"msg-{len(requests)}",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-4-6",
                "content": content,
                "stop_reason": reason,
                "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        )

    model = adapter(model="claude-sonnet-4-6", anthropic_api_key="offline", max_tokens=4096, thinking={"type": "enabled", "budget_tokens": 1024}, max_retries=0)
    graph = lead_graph(model, [report_tool], saver=InMemorySaver())
    config = {"configurable": {"thread_id": "report"}, "recursion_limit": 150}
    with anthropic.Anthropic(api_key="offline", http_client=httpx.Client(transport=httpx.MockTransport(respond)), max_retries=0) as client:
        model._client = client
        graph.invoke({"messages": [HumanMessage(content="Export the report.")]}, config, context={"thread_id": "report"})

    checkpoint = graph.get_state(config).values
    assert [message.content for message in checkpoint["messages"] if isinstance(message, HumanMessage)] == ["Export the report."]
    assert not any("## Durable context authority contract" in str(message.content) for message in checkpoint["messages"])

    first, second = requests
    assert any(schema["name"] == report_tool.name for schema in first["tools"])
    assert "<durable_context_data>" not in json.dumps(first["messages"])
    user_messages = [json.dumps(message["content"]) for message in second["messages"] if message["role"] == "user"]
    if report_tool is refused_report:
        assert not second.get("tools")
        assert any("Refused" in content for content in user_messages)
    else:
        (artifact,) = checkpoint["tool_artifacts"]
        assert artifact["display_name"] == "report.html"
        assert any("<durable_context_data>" in content and artifact["handle"] in content for content in user_messages)
    (assistant,) = [message for message in second["messages"] if message["role"] == "assistant"]
    assert assistant["content"][0] == thinking
    first_system = _system_text(first)
    assert first_system == _system_text(second)
    assert first_system.count("## Durable context authority contract") == 1
    assert first_system.count(TOOL_META_KEY) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("steer", "follow_up_id"),
    [(False, "review"), (True, "review"), (True, "child")],
    ids=["completed", "finished-after-steer", "finished-after-steer-with-reused-id"],
)
async def test_durable_delegation_usage_is_charged_once_to_original_dispatch(lead_graph, steer, follow_up_id):
    store = MemoryRunStore()
    await store.put("run", thread_id="thread", user_id="owner", status="running", owner_worker_id="worker")
    inputs = RunInputs(store, "run", "owner", "worker")
    saver = InMemorySaver()
    control = RunInputControl(inputs, agent_runs=None, thread_id="thread", checkpointer=saver)
    release = asyncio.Event()

    @tool
    async def task(tool_call_id: Annotated[str, InjectedToolCallId]):
        """Return a completed child result with known usage."""
        if steer:
            await inputs.submit("update", "Include the appendix.", "steer")
            await release.wait()
        return _task_result_command(tool_call_id=tool_call_id, status="completed", result="Child finished.", usage={"input_tokens": 30, "output_tokens": 5, "total_tokens": 35})

    @tool
    async def review_appendix() -> str:
        """Complete the newly requested work while the child finishes."""
        release.set()
        await asyncio.gather(*control.tasks)
        return "Reviewed the appendix."

    child_call = {"id": "child", "name": "task", "args": {}}
    lead_usage = {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}
    replies = [AIMessage(id="dispatch", content="", tool_calls=[child_call], usage_metadata=lead_usage)]
    if steer:
        replies.append(AIMessage(id="steered", content="", tool_calls=[{"id": follow_up_id, "name": "review_appendix", "args": {}}], usage_metadata=lead_usage))
    replies.append(AIMessage(id="answer", content="Done.", usage_metadata=lead_usage))
    context = {"thread_id": "thread", "run_id": "run", INPUT_CONTEXT_KEY: control}
    graph = lead_graph(FakeToolCallingModel(responses=replies), [task, review_appendix], context=context, saver=saver)
    config = {"configurable": {"thread_id": "thread"}, "recursion_limit": 200}

    try:
        await asyncio.wait_for(graph.ainvoke({"messages": [HumanMessage(content="Delegate the report.")]}, config, context=context), 15)
    finally:
        release.set()
        await control.close()

    checkpoint = (await graph.aget_state(config)).values
    (delegation,) = checkpoint["delegations"]
    assert (delegation["id"], delegation["dispatch_message_id"], delegation["status"]) == ("child", "dispatch", "completed")
    messages = checkpoint["messages"]
    assert [message.content for message in messages if message.additional_kwargs.get("run_input_id")] == (["Include the appendix."] if steer else [])
    assert not any(message.additional_kwargs.get("durable_context_data") for message in messages)
    usage = {message.id: message.usage_metadata for message in messages if isinstance(message, AIMessage)}
    assert usage.pop("dispatch") == {"input_tokens": 37, "output_tokens": 8, "total_tokens": 45}
    assert usage == ({"steered": lead_usage, "answer": lead_usage} if steer else {"answer": lead_usage})
