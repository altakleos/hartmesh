"""A synth searches its memory while it answers, in a chat and in a task: what is there and what each reader may know of it."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from _storage_spaces_test_support import ALICE, BOB
from langchain_core.messages import HumanMessage, ToolMessage
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_memory_lookups_in_a_run import ANSWER, Scripted, call, given, jot, step
from test_person_memory_names import DEFAULT, INVENTED
from test_synth_memory_names import GLAZE, MEM0, _deleted, _left, _memory_off, _no_access, _paused
from test_synth_memory_names import pottery as pottery
from test_synth_memory_origin import LATE, LONG_AGO, OPEN, fill, learn, statements

from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.agent_instances.runtime import InstanceSandboxProvider, execution_scope
from deerflow.agent_instances.work_execution import WorkAttempt
from deerflow.agents.lead_agent import agent as lead
from deerflow.agents.memory.lookups import RUN_LOOKUPS_CONTEXT_KEY, RunLookups
from deerflow.agents.memory.manager import memory_execution_scope
from deerflow.agents.memory.tools import look_up_tool
from deerflow.config import app_config
from deerflow.config.app_config import AppConfig

pytestmark = pytest.mark.asyncio
UNREADABLE = {"error": "The memory could not be read."}


class Offered(Scripted):
    names: list = []

    def bind_tools(self, tools, **kwargs):
        self.names.append({one.name for one in tools})
        return self


async def answers(pottery, monkeypatch, *questions, actor=BOB, task=False, **context):
    """A run of the synth's own agent that asks its memory all this at once; gives the model, with what it was sent."""
    models = [{"name": "scripted", "use": "langchain_openai:ChatOpenAI", "model": "scripted", "api_key": "k"}]
    config = AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "models": models, "memory": app_config.get_app_config().memory.model_dump()})
    model = Offered(steps=[step("", *(call(call_id=f"call-{number}", query=question) for number, question in enumerate(questions))), ANSWER], names=[])
    monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **_: [jot])
    monkeypatch.setattr(lead, "create_chat_model", lambda **_: model)
    monkeypatch.setattr(lead, "build_tracing_callbacks", lambda: [])
    runtime = await pottery.run(actor)
    execution = runtime.context[AGENT_EXECUTION_CONTEXT_KEY]
    if task:
        execution = replace(execution, work=WorkAttempt(AsyncMock(**{"context.return_value": {"objective": "Fire the pots"}}), "work", "attempt"))
    pottery.executions.append(execution)
    context = {**runtime.context, "run_id": "run-1", AGENT_EXECUTION_CONTEXT_KEY: execution, RUN_LOOKUPS_CONTEXT_KEY: RunLookups(shown=False), **context}
    config_of_run = {"configurable": {"thread_id": context["thread_id"]}, "context": context}
    with execution_scope(execution) as environment, memory_execution_scope(execution):
        environment.provider = InstanceSandboxProvider(execution, MagicMock(id="native"))
        graph = await asyncio.to_thread(lead._make_lead_agent, config_of_run, app_config=config)
        state = await graph.ainvoke({"messages": [HumanMessage("Good morning")]}, {"configurable": config_of_run["configurable"]}, context=context)
    return model, state


def found(model):
    return [json.loads(message.content) for message in model.sent[1] if isinstance(message, ToolMessage)]


@pytest.mark.parametrize("task", [False, True], ids=["chat", "task"])
async def test_a_synth_finds_what_it_was_told_in_another_conversation(pottery, monkeypatch, task):
    await pottery.use(DEFAULT, max_injection_tokens=100)
    await fill(pottery, 30, used_at=datetime.now(UTC) + timedelta(days=1))  # So the others stand first.
    await learn(pottery, OPEN)
    model, state = await answers(pottery, monkeypatch, "when is the kiln lit", "zeppelin", task=task)
    assert "memory_search" in model.names[0] and not {"memory_get", "memory_add"} & model.names[0]
    assert OPEN not in given(model.sent[0]) and "can lack things, or be older" in model.sent[0][0].text
    [kiln, nothing] = found(model)
    assert kiln["results"][0]["text"] == OPEN and set(kiln["results"][0]) <= {"text", "date"}
    assert nothing["results"] == [] and "Nothing found" in nothing["note"]
    assert [message.content for message in state["messages"] if isinstance(message, ToolMessage)] == ["", ""]


async def test_a_service_finds_it_too_if_it_searches_several_memories(pottery, monkeypatch):
    await pottery.use(MEM0)
    await pottery.tell(GLAZE)
    model, _state = await answers(pottery, monkeypatch, GLAZE)
    [glaze] = found(model)
    assert GLAZE in glaze["results"][0]["text"] and not {"id", "from"} & set(glaze["results"][0])
    pottery.standin.down = True
    model, _state = await answers(pottery, monkeypatch, GLAZE)
    assert found(model) == [UNREADABLE]

    await pottery.use(INVENTED)
    model, _state = await answers(pottery, monkeypatch)
    assert "memory_search" not in model.names[0]


async def test_what_has_run_out_or_is_somebody_elses_is_not_found(pottery, monkeypatch):
    await pottery.use(DEFAULT)
    other = await create(pottery.agents, name="Wheel", shared_with=BOB)
    await learn(pottery, LATE, synth=other)
    await learn(pottery, OPEN)
    await fill(pottery, 1, text="The kiln is lit for Easter", expires_at=LONG_AGO)
    model, _state = await answers(pottery, monkeypatch, "kiln lit")
    assert [result["text"] for result in found(model)[0]["results"]] == [OPEN]


@pytest.mark.parametrize("policy", [{}, {"failure_policy": {"read": "fail_closed"}}], ids=["goes on", "ends"])
@pytest.mark.parametrize("change", [_no_access, _left, _paused, _deleted, _memory_off])
async def test_whoever_may_no_longer_use_the_memory_finds_nothing_in_a_run_that_goes_on(pottery, change, policy):
    await pottery.use(DEFAULT, **policy)
    await learn(pottery, OPEN)
    runtime = await pottery.run(BOB)
    ask = SimpleNamespace(context=runtime.context, state={"messages": []}, tool_call_id="call-1")
    assert OPEN in json.dumps(await pottery.tool(ask, look_up_tool, "kiln"))
    await change(pottery, runtime)
    assert await pottery.tool(ask, look_up_tool, "kiln") == UNREADABLE


async def test_the_owner_of_a_synth_without_memory_has_no_search_for_it(pottery, monkeypatch):
    await pottery.use(DEFAULT)
    monkeypatch.setattr("deerflow.agent_instances.memory.execution_memory_enabled", lambda *_: False)
    model, _state = await answers(pottery, monkeypatch, actor=ALICE)
    assert "memory_search" not in model.names[0]


async def test_a_search_is_admitted_once_and_reads_the_items_once(pottery, monkeypatch):
    await pottery.use(DEFAULT)
    await fill(pottery, 100)
    runtime = await pottery.run(BOB)
    ask = SimpleNamespace(context=runtime.context, state={"messages": []}, tool_call_id="call-1")
    await pottery.tool(ask, look_up_tool, "jar")
    async with statements(pottery) as said:
        assert len((await pottery.tool(ask, look_up_tool, "jar 7"))["results"]) == 10
    # Words that are not stored yet are stored behind it, which reads id and text only.
    assert len([statement for statement in said if "memory_items.confidence" in statement]) == 1
