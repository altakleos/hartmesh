"""Which storage port receives the synth's learning instructions."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from _storage_spaces_test_support import ALICE, BOB
from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_person_memory_in_a_run import DEFAULT, WITHOUT_VAT, both_know_something
from test_person_memory_with_synth import pottery as pottery
from test_synth_learns_once import Synth, said

from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.agents.memory.lookups import RUN_LOOKUPS_CONTEXT_KEY, RunLookups
from deerflow.agents.memory.manager import memory_execution_scope
from deerflow.agents.middlewares.dynamic_context_middleware import DynamicContextMiddleware
from deerflow.agents.middlewares.memory_lookup_middleware import MemoryLookupMiddleware
from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
from deerflow.agents.thread_state import ThreadState
from deerflow.config import app_config


class Recorder:
    def __init__(self):
        self.calls = []

    def invoke(self, messages, **kwargs):
        self.calls.append(messages)
        proposal = dict(content="Stock counts happen on Thursdays.", scope="project", category="context", confidence=0.95, durability="durable", authority="descriptive")
        proposal["from"] = [1]
        return AIMessage(content=json.dumps({"newFacts": [proposal]}))


@pytest.mark.asyncio
@pytest.mark.parametrize("shared", [True, False])
async def test_only_the_work_memory_of_a_run_learns_a_standing_practice(instances, tmp_path, monkeypatch, shared):
    bot = await Synth.start(instances, tmp_path, monkeypatch)
    if not shared:
        bot.agent = await create(bot.agents, name="Clerk", sharing="private")
    model = bot.base._llm = Recorder()
    thread = await bot.chat()
    manager = await bot.hand_over(thread, said("Stock counts happen on Thursdays.", 1))
    execution = bot.executions[-1]
    await bot.save(manager)
    assert len(model.calls) == 1
    assert len(await bot.facts()) == 1
    assert manager._updater.synth_memory_update
    assert bot.base.with_storage(bot.base._storage, synth=True)._updater.synth_memory_update is None
    reader = BOB if shared else ALICE
    runtime = await bot.turn(await bot.chat(reader), reader)
    other = await asyncio.to_thread(bot.memory.manager, runtime.context[AGENT_EXECUTION_CONTEXT_KEY], bot.base)
    context = await asyncio.to_thread(other.get_context, agent_name=execution.definition.config["name"].lower(), user_id=reader.subject_id)
    assert "Stock counts happen on Thursdays." in str(context)


@pytest.mark.asyncio
@pytest.mark.parametrize("replacement", [None, "  {rules}\nUse the brief.\n "])
async def test_a_private_answer_does_not_teach_the_shared_memory(pottery, monkeypatch, tmp_path, replacement):
    await both_know_something(pottery, DEFAULT)
    root = tmp_path / "catalog"
    folder = root / "prompts"
    folder.mkdir(parents=True)
    if replacement:
        (folder / "prompts.json").write_text(json.dumps(dict(format=1, synth_memory_update=replacement)), encoding="utf-8")
    config = app_config.get_app_config().model_copy(update={"product_pack": SimpleNamespace(path=root)})
    monkeypatch.setattr(app_config, "peek_loaded_app_config", lambda **kw: config)
    runtime = await pottery.run()
    runtime.context[RUN_LOOKUPS_CONTEXT_KEY] = RunLookups(shown=False)
    execution = pottery.executions[-1]
    model = pottery.backend()._llm = Recorder()
    personal = await pottery.bound(runtime)
    assert personal._updater.synth_memory_update is None
    asked = []

    class Echo(BaseChatModel):
        @property
        def _llm_type(self):
            return "echo"

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            asked.append(messages)
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="I see: " + WITHOUT_VAT))])

    graph = create_agent(Echo(), tools=[], middleware=[DynamicContextMiddleware("analyst", app_config=config), MemoryLookupMiddleware(), MemoryMiddleware(agent_name="analyst")], context_schema=dict, state_schema=ThreadState)
    question = pottery.turn("Stock counts happen on Thursdays.", "bob")[0]
    with memory_execution_scope(execution):
        state = await graph.ainvoke({"messages": [question]}, {"configurable": {"thread_id": execution.thread_id}}, context=runtime.context)
    assert WITHOUT_VAT in str(asked[-1]) and WITHOUT_VAT in state["messages"][-1].content
    own = await asyncio.to_thread(pottery.agents.memory_service.manager, execution, pottery.backend())
    await asyncio.to_thread(own.shutdown_flush, 10)
    [messages] = model.calls
    assert question.content in messages[-1].content
    assert WITHOUT_VAT not in str(messages) and "I see:" not in str(messages)
    if replacement:
        assert messages[0].content.startswith(replacement)
    assert await pottery.has() == {WITHOUT_VAT}
