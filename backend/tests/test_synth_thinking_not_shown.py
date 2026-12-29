"""A synth's thinking is read by no one, by any way out.

The checkpoint and the run's events keep what the model sent; only what is read out changes.
A person's own chat shows thinking as before, which every case also shows: it is the control.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from test_agent_instances import instances as instances  # noqa: F401 -- fixture
from test_agent_work_records import work as work  # noqa: F401 -- fixture
from test_thread_messages_page import _make_app
from test_threads_router import (
    _build_thread_app,
    _patch_checkpoint_state_builder,  # noqa: F401 -- autouse fixture
    _write_checkpoint,
)
from test_work_execution import activation
from test_work_execution import execution as execution  # noqa: F401 -- fixture

from app.gateway.agent_conversations import _chunk_without_context, guard_response
from app.gateway.auth_disabled import AUTH_SOURCE_INTERNAL
from app.gateway.routers import runs, thread_runs, threads
from app.gateway.search_corpus import visible_search_text
from deerflow.agent_instances.hidden_context import without_hidden_context
from deerflow.agent_instances.thinking_view import LIVE_CONTENT_KEY, LiveThinking
from deerflow.persistence.thread_meta.memory import THREADS_NS
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.runtime.runs.worker import _publish_stream_item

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
    beside = {"type": "ai", "id": "b", "content": [{"type": "text", "text": "x", "thinking": SECRET}], "additional_kwargs": {}}
    assert SECRET not in json.dumps(without_hidden_context([role, beside]))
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


def streamed(pieces, *, thinking, namespace=(), span=None):
    """The frames a run publishes for an answer arriving in ``pieces``."""
    bridge = Bridge()
    capture = SimpleNamespace(preview_span=lambda chunk: span) if span else None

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
                output_capture=capture,
                thinking=thinking,
            )

    asyncio.run(publish())
    return [frame(event, data) for event, data in bridge.published]


def arrived(frames, *, channel_reader=False):
    texts = []
    for chunk in frames:
        cleaned = _chunk_without_context(chunk, channel_reader=channel_reader)
        data = json.loads(cleaned.split("data: ")[1].split("\n")[0])
        assert LIVE_CONTENT_KEY not in data[1]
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
    assert LIVE_CONTENT_KEY not in frames[0] and "<think>x</think>Done" in frames[0]


def test_a_chat_apps_preview_keeps_the_text_its_receipt_was_made_of():
    """A chat app's service checks each piece against a digest made before it was published."""
    from deerflow.runtime.runs.preview import PREVIEW_SPAN_KEY, PreviewSpan

    span = PreviewSpan(version=1, owner_user_id="u", thread_id=THREAD, run_id="r", publication_id="0" * 32, invocation_id="i", model_call_id="m", message_id="a", sequence=1, offset=0, text_sha256="0" * 64, prefix_sha256="0" * 64)
    frames = streamed([f"<think>{SECRET}</think>Done"], thinking=LiveThinking(), span=span)
    assert PREVIEW_SPAN_KEY in frames[0]
    assert arrived(frames, channel_reader=True) == [f"<think>{SECRET}</think>Done"]
    assert arrived(frames) == ["Done"]


def test_a_complete_answer_in_a_message_frame_loses_inline_thinking():
    message = AIMessage(content=f"<think>{SECRET}</think>Done", id="a").model_dump()
    cleaned = _chunk_without_context(frame("messages", [message, {}]))
    assert SECRET not in cleaned and "Done" in cleaned


def test_a_chat_apps_complete_answer_keeps_the_text_its_receipt_was_made_of():
    """A model that does not stream sends one complete answer, which the channel service checks too."""
    from deerflow.runtime.runs.preview import PREVIEW_SPAN_KEY

    message = AIMessage(content=f"<think>{SECRET}</think>Done", id="a", additional_kwargs={"reasoning_content": SECRET}).model_dump()
    sent = frame("messages", [message, {PREVIEW_SPAN_KEY: {}}])
    checked = json.loads(_chunk_without_context(sent, channel_reader=True).split("data: ")[1].split("\n")[0])[0]
    assert checked["content"] == message["content"] and checked["additional_kwargs"] == {}
    assert SECRET not in _chunk_without_context(sent)


def test_two_messages_in_a_frame_that_is_not_a_live_one_both_lose_thinking():
    messages = [message.model_dump() for message in thinking_messages()[1:3]]
    assert SECRET not in _chunk_without_context(frame("custom", messages))


def test_only_live_pieces_are_noted():
    complete = [AIMessage(content=f"<think>{SECRET}</think>Done", id="a").model_dump(), {}]
    assert LiveThinking().note(complete) is complete


@pytest.mark.parametrize("internal", [True, False])
def test_the_guard_knows_the_channel_service_from_a_person(monkeypatch, internal):
    from app.gateway import agent_conversations
    from deerflow.runtime.runs.preview import PREVIEW_SPAN_KEY

    async def allowed(request, thread_id):
        return True

    monkeypatch.setattr(agent_conversations, "require_conversation", allowed)
    data = [{"type": "AIMessageChunk", "content": f"<think>{SECRET}</think>", "id": "a", "additional_kwargs": {}}, {PREVIEW_SPAN_KEY: {}, LIVE_CONTENT_KEY: ""}]

    async def body():
        yield frame("messages", data)

    async def read():
        state = SimpleNamespace(agent_conversation_thread_id=THREAD, auth_source=AUTH_SOURCE_INTERNAL if internal else "session")
        response = SimpleNamespace(headers={"content-type": "text/event-stream"}, body_iterator=body())
        return "".join([chunk async for chunk in guard_response(SimpleNamespace(state=state, scope={}), response).body_iterator])

    text = asyncio.run(read())
    assert (SECRET in text) is internal and LIVE_CONTENT_KEY not in text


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


async def run_and_read(run_agent, manager, record, ctx, **options):
    from unittest.mock import AsyncMock

    bridge = SimpleNamespace(publish=AsyncMock(), publish_end=AsyncMock(), cleanup=AsyncMock())
    await run_agent(bridge, manager, record, ctx=ctx, agent_factory=lambda **_: Thinker(), graph_input={}, config={}, stream_modes=["messages-tuple"], **options)
    assert record.status == "success", record.error
    return [call.args[2] for call in bridge.publish.await_args_list if call.args[1] == "messages"]


@pytest.mark.asyncio
async def test_a_synths_run_notes_what_of_each_piece_may_be_shown(execution, monkeypatch):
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
    record = await manager.create_or_reject(active.thread_id, "lead_agent", user_id="alice", idempotency_key="agent-work:" + scope.attempt_id, metadata={"agent_work_id": row["id"], "agent_work_attempt_id": scope.attempt_id})
    with patch("deerflow.community.aio_sandbox.aio_sandbox.AioSandboxClient"):
        sandbox = AioSandbox(id="thinking", base_url="http://localhost:8080")
    provider = InstanceSandboxProvider(active, sandbox, app_config=AppConfig(sandbox={"use": "deerflow.sandbox.local.local_sandbox_provider:LocalSandboxProvider"}), skill_revision="synthetic-test")
    monkeypatch.setattr("deerflow.agent_instances.runtime.prepare_environment", AsyncMock(return_value=provider))

    frames = await run_and_read(run_agent, manager, record, RunContext(checkpointer=None, event_store=None, agent_execution=active), thread_incarnation=active.thread_incarnation)
    assert "".join(arrived([frame("messages", data) for data in frames])) == "Done"
    assert len(frames) == 3


@pytest.mark.asyncio
async def test_a_run_of_a_persons_own_chat_notes_nothing():
    from deerflow.runtime.runs.manager import RunManager
    from deerflow.runtime.runs.worker import RunContext, run_agent

    manager = RunManager()
    record = await manager.create_or_reject("own-chat", "lead_agent")
    frames = await run_and_read(run_agent, manager, record, RunContext(checkpointer=None, event_store=None))
    assert len(frames) == 3 and all(LIVE_CONTENT_KEY not in data[1] for data in frames)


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
