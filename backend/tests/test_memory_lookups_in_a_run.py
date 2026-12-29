"""What a run looks up in its memory is found nowhere but in the requests of that run.

Real runs: the worker, the lead agent with all its middlewares, the memory with its files,
and the stores of a Gateway on SQLite. The model alone is scripted. It repeats the question
and what it found in its thinking, as models do.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import tool
from pydantic import Field

from deerflow.agents.memory.lookups import LOOKUPS_KEY, RunLookups
from deerflow.runtime import RunManager
from deerflow.runtime.runs import worker
from deerflow.runtime.runs.schemas import RunStatus
from deerflow.runtime.stream_bridge import MemoryStreamBridge

THREAD = "thread-lookups"
#: In the question and in the memory only; the live pieces cut the first in two.
ASKED, FOUND = "zanthoxylumine", "quilmebrookish"
PIECES = ("zanthoxy", "xylumine")
THOUGHT = re.compile(r"\[\[.*?\]\]", re.DOTALL)


def call(name="memory_search", call_id="call-1", **args) -> dict:
    return {"type": "tool_call", "name": name, "args": args or {"query": f"pepper {ASKED}"}, "id": call_id}


def step(text="", *calls, thinking="") -> AIMessage:
    return AIMessage(text, tool_calls=list(calls), additional_kwargs={"reasoning_content": thinking} if thinking else {})


LOOK = step("Let me look.", call(), thinking=f"[[I should look for {ASKED}.]]")
USE = step("", call("jot", "call-2", text="pepper"), thinking=f"[[{FOUND} is what {ASKED} is about.]]")
ANSWER = step("The pepper is in stock.", thinking=f"[[So {FOUND} it is.]]")


@tool
def jot(text: str) -> str:
    """Note a text."""
    return f"noted {text}"


class Scripted(BaseChatModel):
    steps: list[Any]
    sent: list[Any] = Field(default_factory=list)
    #: Told of each moment of a step: ``(step, moment)``.
    at: Callable[[int, str], Any] = lambda number, moment: None

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self

    def _next(self, messages) -> tuple[int, AIMessage]:
        self.sent.append(list(messages))
        number = len(self.sent) - 1
        return number, self.steps[min(number, len(self.steps) - 1)]

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=self._next(messages)[1].model_copy(deep=True))])

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        number, answer = self._next(messages)
        for moment, piece in [("asked", None), *pieces_of(answer, f"answer-{number}"), ("ended", None)]:
            await asyncio.sleep(0)
            waited = self.at(number, moment)
            if waited is not None:
                await waited
            if piece is not None:
                chunk = ChatGenerationChunk(message=piece)
                if run_manager is not None:
                    await run_manager.on_llm_new_token(piece.content if isinstance(piece.content, str) else "", chunk=chunk)
                yield chunk


def pieces_of(answer: AIMessage, identity: str):
    if thinking := answer.additional_kwargs.get("reasoning_content"):
        yield "thinking", AIMessageChunk("", id=identity, additional_kwargs={"reasoning_content": thinking})
    if answer.content:
        yield "text", AIMessageChunk(answer.content, id=identity)
    for index, one in enumerate(answer.tool_calls):
        yield "name", AIMessageChunk("", id=identity, tool_call_chunks=[{"name": one["name"], "args": "", "id": one["id"], "index": index}])
        said = json.dumps(one["args"])
        half = said.index(ASKED) + 7 if ASKED in said else len(said) // 2
        for part in (said[:half], said[half:]):
            yield "arguments", AIMessageChunk("", id=identity, tool_call_chunks=[{"name": None, "args": part, "id": None, "index": index}])


class Bridge(MemoryStreamBridge):
    def __init__(self) -> None:
        super().__init__()
        self.published: list[tuple[str, Any]] = []

    async def publish(self, run_id, event, data):
        self.published.append((event, data))
        await super().publish(run_id, event, data)


class Place:
    """A Gateway's stores in one folder, and runs in it."""

    def __init__(self, folder, monkeypatch, caplog) -> None:
        self.folder, self.monkeypatch, self.caplog = folder, monkeypatch, caplog
        self.bridge = Bridge()
        self.memory = {path for path in folder.rglob("*") if path.is_file() and FOUND.encode() in path.read_bytes()}

    async def __aenter__(self):
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

        from deerflow.persistence.engine import get_session_factory, init_engine
        from deerflow.runtime.events.store.db import DbRunEventStore

        data = self.folder / "data"
        data.mkdir()
        await init_engine("sqlite", url=f"sqlite+aiosqlite:///{data}/app.db", sqlite_dir=str(data))
        self._saver = AsyncSqliteSaver.from_conn_string(str(data / "checkpoints.db"))
        self.saver = await self._saver.__aenter__()
        self.events = DbRunEventStore(get_session_factory())
        return self

    async def __aexit__(self, *_):
        from deerflow.persistence.engine import close_engine

        await self._saver.__aexit__(None, None, None)
        await close_engine()

    async def run(self, model: Scripted, text="How is the pepper?", *, tools=(jot,), shown=False, modes=("values", "messages-tuple", "custom"), thread=THREAD):
        from deerflow.agents.lead_agent import agent as lead_agent_module
        from deerflow.config.app_config import get_app_config

        self.monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **_: list(tools))
        self.monkeypatch.setattr(lead_agent_module, "create_chat_model", lambda **_: model)
        # A run of a synth differs for this in nothing but that nobody is shown its thinking.
        self.monkeypatch.setattr(worker, "RunLookups", lambda **_: RunLookups(shown=shown))
        self.manager = RunManager()
        self.record = record = await self.manager.create(thread)
        await asyncio.wait_for(
            worker.run_agent(
                self.bridge,
                self.manager,
                record,
                ctx=worker.RunContext(checkpointer=self.saver, event_store=self.events, app_config=get_app_config()),
                agent_factory=lambda config: lead_agent_module._make_lead_agent(config, app_config=get_app_config()),
                graph_input={"messages": [HumanMessage(text)]},
                config={"configurable": {"thread_id": thread, "model_name": "scripted"}},
                stream_modes=list(modes),
                stream_subgraphs=False,
            ),
            60,
        )
        return record

    # ── Everywhere ───────────────────────────────────────────────────────

    def written(self) -> dict[str, str]:
        """All that a process killed now leaves behind, and what it has sent and logged."""
        found = {}
        for path in self.folder.rglob("*"):
            if path.is_file():
                text = path.read_bytes().decode("utf-8", "replace")
                # The memory has what was found in it, and only that.
                memory = path in self.memory or path.name.startswith("memory-fts5.")
                found[str(path.relative_to(self.folder))] = text.replace(FOUND, "") if memory else text
        found["sent"] = repr(self.bridge.published)
        found["buffer"] = repr([getattr(stream, "events", stream) for stream in self.bridge._streams.values()])
        found["log"] = "\n".join(record.getMessage() + str(record.exc_text or "") + repr(record.exc_info) for record in self.caplog.records)
        return found

    def leaks(self, *, thinking=False) -> list[str]:
        """Where a word is; with *thinking*, outside the thinking a person's own chat shows."""
        words = (ASKED, FOUND, *PIECES)
        places = self.written()
        if thinking:
            places = {place: THOUGHT.sub("", text) for place, text in places.items()}
        return [f"{word} in {place}: ...{text[max(0, text.index(word) - 300) : text.index(word) + 40]}" for place, text in places.items() for word in words if word in text]

    async def state(self, thread=THREAD) -> list:
        return (await self.saver.aget_tuple({"configurable": {"thread_id": thread}})).checkpoint["channel_values"]["messages"]

    async def checkpoints(self) -> str:
        return repr([one async for one in self.saver.alist(None)])

    async def stored(self) -> str:
        return repr(await self.events.list_events(THREAD, self.record.run_id))


@pytest.fixture
def place(tmp_path, monkeypatch, caplog):
    from deerflow.agents.lead_agent import agent as lead_agent_module
    from deerflow.agents.memory.manager import get_memory_manager, reset_memory_manager
    from deerflow.config.app_config import get_app_config, reset_app_config
    from deerflow.config.extensions_config import reset_extensions_config

    caplog.set_level(logging.DEBUG)
    for name in ("aiosqlite", "sqlalchemy"):  # They log each statement with its values at this level.
        logging.getLogger(name).setLevel(logging.WARNING)
    folder = tmp_path / "gateway"
    folder.mkdir()
    (folder / "extensions_config.json").write_text('{"mcpServers": {}, "skills": {}}', encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_HOME", str(folder / "home"))
    monkeypatch.setenv("DEER_FLOW_CONFIG_PATH", str(folder / "config.yaml"))
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(folder / "extensions_config.json"))
    monkeypatch.setattr(lead_agent_module, "build_tracing_callbacks", lambda: [])

    def configure(**more):
        document = {
            "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
            "summarization": {"enabled": False},
            "title": {"enabled": False},
            "memory": {"enabled": True, "mode": "tool", "backend_config": {"retrieval_relevance_enabled": True}},
            "models": [{"name": "scripted", "use": "langchain_openai:ChatOpenAI", "model": "scripted", "api_key": "k", "supports_thinking": True}],
            **more,
        }
        (folder / "config.yaml").write_text(yaml.safe_dump(document), encoding="utf-8")
        reset_app_config()
        reset_extensions_config()
        reset_memory_manager()
        return get_app_config()

    configure()
    get_memory_manager().create_fact(f"The pepper comes from {FOUND}.", user_id="test-user-autouse")
    made = Place(folder, monkeypatch, caplog)
    made.configure = configure
    yield made
    reset_app_config()
    reset_extensions_config()
    reset_memory_manager()


def given(messages) -> str:
    """What a request holds after its instructions."""
    return repr([message for message in messages if not isinstance(message, SystemMessage)])


@pytest.mark.asyncio
@pytest.mark.parametrize("reader", ["nobody", "a person"])
async def test_question_and_result_are_nowhere_whenever_the_run_is_killed(place, reader):
    seen: list[tuple[int, str]] = []
    leaks: list[str] = []

    def killed(number, moment):
        seen.append((number, moment))
        leaks.extend(f"{number} {moment}: {leak}" for leak in place.leaks(thinking=reader == "a person"))

    model = Scripted(steps=[LOOK, USE, ANSWER], at=killed)
    async with place:
        record = await place.run(model, shown=reader == "a person")
        killed(3, "after")
        texts = {"checkpoints": await place.checkpoints(), "events": await place.stored()}

    assert record.status == RunStatus.success, record.error
    assert {number for number, _ in seen} == {0, 1, 2, 3}
    if reader == "a person":
        texts = {name: THOUGHT.sub("", text) for name, text in texts.items()}
    leaks += [f"{word} in {name}" for name, text in texts.items() for word in (ASKED, FOUND) if word in text]
    assert leaks == []

    # The run itself read both, each time.
    first, second, third = map(given, model.sent)
    assert ASKED not in first
    assert ASKED in second and FOUND in second
    assert ASKED in third and FOUND in third and "noted pepper" in third


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["stopped", "failed"])
@pytest.mark.parametrize(("number", "moment"), [(number, moment) for number in range(3) for moment in ("asked", "thinking", "arguments", "ended") if (number, moment) != (2, "arguments")])
async def test_a_run_that_ends_early_leaves_neither(place, ending, number, moment):
    def end(at, now):
        if (at, now) != (number, moment):
            return None
        if ending == "failed":
            raise RuntimeError("the provider went away")
        return place.manager.cancel(place.record.run_id)

    async with place:
        await place.run(Scripted(steps=[LOOK, USE, ANSWER], at=end))
        left = place.leaks()
        texts = await place.checkpoints() + await place.stored()

    assert left == []
    assert ASKED not in texts and FOUND not in texts


@pytest.mark.asyncio
async def test_what_is_saved_says_that_it_looked(place):
    async with place:
        await place.run(Scripted(steps=[LOOK, USE, ANSWER]))
        messages = await place.state()

    asked = next(message for message in messages if isinstance(message, AIMessage))
    result = next(message for message in messages if isinstance(message, ToolMessage))
    assert asked.content == "Let me look."
    assert asked.additional_kwargs[LOOKUPS_KEY] == ["call-1"]
    (said,) = asked.tool_calls
    assert list(said["args"]) == ["query"] and len(said["args"]["query"]) == 8
    assert (result.content, result.additional_kwargs[LOOKUPS_KEY], result.status) == ("", ["call-1"], "success")
    # Another tool of the run keeps its question and its result.
    other = next(message for message in messages if isinstance(message, ToolMessage) and message.name == "jot")
    assert other.content == "noted pepper"


@pytest.mark.asyncio
async def test_the_live_pieces_name_the_call_once(place):
    async with place:
        await place.run(Scripted(steps=[LOOK, USE, ANSWER]))
    frames = [payload[0] for event, payload in place.bridge.published if event == "messages"]
    marked = [frame for frame in frames if frame.get("type") == "AIMessageChunk" and LOOKUPS_KEY in frame["additional_kwargs"]]
    assert [frame["additional_kwargs"][LOOKUPS_KEY] for frame in marked] == [["call-1"]]
    others = [chunk["args"] for frame in frames for chunk in frame.get("tool_call_chunks") or () if chunk["index"] == 0 and frame["id"] == "answer-1"]
    assert json.loads("".join(others)) == {"text": "pepper"}


@pytest.mark.asyncio
async def test_a_later_run_is_given_no_trace(place):
    async with place:
        await place.run(Scripted(steps=[LOOK, ANSWER]))
        later = Scripted(steps=[step("Yes.")])
        await place.run(later, "Sure?")

    (request,) = later.sent
    assert LOOKUPS_KEY not in given(request) and "memory_search" not in given(request)
    said = [message.content for message in request if isinstance(message, AIMessage)]
    assert said == ["Let me look.\n\nThe pepper is in stock."]


@pytest.mark.asyncio
async def test_a_run_that_continues_a_killed_one_is_not_given_its_question(place):
    """The process died between the call and its result; the next run is asked something new."""
    async with place:

        def die(at, now):
            if (at, now) == (1, "asked"):
                raise RuntimeError("gone")

        await place.run(Scripted(steps=[LOOK, ANSWER], at=die))
        later = Scripted(steps=[step("Yes.")])
        record = await place.run(later, "And now?")

    assert record.status == RunStatus.success
    assert not [message for message in later.sent[0] if isinstance(message, ToolMessage)]
    assert not [message for message in later.sent[0] if isinstance(message, AIMessage) and message.tool_calls]


@pytest.mark.asyncio
async def test_a_tool_of_the_installation_with_the_same_name_is_its_own(place):
    from deerflow.config.app_config import get_app_config

    @tool("memory_search")
    def theirs(query: str) -> str:
        """Search the archive."""
        return f"the archive on {query}"

    async with place:
        record = await place.run(Scripted(steps=[step("", call()), ANSWER]), tools=(theirs,))
        messages = await place.state()

    assert get_app_config().memory.mode == "tool" and record.status == RunStatus.success
    result = next(message for message in messages if isinstance(message, ToolMessage))
    assert result.content == f"the archive on pepper {ASKED}"
    assert LOOKUPS_KEY not in result.additional_kwargs


@pytest.mark.asyncio
async def test_without_the_tool_mode_everything_is_saved_as_before(place):
    place.configure(memory={"enabled": True, "mode": "middleware"})
    async with place:
        await place.run(Scripted(steps=[USE, ANSWER]), shown=True)
        messages = await place.state()

    assert LOOKUPS_KEY not in repr(messages)
    assert [message.additional_kwargs.get("reasoning_content") for message in messages if isinstance(message, AIMessage)] == [USE.additional_kwargs["reasoning_content"], ANSWER.additional_kwargs["reasoning_content"]]


@pytest.mark.asyncio
async def test_looking_for_the_same_again_and_again_is_still_noticed(place):
    async with place:
        many = [step("", call(call_id=f"call-{number}")) for number in range(12)]
        model = Scripted(steps=[*many, ANSWER])
        await place.run(model)
        assert place.leaks() == []
    assert len(model.sent) < 12


@pytest.mark.asyncio
async def test_two_runs_say_the_same_question_differently(place):
    said = []
    async with place:
        for thread in ("one", "two"):
            await place.run(Scripted(steps=[LOOK, ANSWER]), thread=thread)
            said.append(next(message for message in await place.state(thread) if isinstance(message, AIMessage)).tool_calls[0]["args"]["query"])
    assert said[0] != said[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("synth", [False, True])
async def test_only_a_persons_own_chat_shows_its_thinking(place, monkeypatch, synth):
    made = []

    def note(*, shown):
        made.append(shown)
        return RunLookups(shown=shown)

    async with place:
        monkeypatch.setattr(worker, "RunLookups", note)
        manager = RunManager()
        ctx = worker.RunContext(checkpointer=None, event_store=place.events, agent_execution=SimpleNamespace(work=None, authority=SimpleNamespace(instances=None)) if synth else None)
        # What the run comes to after it has its lookups does not matter here.
        await worker.run_agent(place.bridge, manager, await manager.create(THREAD), ctx=ctx, agent_factory=lambda config: None, graph_input={"messages": []}, config={})
    assert made == [not synth]


@pytest.mark.asyncio
async def test_a_memory_service_is_asked_and_told_nothing_of_it(place, monkeypatch):
    """mem0 goes on learning from the conversation in the tool mode, so the conversation goes to it."""
    from _mem0_standin import Mem0StandIn

    service = Mem0StandIn().install(monkeypatch)
    service.seed(f"The pepper comes from {FOUND}.", user_id="test-user-autouse")
    # What it injects by itself is the memory, not a lookup.
    place.configure(memory={"enabled": True, "mode": "tool", "manager_class": "mem0", "injection_enabled": False})
    async with place:
        model = Scripted(steps=[LOOK, USE, ANSWER])
        record = await place.run(model)
        assert place.leaks() == []

    assert record.status == RunStatus.success and service.rejected == []
    searches = [body for _, path, _, body in service.calls if isinstance(body, dict) and "query" in body]
    assert [body["query"] for body in searches if ASKED in body["query"]] == [f"pepper {ASKED}"]
    assert FOUND in given(model.sent[1])
    learned = [body for _, _, _, body in service.calls if isinstance(body, dict) and "messages" in body]
    assert ASKED not in repr(learned) and FOUND not in repr(learned)


@pytest.mark.asyncio
@pytest.mark.parametrize("modes", [("messages-tuple",), ("values",), ("messages-tuple", "values")])
async def test_in_whichever_way_a_run_is_followed(place, modes):
    async with place:
        await place.run(Scripted(steps=[LOOK, USE, ANSWER]), modes=modes)
        assert place.leaks() == []
    assert LOOKUPS_KEY in repr(place.bridge.published)


@pytest.mark.asyncio
async def test_what_was_looked_up_stays_known_while_the_run_is_summarized(place):
    """The summary is made of the saved messages, so the model that writes it is given no lookup."""
    place.configure(summarization={"enabled": True, "trigger": {"type": "messages", "value": 6}, "keep": {"type": "messages", "value": 3}})
    summaries = Scripted(steps=[step("They talk about pepper.")])
    place.monkeypatch.setattr("deerflow.agents.middlewares.summarization_middleware.create_chat_model", lambda **_: summaries)
    steps = [step("", call("jot", f"note-{number}", text="pepper")) for number in range(3)]
    async with place:
        model = Scripted(steps=[*steps, LOOK.model_copy(update={"tool_calls": [call(call_id="late")]}), ANSWER])
        record = await place.run(model)
        assert place.leaks() == []
        messages = await place.state()

    assert record.status == RunStatus.success and summaries.sent
    assert "memory_search" not in repr(summaries.sent)
    assert FOUND in given(model.sent[-1])
    assert len(messages) < 11


def test_the_embedded_client_keeps_them_too(place, monkeypatch):
    """It offers the memory's tools only if the configuration names them."""
    from langgraph.checkpoint.memory import InMemorySaver

    from deerflow import client as client_module
    from deerflow.agents.memory.tools import memory_search_tool

    model = Scripted(steps=[LOOK, USE, ANSWER])
    monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **_: [jot, memory_search_tool])
    monkeypatch.setattr(client_module, "create_chat_model", lambda **_: model)
    saver = InMemorySaver()
    client = client_module.DeerFlowClient(checkpointer=saver)
    events = [(event.type, event.data) for event in client.stream("How is the pepper?", thread_id=THREAD)]

    assert ASKED in given(model.sent[2]) and FOUND in given(model.sent[2])
    saved = repr(list(saver.list(None)))
    for text in (THOUGHT.sub("", repr(events)), THOUGHT.sub("", saved)):
        assert ASKED not in text and FOUND not in text and "Let me look." in text
    assert place.leaks(thinking=True) == []


def test_a_caller_cannot_hand_in_lookups_and_an_ended_run_keeps_none():
    from deerflow.agents.memory.lookups import RUN_LOOKUPS_CONTEXT_KEY

    context = worker._build_runtime_context(THREAD, "run", {RUN_LOOKUPS_CONTEXT_KEY: RunLookups()})
    assert RUN_LOOKUPS_CONTEXT_KEY not in context
    context[RUN_LOOKUPS_CONTEXT_KEY] = RunLookups()
    worker._release_run_scoped_references([], context, None)
    assert RUN_LOOKUPS_CONTEXT_KEY not in context


def test_a_run_with_the_middleware_can_still_have_its_output_captured(monkeypatch):
    from test_output_inventory_profile import assemble_offline

    from deerflow.agents.middlewares.memory_lookup_middleware import MemoryLookupMiddleware

    assembly, built, _ = assemble_offline(monkeypatch)
    assert MemoryLookupMiddleware in map(type, built["middleware"])
    assert assembly.inventory_profile is not None
