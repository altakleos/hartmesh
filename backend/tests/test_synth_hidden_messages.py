"""No route returns the memory or the reminders the model was given on a synth's thread.

The checkpoint holds the memory as one hidden message beside the conversation, and the host's reminders.
Many people read a synth's thread and only the owner reads the memory, so a read of the thread leaves them out.
The same reads of an ordinary chat are unchanged, which these tests also show: they are the control.
"""

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from test_thread_messages_page import _make_app, _put_message
from test_threads_router import (
    _build_thread_app,
    _patch_checkpoint_state_builder,  # noqa: F401 -- autouse fixture
    _write_checkpoint,
)

from app.gateway.agent_conversations import _chunk_without_context, guard_response
from app.gateway.routers import runs, thread_runs, threads
from deerflow.agent_instances.hidden_context import is_hidden_context, without_hidden_context
from deerflow.persistence.thread_meta.memory import THREADS_NS
from deerflow.runtime.events.store.memory import MemoryRunEventStore

THREAD = "thread-1"
MEMORY_TEXT = "<memory>This is what you have learned. Ana's salary is secret.</memory>"
REMINDER_KWARGS = {"hide_from_ui": True, "dynamic_context_reminder": True}


def checkpoint_messages():
    return [
        SystemMessage(content="Current date: 2026-12-01", id="m1", additional_kwargs={**REMINDER_KWARGS, "reminder_date": "2026-12-01"}),
        HumanMessage(content=MEMORY_TEXT, id="m1__memory", additional_kwargs=dict(REMINDER_KWARGS)),
        HumanMessage(content="Hello", id="m1__user"),
        AIMessage(content="Hi, how can I help?", id="a1"),
    ]


def marker(app):
    """What ``admit_request`` does for a request that reaches a synth's thread, by a header the test sends."""

    @app.middleware("http")
    async def synth_thread(request, call_next):
        if request.headers.get("x-synth-thread"):
            request.state.agent_conversation_thread_id = request.headers["x-synth-thread"]
        return await call_next(request)

    return app


def ids(messages):
    return [message["id"] for message in messages]


def test_the_memory_and_the_reminders_are_recognized_wherever_a_message_sits():
    memory = {"type": "human", "id": "m1__memory", "content": "x", "additional_kwargs": {}}
    reminder = {"type": "system", "id": "m1", "content": "x", "additional_kwargs": {"dynamic_context_reminder": True}}
    row = {"event_type": "llm.human.input", "seq": 4, "content": memory}
    plain = {"type": "human", "id": "m2", "content": "Hello", "additional_kwargs": {"hide_from_ui": True}}
    assert [is_hidden_context(item) for item in (memory, reminder, row, plain, "text", None)] == [True, True, True, False, False, False]
    nested = {"values": {"messages": [plain, memory, reminder]}, "checkpoints": [{"messages": [row, plain]}], "title": "T"}
    assert without_hidden_context(nested) == {"values": {"messages": [plain]}, "checkpoints": [{"messages": [plain]}], "title": "T"}


def test_state_history_and_the_thread_leave_the_memory_out_of_a_synths_thread():
    app, store, checkpointer = _build_thread_app()
    marker(app)
    store.put(THREADS_NS, THREAD, {"thread_id": THREAD, "user_id": None, "metadata": {}})
    asyncio.run(_write_checkpoint(checkpointer, THREAD, "00000000-0000-0000-0000-000000000001", checkpoint_messages(), step=1))
    seen = {}
    with TestClient(app) as client:
        for synth in (False, True):
            headers = {"x-synth-thread": THREAD} if synth else {}
            state = client.get(f"/api/threads/{THREAD}/state", headers=headers)
            history = client.post(f"/api/threads/{THREAD}/history", json={"limit": 5}, headers=headers)
            thread = client.get(f"/api/threads/{THREAD}", headers=headers)
            assert (state.status_code, history.status_code, thread.status_code) == (200, 200, 200), (state.text, history.text, thread.text)
            seen[synth] = (ids(state.json()["values"]["messages"]), ids(history.json()[0]["values"]["messages"]), ids(thread.json()["values"]["messages"]))
            assert (MEMORY_TEXT in state.text, MEMORY_TEXT in history.text, MEMORY_TEXT in thread.text) == (not synth,) * 3
    assert seen[False] == (["m1", "m1__memory", "m1__user", "a1"],) * 3
    assert seen[True] == (["m1__user", "a1"],) * 3


def hidden_rows(store):
    async def seed():
        await _put_message(store, "run-1", "human", "m1__user")
        await store.put(
            thread_id=THREAD,
            run_id="run-1",
            event_type="llm.human.input",
            category="message",
            content={"type": "human", "id": "m1__memory", "content": MEMORY_TEXT, "additional_kwargs": dict(REMINDER_KWARGS)},
            metadata={"caller": "lead_agent"},
        )
        await store.put(
            thread_id=THREAD, run_id="run-1", event_type="llm.human.input", category="message", content={"type": "system", "id": "m1", "content": "Current date", "additional_kwargs": dict(REMINDER_KWARGS)}, metadata={"caller": "lead_agent"}
        )
        await _put_message(store, "run-1", "ai", "a1")

    asyncio.run(seed())


def test_the_message_feeds_of_a_synths_thread_leave_the_memory_out(monkeypatch):
    store = MemoryRunEventStore()
    hidden_rows(store)
    app = marker(_make_app(store))
    app.include_router(runs.router)
    seen = {}
    with TestClient(app) as client:
        for synth in (False, True):
            headers = {"x-synth-thread": THREAD} if synth else {}
            page = client.get(f"/api/threads/{THREAD}/messages/page?limit=10", headers=headers)
            assert page.status_code == 200, page.text
            seen[synth] = [row["content"]["id"] for row in page.json()["data"]]
            assert (MEMORY_TEXT in page.text) is (not synth)
    assert seen[False] == ["m1__user", "m1__memory", "m1", "a1"] and seen[True] == ["m1__user", "a1"]


def test_the_message_list_of_a_synths_thread_leaves_the_memory_out():
    store = MemoryRunEventStore()
    hidden_rows(store)
    app = marker(_make_app(store))
    with TestClient(app) as client:
        everything = client.get(f"/api/threads/{THREAD}/messages?limit=10")
        synths = client.get(f"/api/threads/{THREAD}/messages?limit=10", headers={"x-synth-thread": THREAD})
    assert MEMORY_TEXT in everything.text and MEMORY_TEXT not in synths.text
    assert "m1__user" in synths.text and "a1" in synths.text


def test_the_messages_of_a_run_leave_the_memory_out_through_either_route(monkeypatch):
    from app.gateway import agent_conversations
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunEventStore()
    hidden_rows(store)
    app = _make_app(store)
    app.include_router(runs.router)
    app.state.run_store = MemoryRunStore()
    asyncio.run(app.state.run_store.put("run-1", thread_id=THREAD, user_id=None, status="success"))

    async def synth_thread(request, thread_id):
        request.state.agent_conversation_thread_id = thread_id
        return True

    monkeypatch.setattr(agent_conversations, "require_conversation", synth_thread)
    # The runs router holds its own name for the gate.
    monkeypatch.setattr(runs, "require_conversation", synth_thread)
    with TestClient(app) as client:
        answer = client.get("/api/runs/run-1/messages")
    assert answer.status_code == 200, answer.text
    assert MEMORY_TEXT not in answer.text and "m1__user" in answer.text


def frame(event, data, *, event_id="1"):
    return f"event: {event}\ndata: {json.dumps(data)}\nid: {event_id}\n\n"


@pytest.mark.parametrize("event", ["values", "updates", "checkpoints", "debug", "tasks"])
def test_every_frame_of_a_synths_stream_leaves_the_memory_out(event):
    state = {"messages": [message.model_dump() for message in checkpoint_messages()]}
    data = state if event == "values" else {"DynamicContextMiddleware.before_agent": state} if event == "updates" else {"values": state, "next": []}
    cleaned = _chunk_without_context(frame(event, data))
    assert MEMORY_TEXT not in cleaned and "Current date" not in cleaned
    assert "m1__user" in cleaned and "a1" in cleaned
    assert cleaned.startswith(f"event: {event}\ndata: ") and cleaned.endswith("\nid: 1\n\n")


def test_a_message_frame_that_is_a_hidden_message_is_dropped_whole_and_the_frames_around_it_stay():
    """A message frame is a pair, the message and where it came from: half a pair is no frame."""
    hidden = {"type": "human", "id": "m1__memory", "content": MEMORY_TEXT, "additional_kwargs": dict(REMINDER_KWARGS)}
    chunk = {"type": "AIMessageChunk", "content": "Hi", "id": "a1", "additional_kwargs": {}}
    meta = {"langgraph_node": "model"}
    assert _chunk_without_context(frame("messages", [hidden, meta])) is None
    assert _chunk_without_context(frame("messages", [hidden, meta]).encode()) is None
    assert _chunk_without_context(frame("messages", [hidden, meta]) + frame("messages", [chunk, meta], event_id="2")) == frame("messages", [chunk, meta], event_id="2")


def test_a_frame_with_nothing_hidden_and_a_message_chunk_arrive_unchanged():
    chunk = frame("messages", [{"type": "AIMessageChunk", "content": "Hi", "id": "a1", "additional_kwargs": {}}, {"langgraph_node": "model"}])
    assert _chunk_without_context(chunk) is chunk
    assert _chunk_without_context(": heartbeat\n\n") == ": heartbeat\n\n"
    assert _chunk_without_context(b"event: end\ndata: null\n\n") == b"event: end\ndata: null\n\n"


@pytest.mark.asyncio
async def test_the_stream_of_a_synths_thread_is_cleaned_as_it_is_sent_and_a_stream_of_another_thread_is_not():
    state = {"messages": [message.model_dump() for message in checkpoint_messages()]}

    async def body():
        yield frame("values", state)
        yield frame("end", None).encode()

    def response():
        return SimpleNamespace(headers={"content-type": "text/event-stream"}, body_iterator=body())

    async def read(thread):
        request = SimpleNamespace(state=SimpleNamespace(agent_conversation_thread_id=thread), scope={})
        from app.gateway import agent_conversations

        async def allowed(request, thread_id):
            return True

        original = agent_conversations.require_conversation
        agent_conversations.require_conversation = allowed
        try:
            return [chunk async for chunk in guard_response(request, response()).body_iterator]
        finally:
            agent_conversations.require_conversation = original

    synth, ordinary = await read(THREAD), await read(None)
    assert MEMORY_TEXT not in "".join(c.decode() if isinstance(c, bytes) else c for c in synth)
    assert ordinary[0] == frame("values", state) and MEMORY_TEXT in ordinary[0]
    assert synth[1] == frame("end", None).encode()


def test_a_synths_export_leaves_the_memory_out(monkeypatch):
    from app.gateway import agent_conversations, transcript

    messages = [{"type": "human", "id": "m1__user", "content": "Hello", "additional_kwargs": {}}, {"type": "ai", "id": "a1", "content": "Hi", "additional_kwargs": {}}]
    hidden = [{"type": "human", "id": "m1__memory", "content": MEMORY_TEXT, "additional_kwargs": dict(REMINDER_KWARGS)}, {"type": "system", "id": "m1", "content": "Current date", "additional_kwargs": dict(REMINDER_KWARGS)}]
    snapshot = SimpleNamespace(values={"messages": [], "title": "T"}, config={"configurable": {"checkpoint_id": "c"}})

    class Accessor:
        async def aget(self, config):
            return snapshot

    async def feed(*args, **kwargs):
        return [*messages, *hidden]

    async def inspection(scope, thread_id, *, user_id=None):
        return SimpleNamespace() if thread_id == "synth" else None

    monkeypatch.setattr(transcript, "feed_messages", feed)
    monkeypatch.setattr(transcript, "build_checkpoint_state_accessor", lambda *args, **kwargs: (Accessor(), {}))
    monkeypatch.setattr(transcript, "get_run_event_store", lambda scope: None)
    monkeypatch.setattr(transcript, "get_run_manager", lambda scope: None)
    monkeypatch.setattr(agent_conversations, "inspection_for_read", inspection)
    snapshot.values["messages"] = hidden[:1] + [{"type": "human", "id": "m1__user", "content": "Hello", "additional_kwargs": {}}]
    synth = asyncio.run(transcript.read_conversation(SimpleNamespace(), "synth", None, user_id="bob"))
    ordinary = asyncio.run(transcript.read_conversation(SimpleNamespace(), "ordinary", None, user_id="bob"))
    assert ids(synth.messages) == ["m1__user", "a1"]
    assert "m1__memory" in ids(ordinary.messages)
    assert threads and thread_runs
