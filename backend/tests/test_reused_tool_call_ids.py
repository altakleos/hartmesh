"""A provider that numbers every response's calls from ``call_0`` must not mix calls up.

Real graphs with the sandbox, pairing and error-handling middlewares and a run
journal: an approval card, an old result and a stopped call each stay with the
call that caused them, in the model's request and in the run history.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest
from _agent_e2e_helpers import FakeToolCallingModel
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain.tools import tool
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from langgraph.checkpoint.memory import InMemorySaver
from test_sandbox_middleware import _NetworkPolicyProvider, _RecordingModel

from deerflow.agents.middlewares.dangling_tool_call_middleware import DanglingToolCallMiddleware
from deerflow.agents.middlewares.run_input_middleware import RunInputAdmissionMiddleware, RunInputMiddleware, RunInputReplanMiddleware
from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware
from deerflow.agents.thread_state import ThreadState
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.runtime.journal import RunJournal
from deerflow.runtime.runs.input_control import RunInputControl
from deerflow.runtime.runs.inputs import INPUT_CONTEXT_KEY, RunInputs
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.sandbox.middleware import SandboxMiddleware
from deerflow.sandbox.sandbox_provider import reset_sandbox_provider, set_sandbox_provider

_INTERRUPTED = "[Tool call was interrupted and did not return a result.]"


def _call(command: str) -> AIMessage:
    return AIMessage(id=f"ai-{command}", content="", tool_calls=[{"id": "call_0", "name": "bash", "args": {"command": command}}])


def _approval(request_id: str) -> HumanMessage:
    response = {
        "version": 1,
        "kind": "human_input_response",
        "source": "sandbox_network",
        "request_id": request_id,
        "response_kind": "option",
        "option_id": "allow_temporary",
        "value": "Allow network access for 5 minutes",
    }
    return HumanMessage(content=response["value"], additional_kwargs={"hide_from_ui": True, "human_input_response": response})


async def _tool_results(store, run_id: str) -> list[tuple[str, str]]:
    return [(event["content"]["id"], event["content"]["content"]) for event in await store.list_events("thread", run_id) if event["event_type"] == "llm.tool.result"]


@pytest.mark.anyio
async def test_a_card_an_approval_and_a_stopped_call_stay_with_their_own_calls() -> None:
    provider = _NetworkPolicyProvider()
    store = MemoryRunEventStore()
    commands: list[str] = []

    @tool("bash")
    def bash(command: str) -> str:
        """Run a command."""
        commands.append(command)
        if command == "download":
            provider.events = [{"request_id": "req-1", "host": "example.com", "port": 443, "method": "CONNECT"}]
        return f"{command} output"

    model = _RecordingModel(responses=[_call("download"), _call("retry"), AIMessage(content="retried"), _call("list"), AIMessage(content="listed")], requests=[])
    agent = create_agent(model, [bash], middleware=[SandboxMiddleware(), DanglingToolCallMiddleware(), ToolErrorHandlingMiddleware()], checkpointer=InMemorySaver())

    async def run(run_id: str, *messages) -> dict:
        journal = RunJournal(run_id, "thread", store, flush_threshold=100)
        config = {"configurable": {"thread_id": "thread"}, "callbacks": [journal]}
        state = await agent.ainvoke({"messages": list(messages), "sandbox": {"sandbox_id": "existing"}}, config, context={"thread_id": "thread"})
        await journal.flush()
        return state

    set_sandbox_provider(provider)
    try:
        # The person stopped the first call while it ran, so it stored no result.
        refused = await run("run-1", HumanMessage("run the long job"), _call("stopped"), HumanMessage("download it instead"))
        await run("run-2", _approval("req-1"))
        await run("run-3", HumanMessage("list the files"))
    finally:
        reset_sandbox_provider()

    assert commands == ["download", "retry", "list"]
    result, card = [message for message in refused["messages"] if isinstance(message, ToolMessage)]
    assert (result.content, card.id) == ("download output", "sandbox-network:req-1")
    # One approval, applied once, in the run it was given to.
    assert provider.decisions == [("existing", "req-1", "allow_temporary")]

    # The history holds each run's raw result, and the card only beside its own.
    assert await _tool_results(store, "run-1") == [(result.id, "download output"), (card.id, card.content)]
    assert [content for _id, content in await _tool_results(store, "run-2")] == ["retry output"]
    assert [content for _id, content in await _tool_results(store, "run-3")] == ["list output"]

    # The model reads each call with its own answer: the stopped one with none.
    pairs = [(before.tool_calls[0]["args"]["command"], after) for before, after in zip(model.requests[-1], model.requests[-1][1:]) if isinstance(before, AIMessage) and before.tool_calls]
    assert [command for command, _answer in pairs] == ["stopped", "download", "retry", "list"]
    assert pairs[0][1].content == _INTERRUPTED and pairs[0][1].status == "error"
    envelope, _separator, notice = pairs[1][1].content.partition("\n\n")
    assert json.loads(envelope)["content"] == "download output" and notice == card.content
    assert [json.loads(answer.content)["content"] for _command, answer in pairs[2:]] == ["retry output", "list output"]


@pytest.mark.anyio
async def test_a_stopped_call_is_not_answered_by_an_earlier_card_with_its_id() -> None:
    """After an approval, the repeated command is stopped too: the old card must not answer it."""
    provider = _NetworkPolicyProvider()
    provider.events = [{"request_id": "req-1", "host": "example.com", "port": 443, "method": "CONNECT"}]
    store = MemoryRunEventStore()

    @tool("bash")
    def bash(command: str) -> str:
        """Run a command."""
        return f"{command} output"

    model = _RecordingModel(responses=[_call("download"), AIMessage(content="It was stopped.")], requests=[])
    agent = create_agent(model, [bash], middleware=[SandboxMiddleware(), DanglingToolCallMiddleware(), ToolErrorHandlingMiddleware()], checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "thread"}}
    journal = RunJournal("run-2", "thread", store, flush_threshold=100)
    set_sandbox_provider(provider)
    try:
        await agent.ainvoke({"messages": [HumanMessage("download")], "sandbox": {"sandbox_id": "existing"}}, config, context={"thread_id": "thread"})
        await agent.ainvoke({"messages": [_approval("req-1"), _call("retry"), HumanMessage("what happened?")]}, {**config, "callbacks": [journal]}, context={"thread_id": "thread"})
    finally:
        reset_sandbox_provider()
    await journal.flush()

    answers = [message for message in model.requests[-1] if isinstance(message, ToolMessage)]
    assert len(answers) == 2
    assert "download output" in answers[0].content
    assert answers[1].content == _INTERRUPTED
    assert await _tool_results(store, "run-2") == []


class _SteeredModel(FakeToolCallingModel):
    """Accept a steer while the second run's first response is being written."""

    steer: Any = None

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        steer, self.steer = self.steer, None
        if steer is not None:
            await steer()
        return self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


class _ShortCircuit(AgentMiddleware):
    """Answer calls without running them, as a guard does, so no tool callback fires."""

    async def awrap_tool_call(self, request, handler):
        return ToolMessage(content=f"{request.tool_call['args']['command']} refused", tool_call_id="call_0", name="bash", id=f"result-{request.tool_call['args']['command']}")


@pytest.mark.anyio
async def test_a_call_discarded_by_a_steer_does_not_record_an_earlier_runs_result() -> None:
    """The discarded call's id also belongs to an earlier run, whose result is already in its own history."""

    @tool("bash")
    def bash(command: str) -> str:
        """Run a command."""
        raise AssertionError("no call may run")

    store = MemoryRunEventStore()
    runs = MemoryRunStore()
    await runs.put("run-2", thread_id="thread", user_id="owner", status="running", owner_worker_id="worker")
    inputs = RunInputs(runs, "run-2", "owner", "worker")
    saver = InMemorySaver()
    model = _SteeredModel(responses=[_call("earlier"), AIMessage(content="Refused."), _call("discarded"), AIMessage(content="Changed course.")])
    middleware = [RunInputAdmissionMiddleware(), RunInputReplanMiddleware(), DanglingToolCallMiddleware(), _ShortCircuit(), RunInputMiddleware()]
    agent = create_agent(model, [bash], middleware=middleware, state_schema=ThreadState, context_schema=dict, checkpointer=saver)

    async def run(run_id: str, context: dict, journal: RunJournal) -> dict:
        config = {"configurable": {"thread_id": "thread"}, "callbacks": [journal]}
        state = await agent.ainvoke({"messages": [HumanMessage(run_id)]}, config, context={"thread_id": "thread", "run_id": run_id, **context})
        await journal.flush()
        return state

    await run("run-1", {}, RunJournal("run-1", "thread", store, flush_threshold=100))
    journal = RunJournal("run-2", "thread", store, flush_threshold=100)
    control = RunInputControl(inputs, agent_runs=None, thread_id="thread", checkpointer=saver, on_replan=journal.record_steered_response)
    model.steer = lambda: inputs.submit("update", "Do something else", "steer")
    try:
        state = await run("run-2", {INPUT_CONTEXT_KEY: control}, journal)
    finally:
        await control.close()

    assert state["messages"][-1].content == "Changed course."
    assert [message.id for message in state["messages"] if isinstance(message, ToolMessage)] == ["result-earlier"]
    assert await _tool_results(store, "run-1") == [("result-earlier", "earlier refused")]
    assert await _tool_results(store, "run-2") == []


@pytest.mark.anyio
async def test_a_result_is_recorded_after_a_steer_when_the_next_plan_reuses_the_id() -> None:
    store = MemoryRunEventStore()
    journal = RunJournal("run-2", "thread", store, flush_threshold=100)
    earlier = [_call("earlier"), ToolMessage(id="result-earlier", content="old", tool_call_id="call_0", name="bash"), HumanMessage("next")]
    planned, current = _call("discarded"), _call("current")
    replanned = AIMessage(id=planned.id, content="New input arrived.")
    result = ToolMessage(id="result-current", content="new", tool_call_id="call_0", name="bash")
    requests = [earlier, [*earlier, replanned], [*earlier, replanned, current, result]]

    for request, reply in zip(requests, (planned, current, AIMessage(content="done"))):
        run_id = uuid4()
        journal.on_chat_model_start({}, [request], run_id=run_id)
        journal.on_llm_end(LLMResult(generations=[[ChatGeneration(message=reply)]]), run_id=run_id)
        if reply is planned:
            journal.record_steered_response(replanned)
    journal.on_chain_end({"messages": requests[-1]}, run_id=uuid4())
    await journal.flush()

    assert await _tool_results(store, "run-2") == [("result-current", "new")]
