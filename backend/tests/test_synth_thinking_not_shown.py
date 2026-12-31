"""A synth's thinking is read by no one, by any way out.

The checkpoint and the run's events keep what the model sent; only what is read out changes.
A person's own chat shows thinking as before, which every case also shows: it is the control.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest
from _run_output_capture_test_support import capture_environment as capture_environment  # noqa: F401 -- fixture
from _run_output_capture_test_support import output_store as output_store  # noqa: F401 -- fixture
from _run_output_store_test_support import RAW_OWNER
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from test_agent_instances import instances as instances  # noqa: F401 -- fixture
from test_agent_work_records import work as work  # noqa: F401 -- fixture
from test_completed_run_evidence import evidence as evidence  # noqa: F401 -- fixture
from test_completed_run_evidence import put_event, put_run
from test_thread_messages_page import _make_app
from test_threads_router import (
    _build_thread_app,
    _patch_checkpoint_state_builder,  # noqa: F401 -- autouse fixture
    _write_checkpoint,
)
from test_work_execution import activation
from test_work_execution import execution as execution  # noqa: F401 -- fixture

from app.gateway.agent_conversations import _chunk_without_context
from app.gateway.routers import runs, thread_runs, threads
from app.gateway.search_corpus import visible_search_text
from deerflow.agent_instances.hidden_context import without_hidden_context
from deerflow.agent_instances.thinking_view import LiveThinking
from deerflow.persistence.thread_meta.memory import THREADS_NS
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.runtime.runs.output import OUTPUT_CAPTURE_KEY
from deerflow.runtime.runs.output_capture import OutputCaptureObserver
from deerflow.runtime.runs.worker import _publish_stream_item
from deerflow.runtime.user_context import reset_current_user, set_current_user

THREAD = "thread-1"
#: Stands in every form of thinking below, and nowhere else.
SECRET = "quince"


def thinking_messages():
    """One answer for each form thinking comes in."""
    return [
        HumanMessage(content="Hello", id="h1"),
        AIMessage(content="one", id="a1", additional_kwargs={"reasoning_content": f"{SECRET} 1"}),
        AIMessage(content=[{"type": "thinking", "thinking": f"{SECRET} 2", "signature": "s"}, {"type": "redacted_thinking", "data": f"{SECRET} 3"}, {"type": "text", "text": "two"}], id="a2"),
        AIMessage(content=[{"type": "reasoning", "summary": [{"type": "summary_text", "text": f"{SECRET} 4"}]}, {"type": "text", "text": "three"}], id="a3", additional_kwargs={"reasoning": {"summary": f"{SECRET} 5"}}),
        AIMessage(content=f"<think>{SECRET} 6</think>four", id="a4"),
        AIMessage(content=[{"type": "non_standard", "value": {"type": "thinking", "thinking": f"{SECRET} 7"}}, {"type": "text", "text": "five"}], id="a5", additional_kwargs={"reasoning_details": [{"text": f"{SECRET} 8"}]}),
        AIMessage(content=f"<think>{SECRET} 9, cut off", id="a6", additional_kwargs={"shown_thinking": f"{SECRET} 10"}),
    ]


ANSWERS = ["one", "two", "three", "four", "five"]


def marker(app):
    @app.middleware("http")
    async def synth_thread(request, call_next):
        if request.headers.get("x-synth-thread"):
            request.state.agent_conversation_thread_id = request.headers["x-synth-thread"]
        return await call_next(request)

    return app


def shown_and_not(response, *, synth):
    assert response.status_code == 200, response.text
    assert all(word in response.text for word in ANSWERS), response.text
    assert (SECRET in response.text) is (not synth), response.text


def test_a_synths_messages_lose_thinking_and_nothing_else():
    original = [message.model_dump() for message in thinking_messages()]
    before = json.dumps(original)
    cleaned = without_hidden_context({"messages": original})["messages"]
    assert SECRET not in json.dumps(cleaned)
    assert [message["id"] for message in cleaned] == ["h1", "a1", "a2", "a3", "a4", "a5", "a6"]
    assert cleaned[2]["content"] == [{"type": "text", "text": "two"}] and cleaned[4]["content"] == "four"
    assert cleaned[0] == original[0]
    assert json.dumps(original) == before


def test_thinking_is_found_by_structure_and_text_that_only_mentions_it_stays():
    words = {"type": "ai", "id": "a", "content": "Write `<think>` to think. A thinking cap, reasoning_content.", "additional_kwargs": {}}
    person = {"type": "human", "id": "h", "content": "<think>mine</think>", "additional_kwargs": {"thinking": "kept"}}
    role = {"role": "assistant", "content": "x", "additional_kwargs": {"reasoning_content": SECRET}}
    assert SECRET not in json.dumps(without_hidden_context([role]))
    call = {"type": "ai", "id": "c", "content": "", "additional_kwargs": {}, "tool_calls": [{"id": "t", "name": "x", "args": {"type": "ai", "content": "<think>a file</think>", "thinking": "an argument"}}]}
    assert without_hidden_context([words, person, call]) == [words, person, call]


def test_state_history_and_the_thread_show_no_thinking_of_a_synth():
    app, store, checkpointer = _build_thread_app()
    marker(app)
    store.put(THREADS_NS, THREAD, {"thread_id": THREAD, "user_id": None, "metadata": {}})
    asyncio.run(_write_checkpoint(checkpointer, THREAD, "00000000-0000-0000-0000-000000000001", thinking_messages(), step=1))
    with TestClient(app) as client:
        # The synth first: what it is shown must not have changed what is stored.
        for synth in (True, False):
            headers = {"x-synth-thread": THREAD} if synth else {}
            shown_and_not(client.get(f"/api/threads/{THREAD}/state", headers=headers), synth=synth)
            shown_and_not(client.post(f"/api/threads/{THREAD}/history", json={"limit": 5}, headers=headers), synth=synth)
            shown_and_not(client.get(f"/api/threads/{THREAD}", headers=headers), synth=synth)


def seeded_store(store=None):
    store = store or MemoryRunEventStore()
    messages = thinking_messages()

    async def seed():
        for message in messages:
            await store.put(
                thread_id=THREAD,
                run_id="run-1",
                event_type="llm.ai.response" if message.type == "ai" else "llm.human.input",
                category="message",
                content=message.model_dump(),
                metadata={"caller": "lead_agent"},
            )
        await store.put(
            thread_id=THREAD,
            run_id="run-1",
            event_type="subagent.step",
            category="subagent",
            content={"task_id": "t1", "message_index": 0, "kind": "ai", "text": f"<think>{SECRET} 11</think>helper", "tool_calls": []},
            metadata={"task_id": "t1"},
        )
        # As the journal records the end of a run: the whole state, message objects and all.
        await store.put(thread_id=THREAD, run_id="run-1", event_type="run.end", category="outputs", content={"messages": messages, "title": "T"}, metadata={"status": "success"})

    asyncio.run(seed())
    return store


@pytest.mark.parametrize("synth", [True, False])
def test_messages_and_events_of_a_run_show_no_thinking_of_a_synth(monkeypatch, synth):
    from app.gateway import agent_conversations
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    app = marker(_make_app(seeded_store()))
    app.include_router(runs.router)
    app.state.run_store = MemoryRunStore()
    asyncio.run(app.state.run_store.put("run-1", thread_id=THREAD, user_id=None, status="success"))

    async def gate(request, thread_id):
        if synth:
            request.state.agent_conversation_thread_id = thread_id
        return synth

    # The page rechecks membership after enriching its messages.
    monkeypatch.setattr(thread_runs, "require_conversation", gate)
    headers = {"x-synth-thread": THREAD} if synth else {}
    with TestClient(app) as client:
        for path in ("messages/page?limit=20", "messages?limit=20", "runs/run-1/messages"):
            answer = client.get(f"/api/threads/{THREAD}/{path}", headers=headers)
            assert answer.status_code == 200, (path, answer.text)
            shown_and_not(answer, synth=synth)
        events = client.get(f"/api/threads/{THREAD}/runs/run-1/events", headers=headers)
        shown_and_not(events, synth=synth)
        rows = {row["event_type"]: row["content"] for row in events.json()}
        assert ("messages" in rows["run.end"]) is (not synth) and rows["run.end"]["title"] == "T"
        assert ("helper" in rows["subagent.step"]["text"]) and (SECRET in rows["subagent.step"]["text"]) is (not synth)
        # The route that names a run alone asks the gate itself.
        monkeypatch.setattr(agent_conversations, "require_conversation", gate)
        monkeypatch.setattr(runs, "require_conversation", gate)
        shown_and_not(client.get("/api/runs/run-1/messages"), synth=synth)


def test_the_events_of_a_synths_run_stored_as_text_hold_no_messages(tmp_path):
    """The database keeps a run's end as JSON, with each message object written out as one string."""
    from deerflow.persistence.engine import close_engine, get_session_factory, init_engine
    from deerflow.runtime.events.store.db import DbRunEventStore

    async def read():
        await init_engine("sqlite", url=f"sqlite+aiosqlite:///{tmp_path}/events.db", sqlite_dir=str(tmp_path))
        try:
            store = DbRunEventStore(get_session_factory())
            await store.put(thread_id=THREAD, run_id="run-1", event_type="run.end", category="outputs", content={"messages": thinking_messages(), "title": "T"}, metadata={"status": "success"})
            return await store.list_events(THREAD, "run-1", user_id=None)
        finally:
            await close_engine()

    rows = asyncio.run(read())
    assert SECRET in json.dumps(rows)
    cleaned = without_hidden_context(rows)
    assert SECRET not in json.dumps(cleaned) and cleaned[0]["content"] == {"title": "T"}


def frame(event, data):
    return f"event: {event}\ndata: {json.dumps(data)}\nid: 1\n\n"


@pytest.mark.parametrize("event", ["values", "updates", "checkpoints", "debug", "tasks", "custom", "messages|tools:1"])
def test_every_frame_of_a_synths_stream_leaves_thinking_out(event):
    state = {"messages": [message.model_dump() for message in thinking_messages()]}
    if event == "custom":
        data = [{"type": "task_running", "task_id": "t", "message": message, "message_index": 0} for message in state["messages"]]
    elif event.startswith("messages"):
        data = [state["messages"][1], {"langgraph_node": "model"}]
    else:
        data = state if event == "values" else {"model": state} if event == "updates" else {"values": state, "tasks": [{"result": [["messages", state["messages"]]]}]}
    cleaned = _chunk_without_context(frame(event, data))
    assert SECRET not in cleaned and "one" in cleaned


@pytest.mark.parametrize(
    "chunk",
    [
        AIMessageChunk(content="", id="a", additional_kwargs={"reasoning_content": SECRET}),
        AIMessageChunk(content=[{"type": "thinking", "thinking": SECRET, "index": 0}], id="a"),
        AIMessageChunk(content=[{"type": "thinking", "signature": SECRET, "index": 0}], id="a"),
        AIMessageChunk(content=[{"type": "reasoning", "summary": [{"text": SECRET}], "index": 0}], id="a"),
    ],
)
def test_a_thinking_piece_still_arrives_so_the_stream_does_not_look_dead(chunk):
    cleaned = _chunk_without_context(frame("messages", [chunk.model_dump(), {"langgraph_node": "model"}]))
    assert SECRET not in cleaned
    data = json.loads(cleaned.split("data: ")[1].split("\n")[0])
    assert data[0]["id"] == "a" and data[0]["content"] in ("", [])


class Bridge:
    def __init__(self):
        self.published = []

    async def publish(self, run_id, event, data):
        self.published.append((event, data))


def streamed(pieces, *, thinking, namespace=()):
    """The frames a run publishes for an answer arriving in ``pieces``."""
    bridge = Bridge()

    async def publish():
        for piece in pieces:
            await _publish_stream_item(
                bridge=bridge,
                run_id="r",
                mode="messages",
                chunk=(AIMessageChunk(content=piece, id="a"), {"langgraph_node": "model"}),
                namespace=namespace,
                file_tool_chunk_batcher=None,
                subagent_events=None,
                thinking=thinking,
            )

    asyncio.run(publish())
    return [frame(event, data) for event, data in bridge.published]


def arrived(frames):
    texts = []
    for chunk in frames:
        cleaned = _chunk_without_context(chunk)
        data = json.loads(cleaned.split("data: ")[1].split("\n")[0])
        texts.append(data[0]["content"])
    return texts


@pytest.mark.parametrize("namespace", [(), ("tools:1",)])
@pytest.mark.parametrize(
    ("pieces", "words"),
    [
        ([f"<think>{SECRET}</think>Done"], "Done"),
        (["<thi", "nk>qui", "nce</th", "ink>Do", "ne"], "Done"),
        (["Before <", "think>", SECRET, "</think", "> after"], "Before  after"),
        (list(f"a<think>{SECRET}</think>b<think>{SECRET}</think>c"), "abc"),
        ([f"<think>{SECRET} never closed"], ""),
        (["Write `<thi", "nk>` then stop"], "Write `<think>` then stop"),
        (["<think>`<think>x</think>", "` ", SECRET, "</think>ok"], "ok"),
        (["a < b and <b>bold</b> <", "i>"], "a < b and <b>bold</b> <i>"),
        (["<think>`<think>\nx</think>`ok"], "`ok"),
        (["`", "<think>x"], "`<think>x"),
    ],
)
def test_thinking_written_into_the_text_is_left_out_piece_by_piece(namespace, pieces, words):
    texts = arrived(streamed(pieces, thinking=LiveThinking(), namespace=namespace))
    assert "".join(texts) == words
    assert len(texts) == len(pieces)


def test_a_persons_own_chat_streams_as_before():
    frames = streamed(["<think>x</think>Done"], thinking=None)
    assert "<think>x</think>Done" in frames[0]


def test_a_complete_answer_in_a_message_frame_loses_inline_thinking():
    message = AIMessage(content=f"<think>{SECRET}</think>Done", id="a").model_dump()
    cleaned = _chunk_without_context(frame("messages", [message, {}]))
    assert SECRET not in cleaned and "Done" in cleaned


def test_two_messages_in_a_frame_that_is_not_a_live_one_both_lose_thinking():
    messages = [message.model_dump() for message in thinking_messages()[1:3]]
    assert SECRET not in _chunk_without_context(frame("custom", messages))


def test_only_live_pieces_are_cleaned_by_the_run():
    complete = [AIMessage(content=f"<think>{SECRET}</think>Done", id="a").model_dump(), {}]
    assert LiveThinking().clean(complete) is complete


@pytest.mark.parametrize("synth", [True, False])
def test_an_export_and_a_shared_copy_hold_no_thinking_of_a_synth(monkeypatch, synth):
    from app.gateway import agent_conversations, transcript

    # ``transcript`` reads events as well as state, and a synth's answers may be in either.
    messages = [message.model_dump() for message in thinking_messages()]
    snapshot = SimpleNamespace(values={"messages": messages, "title": "T"}, config={"configurable": {"checkpoint_id": "c"}})

    class Accessor:
        async def aget(self, config):
            return snapshot

    async def feed(*args, **kwargs):
        return messages[:3]

    async def inspection(scope, thread_id, *, user_id=None):
        return SimpleNamespace() if synth else None

    monkeypatch.setattr(transcript, "feed_messages", feed)
    monkeypatch.setattr(transcript, "build_checkpoint_state_accessor", lambda *args, **kwargs: (Accessor(), {}))
    monkeypatch.setattr(transcript, "get_run_event_store", lambda scope: None)
    monkeypatch.setattr(transcript, "get_run_manager", lambda scope: None)
    monkeypatch.setattr(agent_conversations, "inspection_for_read", inspection)
    conversation = asyncio.run(transcript.read_conversation(SimpleNamespace(), THREAD, None, user_id="bob"))
    if synth:
        assert SECRET not in json.dumps(conversation.messages)
    else:
        assert SECRET in json.dumps(conversation.messages)
    # What travels to people is the visible text, which has never held thinking.
    document = transcript.transcript_json(title="T", thread_id=THREAD, created_at=None, messages=conversation.messages, exported_at=__import__("datetime").datetime(2026, 1, 1))
    assert SECRET not in document and "four" in document


def test_search_indexes_no_thinking():
    for message in thinking_messages():
        found = visible_search_text({"content": message.model_dump(), "metadata": {}}, thread_id=THREAD)
        assert found is None or SECRET not in found[1]


def test_the_branch_of_a_synths_conversation_reads_the_same_way():
    """A branch holds the saved messages as they are, and is itself a synth's conversation."""
    assert threads and thread_runs
    seeded = [{"type": "ai", "id": "a", "content": "x", "additional_kwargs": {"reasoning_content": SECRET}}]
    assert SECRET not in json.dumps(without_hidden_context({"channel_values": {"messages": seeded}}))


class Thinker:
    """A graph whose answer arrives in pieces, part of it a ``<think>`` element."""

    async def astream(self, *args, **kwargs):
        for piece in ("<thi", f"nk>{SECRET}</think>", "Done"):
            yield AIMessageChunk(content=piece, id="a"), {"langgraph_node": "model"}


async def run_and_read(run_agent, manager, record, ctx, graph=Thinker, stream_modes=("messages-tuple",), read="messages", **options):
    from unittest.mock import AsyncMock

    bridge = SimpleNamespace(publish=AsyncMock(), publish_end=AsyncMock(), cleanup=AsyncMock(), supports_cross_process=False)
    await run_agent(bridge, manager, record, ctx=ctx, agent_factory=lambda **_: graph(), graph_input={}, config={}, stream_modes=list(stream_modes), **options)
    assert record.status == "success", record.error
    return [call.args[2] for call in bridge.publish.await_args_list if call.args[1] == read]


async def synths_run(execution, monkeypatch, graph=Thinker, *, stream_modes=("messages-tuple",), events=None, kwargs=None, channel_turn=None, read="messages"):
    from dataclasses import replace
    from unittest.mock import AsyncMock, patch

    from deerflow.agent_instances.runtime import InstanceSandboxProvider
    from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox
    from deerflow.config.app_config import AppConfig
    from deerflow.persistence.run.model import RunChangeClockRow
    from deerflow.persistence.run.sql import RunRepository
    from deerflow.runtime.runs.manager import RunManager
    from deerflow.runtime.runs.worker import RunContext, run_agent

    service, admitted, row, sf = execution
    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(RunChangeClockRow.__table__.create, checkfirst=True)
    scope = await service.reserve(execution=admitted, work_id=row["id"], request=activation(admitted, row))
    active = replace(admitted, work=scope)
    manager = RunManager(store=RunRepository(sf))
    turn = {"channel_turn_id": channel_turn} if channel_turn else {}
    record = await manager.create_or_reject(
        active.thread_id, "lead_agent", user_id="alice", idempotency_key="agent-work:" + scope.attempt_id, metadata={"agent_work_id": row["id"], "agent_work_attempt_id": scope.attempt_id, **turn}, kwargs=kwargs
    )
    with patch("deerflow.community.aio_sandbox.aio_sandbox.AioSandboxClient"):
        sandbox = AioSandbox(id="thinking", base_url="http://localhost:8080")
    provider = InstanceSandboxProvider(active, sandbox, app_config=AppConfig(sandbox={"use": "deerflow.sandbox.local.local_sandbox_provider:LocalSandboxProvider"}), skill_revision="synthetic-test")
    monkeypatch.setattr("deerflow.agent_instances.runtime.prepare_environment", AsyncMock(return_value=provider))

    ctx = RunContext(checkpointer=None, event_store=events(sf) if events else None, agent_execution=active, schedule_stream_cleanup=lambda *args, **kwargs: None)
    return await run_and_read(run_agent, manager, record, ctx, graph=graph, stream_modes=stream_modes, read=read, thread_incarnation=active.thread_incarnation)


@pytest.mark.asyncio
async def test_a_synths_run_sends_only_what_of_each_piece_may_be_shown(execution, monkeypatch):
    frames = await synths_run(execution, monkeypatch)
    assert "".join(data[0]["content"] for data in frames) == "Done" and len(frames) == 3


@pytest.mark.asyncio
async def test_a_run_of_a_persons_own_chat_sends_what_the_model_sent():
    from deerflow.runtime.runs.manager import RunManager
    from deerflow.runtime.runs.worker import RunContext, run_agent

    manager = RunManager()
    record = await manager.create_or_reject("own-chat", "lead_agent")
    frames = await run_and_read(run_agent, manager, record, RunContext(checkpointer=None, event_store=None))
    assert "".join(data[0]["content"] for data in frames) == f"<think>{SECRET}</think>Done"


@pytest.mark.asyncio
@pytest.mark.parametrize("synth", [True, False])
async def test_a_wait_for_a_synths_run_returns_no_thinking(monkeypatch, synth):
    """What a chat app without a stream reads an answer from."""
    from app.gateway import services
    from deerflow.runtime import serialize_channel_values_for_api

    async def access(request, thread_id):
        return None

    async def checkpoint(request, record, checkpoint_id):
        return serialize_channel_values_for_api({"messages": thinking_messages()})

    monkeypatch.setattr(services, "_require_wait_access", access)
    monkeypatch.setattr(services, "_read_wait_checkpoint", checkpoint)
    request = SimpleNamespace(state=SimpleNamespace(agent_conversation_thread_id=THREAD if synth else None))
    record = SimpleNamespace(status="success", thread_id=THREAD, run_id="r")
    manager = SimpleNamespace(wait_checkpoint_id=lambda record: "c")
    result = await services.read_wait_run_result(request, THREAD, record, manager, read_checkpoint=True)
    assert (SECRET in json.dumps(result)) is (not synth) and "four" in json.dumps(result)


# -- one rule for text, lists and live pieces ----------------------------------

#: Inline thinking in every place and spelling a complete answer may hold it.
INLINE = [
    f"<think>{SECRET}</think>ok",
    f"<THINK>{SECRET}</THINK>ok",
    f"<think >{SECRET}</think >ok",
    [{"type": "text", "text": f"<think>{SECRET}</think>ok"}],
    [f"<think>{SECRET}</think>ok"],
    [{"type": "text", "text": f"<Think>{SECRET}</think>ok"}, {"type": "text", "text": " more"}],
    [{"type": "reasoning_content", "reasoning_content": {"text": SECRET}}, {"type": "text", "text": "ok"}],
]


@pytest.mark.parametrize("content", INLINE)
def test_inline_thinking_is_found_wherever_and_however_it_is_written(content):
    message = AIMessage(content=content, id="a").model_dump()
    cleaned = json.dumps(without_hidden_context({"messages": [message]}))
    assert SECRET not in cleaned and "ok" in cleaned


def words_of(content):
    if isinstance(content, str):
        return content
    return "".join(block if isinstance(block, str) else block.get("text", "") for block in content)


def pieces_of(content, size):
    """``content`` as a model streams it: a string, or the blocks of a list, ``size`` characters at a time."""
    if isinstance(content, str):
        return [content[start : start + size] for start in range(0, len(content), size)]
    pieces = []
    for index, block in enumerate(content):
        text = block if isinstance(block, str) else block.get("text")
        if text is None:
            pieces.append([{**block, "index": index}])
        else:
            pieces += [[text[start : start + size] if isinstance(block, str) else {"type": "text", "text": text[start : start + size], "index": index}] for start in range(0, len(text), size)]
    return pieces


@pytest.mark.parametrize("size", [1, 3, 7, 200])
@pytest.mark.parametrize(
    "content",
    [
        *INLINE,
        "plain <b>words</b> a<t",
        "a <think/> b",
        "before <think>x</think>\n\n after",
        "`<think>` is a tag, <thinker> too",
        [{"type": "text", "text": "plain"}],
    ],
)
def test_the_pieces_put_together_read_as_the_complete_answer(content, size):
    complete = without_hidden_context({"messages": [AIMessage(content=content, id="a").model_dump()]})["messages"][0]
    live = "".join(words_of(piece) for piece in arrived(streamed(pieces_of(content, size), thinking=LiveThinking())))
    assert SECRET not in live
    # A live answer may keep a tag begun at its very end, which the complete one settles.
    assert live.strip() == words_of(complete["content"]).strip() or words_of(complete["content"]).strip() == f"{live.strip()}<t"


def test_an_example_that_is_still_open_is_not_shown_before_it_is_complete():
    live = "".join(arrived(streamed(["`<think>` then <think>", SECRET], thinking=LiveThinking())))
    assert SECRET not in live


def test_a_live_frame_keeps_what_a_person_or_a_tool_wrote():
    words = f"what is <think>{SECRET}</think> here?"
    for message in (HumanMessage(content=words, id="h"), ToolMessage(content=words, tool_call_id="t", id="t")):
        cleaned = _chunk_without_context(frame("messages", [message.model_dump(), {}]))
        assert words in cleaned


# -- a subagent's answer -------------------------------------------------------


@pytest.mark.parametrize("said", [f"<think>{SECRET}</think>helped", f"helped<think>{SECRET}"])
def test_a_subagents_thinking_does_not_pass_through_its_result(said):
    from deerflow.subagents.status_contract import make_subagent_additional_kwargs
    from deerflow.subagents.step_events import subagent_run_event

    task = ToolMessage(content=f"Task Succeeded. Result: {said}", tool_call_id="t1", name="task", additional_kwargs=make_subagent_additional_kwargs("completed", result=said))
    completed = {"type": "task_completed", "task_id": "t1", "result": said}
    end = {**subagent_run_event(completed), "thread_id": THREAD, "seq": 1}
    read = {"messages": [task.model_dump()], "events": [end], "delegations": [{"id": "t1", "result_brief": said}], "frame": completed}
    cleaned = without_hidden_context(read)
    assert SECRET not in json.dumps(cleaned) and json.dumps(cleaned).count("helped") == 5
    assert SECRET not in _chunk_without_context(frame("custom", completed))
    # A checkpoint's metadata and a run's stored end hold the message object.
    assert SECRET not in str(without_hidden_context({"writes": [task]}))


def test_another_tools_result_is_its_own():
    result = ToolMessage(content=f"<think>{SECRET}</think>", tool_call_id="t", name="read_file").model_dump()
    custom = {"type": "report_ready", "result": f"<think>{SECRET}</think>"}
    assert without_hidden_context([result, custom]) == [result, custom]


# -- what extensions read ------------------------------------------------------


class Authority:
    def __init__(self, synth):
        self.synth, self.asked = synth, 0

    async def open_threads(self, user_id, thread_ids):
        return set(thread_ids)

    async def open_to(self, owner, column):
        from sqlalchemy import true

        return true()

    async def described(self, thread_id):
        self.asked += 1
        return SimpleNamespace() if self.synth else None


@pytest.mark.asyncio
@pytest.mark.parametrize("synth", [True, False])
async def test_an_extension_reads_no_thinking_of_a_synth(synth):
    from deerflow.extensions.run_evidence import StoreRunEvidenceReader
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    runs_store, events = MemoryRunStore(), MemoryRunEventStore()
    await runs_store.put("run-1", thread_id=THREAD, user_id="alice", status="success")
    for message in thinking_messages()[1:]:
        await events.put(thread_id=THREAD, run_id="run-1", event_type="llm.ai.response", category="message", content=message.model_dump(), metadata={})
    reader = StoreRunEvidenceReader(runs_store, events, user_id="alice", conversations=lambda: Authority(synth))
    page = await reader.list_run_events(thread_id=THREAD, run_id="run-1", after_seq=None, limit=100)
    said = json.dumps([item.content for item in page.items])
    assert (SECRET in said) is (not synth) and all(word in said for word in ANSWERS)
    assert page.next_after_seq == 6


@pytest.mark.asyncio
@pytest.mark.parametrize("synth", [True, False])
async def test_completed_run_evidence_holds_no_thinking_of_a_synth(evidence, synth):
    from deerflow_extension_api.completed_run_evidence import EvidenceLimits

    from deerflow.extensions.completed_run_evidence import HostCompletedRunEvidenceReader

    _sf, events, runs_store, _reader = evidence
    await put_run(runs_store)
    for content in ({"type": "ai", "id": "a", "content": "one", "additional_kwargs": {"reasoning_content": SECRET}}, f"<think>{SECRET}{'x' * 4000}"):
        await put_event(events, content=content)
    reader = HostCompletedRunEvidenceReader(runs_store, events, plugin_id="test", owner_ids={"alice"}, conversations=lambda: Authority(synth))
    snapshot = await reader.get_snapshot(thread_id="t-r", run_id="r")
    page = await reader.read_events(snapshot_ref=snapshot.snapshot_ref, limits=EvidenceLimits(max_bytes=4096))
    said = "".join(item.content_json for item in page.items)
    assert (SECRET in said) is (not synth) and "one" in said and len(page.items) == 2


# -- writing back --------------------------------------------------------------

STORED = AIMessage(content=[{"type": "thinking", "thinking": SECRET, "signature": "sig"}, {"type": "text", "text": "two"}], id="a2")


@pytest.mark.asyncio
@pytest.mark.parametrize("synth", [True, False])
async def test_a_run_cannot_replace_a_synths_stored_answer(monkeypatch, synth):
    from unittest.mock import AsyncMock

    from test_gateway_services import _RUN_MODEL, _make_start_run_request

    from app.gateway import services
    from app.gateway.run_models import RunCreateRequest
    from deerflow.config.app_config import AppConfig, reset_app_config, set_app_config
    from deerflow.runtime import RunManager
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    set_app_config(AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "models": [_RUN_MODEL]}))
    try:

        async def accessor(_request, **_kwargs):
            read = AsyncMock(return_value=SimpleNamespace(values={"messages": [HumanMessage(content="q", id="h1"), STORED]}))
            return SimpleNamespace(aget=read), {}

        start = AsyncMock()
        monkeypatch.setattr(services, "build_thread_checkpoint_state_accessor", accessor)
        monkeypatch.setattr(services, "resolve_agent_factory", lambda *a, **kw: object())
        monkeypatch.setattr(services, "run_agent", start)
        request = _make_start_run_request(RunManager(store=MemoryRunStore()), auth_source="session")
        if synth:
            request.state.agent_conversation_thread_id = "thread-1"
        given = [{"type": "ai", "id": "a2", "content": "two"}, {"type": "human", "id": "h2", "content": "And?"}]
        record = await services.start_run(RunCreateRequest(input={"messages": given}), "thread-1", request)
        await record.task
        messages = start.call_args.kwargs["graph_input"]["messages"]
        assert (messages[0].content == STORED.content) is synth and messages[1].content == "And?"
    finally:
        reset_app_config()


@pytest.mark.parametrize("synth", [True, False])
def test_a_state_write_cannot_replace_a_synths_stored_answer(synth):
    app, store, checkpointer = _build_thread_app()
    marker(app)
    store.put(THREADS_NS, THREAD, {"thread_id": THREAD, "user_id": None, "metadata": {}})
    asyncio.run(_write_checkpoint(checkpointer, THREAD, "00000000-0000-0000-0000-000000000001", [HumanMessage(content="q", id="h1"), STORED], step=1))
    headers = {"x-synth-thread": THREAD} if synth else {}
    with TestClient(app) as client:
        back = [{"type": "human", "id": "h1", "content": "q"}, {"type": "ai", "id": "a2", "content": "two"}]
        assert client.post(f"/api/threads/{THREAD}/state", json={"values": {"messages": back}}, headers=headers).status_code == 200
        kept = client.get(f"/api/threads/{THREAD}/state").text
    assert (SECRET in kept) is synth


# -- chat apps that publish an answer themselves -------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("synth", [True, False])
async def test_a_published_answer_and_its_receipt_leave_thinking_out_alike(capture_environment, synth):
    from test_channel_preview_capture import STAMP_KEY, graph_preview

    from deerflow.runtime.runs.output import canonical_text_digest
    from deerflow.runtime.runs.output_source import audit_output_source_event, inspect_output_message

    said = f"<think>{SECRET}</think>Done"
    sealed = []
    _capture, published, _raw, _bridge = await graph_preview(capture_environment, answer=said, thinking=LiveThinking() if synth else None, sealed=sealed)
    messages = [data for event, data in published if event == "messages"]
    stamped = [data for data in messages if STAMP_KEY in data[1]]
    prefix = ""
    for sequence, (message, metadata) in enumerate(stamped, 1):
        # What the chat app's service checks each piece against.
        span, text = metadata[STAMP_KEY], inspect_output_message(message).text
        assert span["sequence"] == sequence and span["offset"] == len(prefix) and span["text_sha256"] == canonical_text_digest(text)
        prefix += text
        assert span["prefix_sha256"] == canonical_text_digest(prefix)
    shown = "Done" if synth else said
    assert prefix == shown and "".join(message["content"] for message, _ in messages) == shown
    receipt = sealed[0]
    assert receipt.kind == "text", receipt.reason
    assert receipt.text_sha256 == canonical_text_digest(shown)
    token = set_current_user(SimpleNamespace(id=RAW_OWNER))
    try:
        row = next(row for row in await capture_environment.event_store.list_events("thread", "run") if row["event_type"] == "llm.ai.response")
    finally:
        reset_current_user(token)
    audit = audit_output_source_event(row, receipt=receipt)
    assert (audit.state, audit.text) == ("matched", shown)
    # A receipt made before thinking was left out covers the text as it was written.
    old = receipt.model_copy(update={"text_sha256": canonical_text_digest(said)})
    assert audit_output_source_event(row, receipt=old).text == said


# -- both flushes of a large file's arguments ----------------------------------


class Seen(LiveThinking):
    def __init__(self):
        super().__init__()
        self.ids = []

    def clean(self, payload):
        self.ids.append(payload[0]["id"])
        return super().clean(payload)


def file_piece(identity):
    return AIMessageChunk(content="", id=identity, tool_call_chunks=[{"name": "write_file", "args": '{"path": "a"', "id": "t", "index": 0}])


@pytest.mark.parametrize("mode", ["values", "updates"])
def test_a_flush_of_file_arguments_before_another_frame_is_cleaned(mode):
    from deerflow.runtime.runs.worker import _LargeFileToolChunkBatcher

    seen, batcher = Seen(), _LargeFileToolChunkBatcher()
    assert batcher.push((file_piece("held"), {})) == []
    asyncio.run(_publish_stream_item(bridge=Bridge(), run_id="r", mode=mode, chunk={}, namespace=(), file_tool_chunk_batcher=batcher, subagent_events=None, thinking=seen))
    assert seen.ids == ["held"]


@pytest.mark.asyncio
async def test_the_last_flush_of_file_arguments_is_cleaned(execution, monkeypatch):
    class Writer:
        async def astream(self, *args, **kwargs):
            # With two stream modes a large file's arguments wait for the flush at the end.
            yield "messages", (file_piece("last"), {"langgraph_node": "model"})

    seen = Seen()
    monkeypatch.setattr("deerflow.runtime.runs.worker.LiveThinking", lambda: seen)
    await synths_run(execution, monkeypatch, graph=Writer, stream_modes=("messages-tuple", "values"))
    assert seen.ids == ["last"]


@pytest.mark.asyncio
async def test_what_a_chat_app_publishes_of_a_synths_run_holds_no_thinking(execution, monkeypatch):
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
    from langchain_core.messages import HumanMessage
    from langgraph.graph import END, START, MessagesState, StateGraph

    from deerflow.persistence.models.run_event import RunEventRow
    from deerflow.runtime.events.store.db import DbRunEventStore
    from deerflow.runtime.runs.output import canonical_text_digest

    service, _admitted, _row, sf = execution
    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(RunEventRow.metadata.create_all)
    receipts = []
    receipt = OutputCaptureObserver.receipt
    monkeypatch.setattr(OutputCaptureObserver, "receipt", lambda self, **kwargs: receipts.append(receipt(self, **kwargs)) or receipts[-1])

    class Answerer:
        async def astream(self, graph_input, config=None, **kwargs):
            model = GenericFakeChatModel(messages=iter([AIMessage(f"<think>{SECRET}</think> Done\n", id="answer")]))

            async def node(state, config):
                return {"messages": [await model.ainvoke(state["messages"], config)]}

            builder = StateGraph(MessagesState)
            builder.add_node("model", node)
            builder.add_edge(START, "model")
            builder.add_edge("model", END)
            async for item in builder.compile().astream({"messages": [HumanMessage("Hello", id="human")]}, config=config, **kwargs):
                yield item

    await synths_run(execution, monkeypatch, graph=Answerer, events=DbRunEventStore, kwargs={OUTPUT_CAPTURE_KEY: {"version": 1}}, channel_turn="turn")
    assert [item.text_sha256 for item in receipts] == [canonical_text_digest("Done")]


# -- the mark the page reads ----------------------------------------------------


@pytest.mark.parametrize(
    "message",
    [
        AIMessage(content="Done", id="a", additional_kwargs={"reasoning_content": SECRET}),
        AIMessage(content=f"<think>{SECRET}</think>Done", id="a"),
        AIMessage(content=[{"type": "thinking", "thinking": SECRET}], id="a"),
    ],
)
def test_a_complete_message_that_lost_thinking_says_so(message):
    """The page tells a reply that was stopped while thinking from an empty one by this, also after a reload."""
    shown = without_hidden_context(message.model_dump())
    assert shown["additional_kwargs"]["thinking_hidden"] is True


def test_a_message_without_thinking_is_not_marked():
    shown = without_hidden_context(AIMessage(content="Done\n", id="a").model_dump())
    assert "thinking_hidden" not in shown["additional_kwargs"]


def test_a_live_piece_that_lost_inline_thinking_says_so_and_one_that_only_waits_does_not():
    pieces = [data for data in map(lambda frame_: json.loads(frame_.split("data: ")[1].split("\n")[0])[0], streamed(["Done ", "<think>x</think>"], thinking=LiveThinking()))]
    assert [piece.get("additional_kwargs", {}).get("thinking_hidden") for piece in pieces] == [None, True]


@pytest.mark.parametrize(
    "pieces",
    [
        ["<think>x</think>\n\n", "  ", "Done", " and", " dusted.\n\n"],
        ["\n\nDone and dusted. ", "<think>x</think>", "\n"],
        [[{"type": "text", "text": "\nDone "}], [{"type": "text", "text": "and dusted. ", "index": 1}]],
    ],
)
def test_what_a_live_answer_showed_is_how_its_published_text_begins(pieces):
    shown = ""
    for content in arrived(streamed(pieces, thinking=LiveThinking())):
        shown += content if isinstance(content, str) else "".join(block["text"] for block in content)
        assert "Done and dusted.".startswith(shown)
    assert shown == "Done and dusted."


@pytest.mark.asyncio
async def test_chat_apps_are_told_once_to_take_a_preview_back_by_a_single_stream_mode_run(execution, monkeypatch):
    class Untagged:
        async def astream(self, *args, **kwargs):
            for piece in ("quince </think>", " Done", " </think> again"):
                yield AIMessageChunk(content=piece, id="a"), {"langgraph_node": "model"}

    frames = await synths_run(execution, monkeypatch, graph=Untagged, read="custom")
    assert [data for data in frames if data.get("type") == "preview.withdrawn"] == [{"type": "preview.withdrawn", "withdrawn": ["a"]}]
