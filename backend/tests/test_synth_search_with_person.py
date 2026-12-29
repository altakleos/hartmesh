"""A synth can look up what it remembers with one person while they are alone."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from _storage_spaces_test_support import ALICE
from langchain.agents import create_agent
from langchain_core.messages import ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from test_agent_instances import instances as instances
from test_memory_lookups_in_a_run import ANSWER, Scripted, call, step
from test_person_memory_in_a_run import CLAY, WITHOUT_VAT, both_know_something
from test_person_memory_names import DEFAULT, MEM0
from test_person_memory_with_synth import _joined
from test_person_memory_with_synth import pottery as pottery
from test_synth_memory_names import _memory_off
from test_synth_memory_origin import statements

from deerflow.agents.memory.lookups import RUN_LOOKUPS_CONTEXT_KEY, RunLookups
from deerflow.agents.memory.manager import memory_execution_scope
from deerflow.agents.memory.tools import look_up_tool, memory_search_tool
from deerflow.agents.middlewares.memory_lookup_middleware import MemoryLookupMiddleware
from deerflow.agents.thread_state import ThreadState
from deerflow.utils.messages import REPLIES_DO_NOT_TEACH_CHANNEL

pytestmark = pytest.mark.asyncio
each = pytest.mark.parametrize("kind", [DEFAULT, MEM0])


def asking(pottery, runtime):
    return SimpleNamespace(context=runtime.context, state={"messages": pottery.turn("Hello", "bob")}, tool_call_id="one")


async def search(runtime, query):
    """Issue a sealed question and read only the result restored for this call."""
    lookups = RunLookups(shown=False)
    lookups.know([look_up_tool])
    number = "lookup"
    saved = lookups.take(step("", call(call_id=number, query=query)))
    tool = SimpleNamespace(context={**runtime.context, RUN_LOOKUPS_CONTEXT_KEY: lookups}, state={"messages": [*runtime.state["messages"], saved]}, tool_call_id=number)
    result = await asyncio.to_thread(look_up_tool.func, tool, saved.tool_calls[0]["args"]["query"])
    if isinstance(result, Command):
        [result] = result.update["messages"]
    return json.loads(lookups.restore([saved, result])[-1].content)


async def test_a_call_without_a_private_result_channel_gets_only_the_synths_own(pottery):
    await both_know_something(pottery, DEFAULT)
    runtime = asking(pottery, await pottery.run())
    assert WITHOUT_VAT not in str(await pottery.tool(runtime, look_up_tool, "VAT"))
    assert CLAY in str(await pottery.tool(runtime, look_up_tool, "clay"))


@each
async def test_every_search_checks_whether_the_person_is_still_alone(pottery, kind):
    await both_know_something(pottery, kind)
    runtime = asking(pottery, await pottery.run())
    result = await search(runtime, "VAT")
    [item] = result["results"]
    assert item["from"] == "working with Bob alone" and WITHOUT_VAT in item["text"]
    assert set(item) <= {"text", "date", "from"}
    both = (await search(runtime, "clay VAT"))["results"]
    assert {hit["from"] for hit in both} == {"this synth", "working with Bob alone"}
    assert WITHOUT_VAT not in str(await search(asking(pottery, await pottery.run(ALICE)), "VAT"))
    assert WITHOUT_VAT not in str(await pottery.tool(runtime, memory_search_tool, "VAT"))
    assert CLAY in str(await search(runtime, "clay"))
    await _joined(pottery, runtime.context["thread_id"])
    assert await search(runtime, "VAT") == {"results": [], "note": "Nothing found for these words."}
    assert CLAY in str(await search(runtime, "clay"))
    await _memory_off(pottery, runtime)
    assert await search(runtime, "VAT") == {"error": "The memory could not be read."}


@each
@pytest.mark.parametrize("personal", [False, True])
async def test_parallel_lookups_mark_only_when_the_persons_fact_was_given_before_the_reply(pottery, kind, personal):
    await both_know_something(pottery, kind)
    runtime = await pottery.run()
    query = "VAT" if personal else "clay"
    model = Scripted(steps=[step("", call(call_id="first", query=query), call(call_id="second", query=query)), ANSWER])
    runtime.context[RUN_LOOKUPS_CONTEXT_KEY] = RunLookups(shown=False)
    graph = create_agent(model, tools=[look_up_tool], middleware=[MemoryLookupMiddleware()], context_schema=dict, state_schema=ThreadState, checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": runtime.context["thread_id"]}}
    with memory_execution_scope(pottery.executions[-1]):
        await graph.ainvoke({"messages": pottery.turn("Hello", "bob")[:1]}, config, context=runtime.context)
    [before] = [s.values async for s in graph.aget_state_history(config) if s.values.get("messages") and isinstance(s.values["messages"][-1], ToolMessage)]
    assert bool(before.get(REPLIES_DO_NOT_TEACH_CHANNEL)) is personal
    assert WITHOUT_VAT not in str(before)
    results = [json.loads(m.content) for m in model.sent[1] if isinstance(m, ToolMessage)]
    assert len(results) == 2 and all((WITHOUT_VAT if personal else CLAY) in str(r) for r in results)


async def test_an_item_removed_during_ranking_is_absent_at_the_next_search(pottery, monkeypatch):
    from deerflow.agent_instances.memory import SqlMemoryStorage

    await both_know_something(pottery, DEFAULT)
    runtime = asking(pottery, await pottery.run())
    loop, found = asyncio.get_running_loop(), SqlMemoryStorage.found

    def removed(storage, rows):
        asyncio.run_coroutine_threadsafe(pottery.clear_with(), loop).result(timeout=10)
        return found(storage, rows)

    with monkeypatch.context() as patch:
        patch.setattr(SqlMemoryStorage, "found", removed)
        assert WITHOUT_VAT in str(await search(runtime, "VAT"))
    assert WITHOUT_VAT not in str(await search(runtime, "VAT"))


@pytest.mark.parametrize("broken", [False, True])
async def test_an_unreadable_fact_in_one_memory_leaves_the_other_results(pottery, monkeypatch, broken):
    from deerflow.agent_instances.memory import SqlMemoryStorage

    await both_know_something(pottery, DEFAULT)
    runtime = asking(pottery, await pottery.run())
    found = SqlMemoryStorage.found

    def damaged(storage, rows):
        if bool(rows[0].user_id) == broken:
            raise ValueError("bad details")
        return found(storage, rows)

    monkeypatch.setattr(SqlMemoryStorage, "found", damaged)
    result = await search(runtime, "clay VAT")
    assert result["note"] == "One memory could not be read."
    assert [hit["text"] for hit in result["results"]] == [CLAY if broken else WITHOUT_VAT]


async def test_one_more_question_for_access_and_one_read_for_both_memories(pottery, monkeypatch):
    from deerflow.agents.memory import reach

    await both_know_something(pottery, DEFAULT)
    runtime = asking(pottery, await pottery.run())
    await search(runtime, "absent")
    with monkeypatch.context() as patch:
        patch.setattr(reach, "may_have_persons", lambda _: False)
        async with statements(pottery) as own:
            await search(runtime, "absent")
    async with statements(pottery) as both:
        result = await search(runtime, "absent")
    assert "Nothing found" in result["note"]
    assert len(both) == len(own) + 1
    assert sum("memory_items.confidence" in statement for statement in both) == 1
