"""A run's input can replace a saved answer by its id: what its reader was not given stays as stored."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from deerflow.runtime import RunManager
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.utils.thinking import SHOWN_THINKING_KEY, THINKING_GONE_KEY, without_thinking

STORED = without_thinking(AIMessage(content="answer", id="a1", additional_kwargs={"reasoning_content": "wombat"}), shown=True)
BACK = {"type": "ai", "id": "a1", "content": "answer", "additional_kwargs": {"reasoning_content": "wombat"}}


@pytest.fixture(autouse=True)
def _app_config():
    from test_gateway_services import _RUN_MODEL

    from deerflow.config.app_config import AppConfig, reset_app_config, set_app_config

    set_app_config(AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "models": [_RUN_MODEL]}))
    yield
    reset_app_config()


async def _run_input(monkeypatch, messages, stored=None) -> tuple[list, AsyncMock]:
    from test_gateway_services import _make_start_run_request

    from app.gateway import services
    from app.gateway.run_models import RunCreateRequest

    read = AsyncMock(return_value=SimpleNamespace(values={"messages": [HumanMessage(content="question", id="h1"), stored or STORED]}))

    async def accessor(_request, **_kwargs):
        return SimpleNamespace(aget=read), {}

    start = AsyncMock()
    monkeypatch.setattr(services, "build_thread_checkpoint_state_accessor", accessor)
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *a, **kw: object())
    monkeypatch.setattr(services, "run_agent", start)
    request = _make_start_run_request(RunManager(store=MemoryRunStore()), auth_source="session")
    record = await services.start_run(RunCreateRequest(input=None if messages is None else {"messages": messages}), "thread-1", request)
    if record.task:
        await record.task
    graph_input = start.call_args.kwargs["graph_input"]
    return graph_input and graph_input["messages"], read


@pytest.mark.asyncio
async def test_a_run_cannot_bring_removed_thinking_back(monkeypatch) -> None:
    given, _ = await _run_input(monkeypatch, [BACK, {"type": "human", "content": "And?"}])
    kept = given[0].additional_kwargs
    assert (kept.get(THINKING_GONE_KEY), kept.get(SHOWN_THINKING_KEY), "reasoning_content" in kept) == (True, "wombat", False)
    assert given[1].content == "And?"


@pytest.mark.asyncio
async def test_a_lookup_in_memory_stays_marked(monkeypatch) -> None:
    from deerflow.agents.memory.lookups import LOOKUPS_KEY

    call = {"name": "memory_search", "args": {"query": "0"}, "id": "c1", "type": "tool_call"}
    monkeypatch.setitem(globals(), "STORED", AIMessage(content="", id="a1", tool_calls=[call], additional_kwargs={LOOKUPS_KEY: ["c1"]}))
    given, _ = await _run_input(monkeypatch, [{"type": "ai", "id": "a1", "content": "", "tool_calls": [call], "additional_kwargs": {LOOKUPS_KEY: ["c9"]}}, {"type": "human", "content": "And?"}])
    assert given[0].additional_kwargs[LOOKUPS_KEY] == ["c1"]


@pytest.mark.asyncio
async def test_an_ordinary_run_reads_nothing_for_it(monkeypatch) -> None:
    _, read = await _run_input(monkeypatch, [{"type": "human", "content": "And?"}, {"type": "ai", "content": "Earlier."}])
    read.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_message_with_an_id_reads_once_for_its_sender_and_not_again_for_this(monkeypatch) -> None:
    _, read = await _run_input(monkeypatch, [{"type": "human", "id": "h2", "content": "And?"}, BACK])
    read.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_run_without_new_messages_starts(monkeypatch) -> None:
    given, _ = await _run_input(monkeypatch, None)
    assert given is None


@pytest.mark.asyncio
async def test_a_run_keeps_the_address_digest_of_a_call_written_back(monkeypatch) -> None:
    signed = {"id": "c1", "index": 0, "service": "0123456789abcdef", "thought_signature": "SIG"}
    call = {"name": "lookup", "args": {}, "id": "c1", "type": "tool_call"}
    stored = AIMessage(content="", id="a2", tool_calls=[call], additional_kwargs={"tool_calls": [signed]})
    back = {"type": "ai", "id": "a2", "content": "", "tool_calls": [call], "additional_kwargs": {"tool_calls": [{"id": "c1", "index": 0, "thought_signature": "SIG"}]}}
    given, _ = await _run_input(monkeypatch, [back], stored=stored)
    assert given[0].additional_kwargs["tool_calls"] == [signed]
