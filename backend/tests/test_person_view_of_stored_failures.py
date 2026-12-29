"""What a person reads of failures an earlier release stored with the model provider's own words.

Before the product's model handler, DeerFlow's handler left a failed call's ``str(exc)`` in the
fallback message's ``additional_kwargs`` (``error_detail``) beside the client's class
(``error_type``), and, for a failure it could not classify, in the message itself ("LLM request
failed: ..."). Such text can quote a masked key. A session other than an administrator's reads
neither; an administrator's session and the stored rows keep them.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from _router_auth_helpers import make_authed_test_app
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage
from test_thread_messages_page import _make_app
from test_threads_router import _PermissiveThreadMetaStore, _ThreadTestRunManager

from app.gateway.auth.models import User
from app.gateway.person_view_of_errors import person_view_of_run_error
from app.gateway.routers import thread_runs, threads
from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware
from deerflow.models.call_failures import UNANSWERED, person_view_of_messages, person_view_of_subagent_error
from deerflow.runtime.events.store.memory import MemoryRunEventStore

MASKED = "sk-proj-****************************abcd"
WORDS = f"Incorrect API key provided: {MASKED}. You can find your API key at the company's page."
CLASS = "ExampleCorpAuthenticationError"
NEW_SENTENCE = "large did not accept this message. Change it, choose another model, or start a new chat."
EARLIER_SENTENCE = "large did not accept this message. Change it and send it again."


@pytest.mark.parametrize("stored", [NEW_SENTENCE, EARLIER_SENTENCE])
def test_a_stored_refusal_is_read_as_written_in_either_wording(stored):
    assert person_view_of_run_error(stored, administrator=False) == stored
    assert person_view_of_subagent_error(stored) == stored


@pytest.mark.parametrize("field", [["string", "null"], {"kind": "number"}, "task_failed"])
def test_nested_tool_schema_is_returned_intact(field):
    message = AIMessage(content="", tool_calls=[{"id": "1", "name": "save_schema", "args": {"type": field, "error": "validation"}}])
    assert person_view_of_messages(message.model_dump()) == message.model_dump()


class ExampleCorpAuthenticationError(Exception):
    """A client's error: its text is the model provider's own words."""


def stored_fallback(reason: str) -> AIMessage:
    """The fallback message DeerFlow's own handler built in the earlier release."""
    handler = LLMErrorHandlingMiddleware.__new__(LLMErrorHandlingMiddleware)
    return handler._build_user_fallback_message(ExampleCorpAuthenticationError(f"Error code: 401 - {WORDS}"), reason)


def current_fallback() -> AIMessage:
    """The message the product's handler writes now: its sentence, kind and fixed type."""
    marks = {"deerflow_error_fallback": True, "error_type": "model_failure", "error_reason": "rejected_request", "error_detail": NEW_SENTENCE, "error_model": "large"}
    return AIMessage(content=NEW_SENTENCE, additional_kwargs=marks)


def failed_task(error: str):
    """The tool message the task tool writes when its subagent failed with *error*."""
    from deerflow.tools.builtins.task_tool import _task_result_command

    return _task_result_command(tool_call_id="call-1", status="failed", error=error).update["messages"][0]


def assert_task_read_as(role: str, messages: list[dict]) -> None:
    """The subagent's error was its own fallback message's text: DeerFlow's unclassified form, in the earlier release."""
    (task,) = [message for message in messages if isinstance(message, dict) and message.get("type") == "tool"]
    if role == "admin":
        assert task["content"].startswith("Task failed. Error: LLM request failed: ") and MASKED in task["additional_kwargs"]["subagent_error"]
        return
    assert task["content"] == "Task failed." and task["additional_kwargs"]["subagent_error"] == "Task failed."
    assert task["additional_kwargs"]["subagent_status"] == "failed"


def user(role: str):
    return lambda: User(email=f"{role}@example.com", password_hash="x", system_role=role, id=uuid4())


def leaks(body: str) -> list[str]:
    return [found for found in (MASKED, "Incorrect API key provided", CLASS, "LLM request failed") if found in body]


def the_ai_messages(messages: list[dict]) -> list[dict]:
    return [message for message in messages if isinstance(message, dict) and message.get("type") == "ai"]


def assert_read_as(role: str, body: str, messages: list[dict]) -> None:
    assert_task_read_as(role, messages)
    auth, generic, current = the_ai_messages(messages)
    if role == "admin":
        assert leaks(body) == [MASKED, "Incorrect API key provided", CLASS, "LLM request failed"]
        assert auth["additional_kwargs"]["error_type"] == CLASS and WORDS in auth["additional_kwargs"]["error_detail"]
        assert generic["content"].startswith("LLM request failed: ")
        assert current["additional_kwargs"].items() >= current_fallback().additional_kwargs.items()
        return
    assert leaks(body) == []
    for message in (auth, generic, current):
        kept = message["additional_kwargs"]
        assert "error_detail" not in kept
        if message is current:
            assert kept["error_type"] == "model_failure"
        else:
            assert "error_type" not in kept
        # What the page reads a failure by stays: the mark and the kind.
        assert kept["deerflow_error_fallback"] is True and kept["error_reason"]
    # DeerFlow's fixed sentence says nothing of the provider; its unclassified one quoted it.
    assert auth["content"].startswith("The configured LLM provider rejected the request")
    assert generic["content"] == UNANSWERED
    assert current["content"] == NEW_SENTENCE and current["additional_kwargs"]["error_model"] == "large"


def seeded_events() -> MemoryRunEventStore:
    store = MemoryRunEventStore()

    async def seed():
        await store.put(thread_id="thread-1", run_id="run-1", event_type="llm.human.input", category="message", content={"type": "human", "id": "h-1", "content": "hi", "additional_kwargs": {}}, metadata={"caller": "lead_agent"})
        for message_id, message in (("ai-auth", stored_fallback("auth")), ("ai-generic", stored_fallback("generic")), ("ai-current", current_fallback())):
            await store.put(thread_id="thread-1", run_id="run-1", event_type="llm.ai.response", category="message", content={**message.model_dump(), "id": message_id}, metadata={"caller": "lead_agent"})
        task = failed_task(stored_fallback("generic").content)
        await store.put(thread_id="thread-1", run_id="run-1", event_type="llm.tool.result", category="message", content={**task.model_dump(), "id": "tool-1"}, metadata={"caller": "lead_agent"})

    asyncio.run(seed())
    return store


def message_app(role: str, store: MemoryRunEventStore):
    """The thread-runs routes over *store*, as ``_make_app`` builds them, for a session of *role*."""
    app = make_authed_test_app(user_factory=user(role))
    built = _make_app(store)
    app.include_router(thread_runs.router)
    for name in ("run_event_store", "run_manager", "feedback_repo"):
        setattr(app.state, name, getattr(built.state, name))
    return app


@pytest.mark.parametrize("role", ["user", "admin"])
def test_the_thread_page_gives_a_person_no_stored_words_of_a_failed_call(role):
    app = message_app(role, seeded_events())
    with TestClient(app) as client:
        response = client.get("/api/threads/thread-1/messages/page?limit=50")

    assert response.status_code == 200, response.text
    assert_read_as(role, response.text, [row["content"] for row in response.json()["data"]])


@pytest.mark.parametrize("role", ["user", "admin"])
def test_a_runs_messages_give_a_person_no_stored_words_of_a_failed_call(role, monkeypatch):
    monkeypatch.setattr(thread_runs, "_require_run_visible_to_scope", AsyncMock(return_value=None))
    app = message_app(role, seeded_events())
    with TestClient(app) as client:
        response = client.get("/api/threads/thread-1/runs/run-1/messages?limit=50")

    assert response.status_code == 200, response.text
    assert_read_as(role, response.text, [row["content"] for row in response.json()["data"]])


def thread_app(role: str):
    app = make_authed_test_app(user_factory=user(role))
    from langgraph.checkpoint.memory import InMemorySaver

    app.state.store = None
    app.state.checkpointer = InMemorySaver()
    app.state.run_manager = _ThreadTestRunManager()
    app.state.run_event_store = MemoryRunEventStore()
    from langgraph.store.memory import InMemoryStore

    app.state.thread_store = _PermissiveThreadMetaStore(InMemoryStore())
    app.include_router(threads.router)
    return app


def checkpoint_snapshot():
    failures = [("ai-auth", stored_fallback("auth")), ("ai-generic", stored_fallback("generic")), ("ai-current", current_fallback())]
    messages = [HumanMessage(content="hi", id="h-1"), *(message.model_copy(update={"id": message_id}) for message_id, message in failures), failed_task(stored_fallback("generic").content)]
    return SimpleNamespace(
        config={"configurable": {"checkpoint_id": "cp-1"}},
        parent_config={},
        metadata={"writes": {"model": {"messages": messages[1:]}}},
        values={"title": "A failed call", "messages": messages},
        created_at="2026-12-01T00:00:00Z",
        next=(),
        tasks=(),
    )


@pytest.mark.parametrize("role", ["user", "admin"])
def test_the_thread_state_gives_a_person_no_stored_words_of_a_failed_call(role):
    snapshot = checkpoint_snapshot()
    accessor = SimpleNamespace(aget=AsyncMock(return_value=snapshot))
    with patch.object(threads, "build_thread_checkpoint_state_accessor", AsyncMock(return_value=(accessor, {}))), TestClient(thread_app(role)) as client:
        response = client.get("/api/threads/thread-1/state")

    assert response.status_code == 200, response.text
    assert_read_as(role, response.text, response.json()["values"]["messages"])


@pytest.mark.parametrize("role", ["user", "admin"])
def test_a_runs_stream_gives_a_person_no_stored_words_of_an_earlier_failed_call(role):
    """A new run's state frames carry the thread's earlier messages, the failed call's among them."""
    import json

    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.schemas import RunStatus
    from deerflow.runtime.stream_bridge import MemoryStreamBridge

    class Request:
        headers: dict[str, str] = {}
        state = SimpleNamespace(user=user(role)(), auth_source=None)

        async def is_disconnected(self) -> bool:
            return False

    snapshot = checkpoint_snapshot()
    values = {"messages": [message.model_dump() for message in snapshot.values["messages"]]}

    async def stream() -> list[str]:
        bridge = MemoryStreamBridge()
        record = SimpleNamespace(run_id="run-2", thread_id="thread-1", status=RunStatus.running, on_disconnect="continue")
        frames: list[str] = []

        async def collect():
            async for frame in sse_consumer(bridge, record, Request(), SimpleNamespace(), apply_on_disconnect=False):
                frames.append(frame)

        collector = asyncio.create_task(collect())
        await asyncio.sleep(0)
        await bridge.publish(record.run_id, "values", values)
        # The task tool's progress event for a subagent that failed, as it is streamed.
        await bridge.publish(record.run_id, "custom", {"type": "task_failed", "task_id": "call-1", "error": stored_fallback("generic").content})
        await bridge.publish_end(record.run_id)
        await asyncio.wait_for(collector, timeout=10)
        return frames

    frames = asyncio.run(stream())
    (frame,) = [frame for frame in frames if frame.startswith("event: values")]
    data = json.loads(next(line[5:] for line in frame.split("\n") if line.startswith("data:")))
    assert_read_as(role, frame, data["messages"])
    (progress,) = [frame for frame in frames if frame.startswith("event: custom")]
    error = json.loads(next(line[5:] for line in progress.split("\n") if line.startswith("data:")))["error"]
    if role == "admin":
        assert error.startswith("LLM request failed: ") and MASKED in error
    else:
        assert error == "Task failed."


@pytest.mark.parametrize("role", ["user", "admin"])
def test_the_thread_history_gives_a_person_no_stored_words_of_a_failed_call(role):
    snapshot = checkpoint_snapshot()
    accessor = SimpleNamespace(ahistory=AsyncMock(return_value=[snapshot]))
    with patch.object(threads, "build_thread_checkpoint_state_accessor", AsyncMock(return_value=(accessor, {}))), TestClient(thread_app(role)) as client:
        response = client.post("/api/threads/thread-1/history", json={"limit": 1})

    assert response.status_code == 200, response.text
    assert_read_as(role, response.text, response.json()[0]["values"]["messages"])


def transcript_app(monkeypatch, role: str):
    """A conversation whose failed calls are in the journal and, one of them only, in the checkpoint."""
    import test_transcript

    monkeypatch.setattr(test_transcript, "CALLER", user(role)())
    app, store, checkpointer = test_transcript._app(monkeypatch, {"thread-1": str(test_transcript.CALLER.id)})

    async def seed():
        await test_transcript._journal(app, "run-1", {"type": "human", "id": "h-1", "content": "hi"})
        await test_transcript._journal(app, "run-1", {**stored_fallback("generic").model_dump(), "id": "ai-generic"})
        late = stored_fallback("generic").model_copy(update={"id": "ai-late"})
        await test_transcript._seed(store, checkpointer, "thread-1", [HumanMessage(id="h-1", content="hi"), late])

    asyncio.run(seed())
    return app


@pytest.mark.parametrize("role", ["user", "admin"])
def test_a_transcript_download_gives_a_person_no_stored_words_of_a_failed_call(role, monkeypatch):
    with TestClient(transcript_app(monkeypatch, role)) as client:
        response = client.get("/api/threads/thread-1/export", params={"format": "json"})

    assert response.status_code == 200, response.text
    texts = [message["content"] for message in response.json()["messages"]]
    assert len(texts) == 3 and texts[0] == "hi"
    if role == "admin":
        assert all(text.startswith("LLM request failed: ") and MASKED in text for text in texts[1:])
        return
    assert leaks(response.text) == [] and texts[1:] == [UNANSWERED, UNANSWERED]


def test_a_conversation_copied_to_travel_carries_no_stored_words_of_a_failed_call(monkeypatch):
    """A person's data export and a shared snapshot read the conversation to copy it elsewhere,
    whoever asked: an administrator's export or publication travels to people too."""
    import json

    import test_transcript

    from app.gateway import transcript

    app = transcript_app(monkeypatch, "admin")
    conversation = asyncio.run(transcript.read_conversation(SimpleNamespace(app=app), "thread-1", {}, user_id=str(test_transcript.CALLER.id)))

    document = transcript.transcript_json(title=conversation.title, thread_id="thread-1", created_at=None, messages=conversation.messages, exported_at=transcript.datetime.now(transcript.UTC))
    assert leaks(json.dumps(conversation.messages)) == [] and leaks(document) == []
    assert [message["content"] for message in json.loads(document)["messages"]] == ["hi", UNANSWERED, UNANSWERED]


@pytest.mark.parametrize("role", ["user", "admin"])
def test_search_gives_a_person_no_stored_words_of_a_failed_call(role):
    """Snippets and the messages around a hit are read through the corpus's projection.

    The index may hold the stored words; a hit is shown only when the projected text still holds
    the query, so a person's search for them finds nothing.
    """
    from deerflow_extension_api.search import SearchThread

    from app.gateway.search_corpus import GatewaySearchCorpus

    request = SimpleNamespace(state=SimpleNamespace(user=user(role)(), auth_source=None))
    corpus = GatewaySearchCorpus(None, None, None, "owner", request=request)
    thread = SearchThread("thread-1", "first", "A failed call", "2026-12-01T00:00:00Z")
    row = {"run_id": "run-1", "seq": 2, "created_at": "2026-12-01T00:00:00Z", "content": {**stored_fallback("generic").model_dump(), "id": "ai-generic"}, "metadata": {"caller": "lead_agent"}}

    found = corpus.project(thread, row)

    assert found is not None and found.role == "assistant"
    if role == "admin":
        assert found.text.startswith("LLM request failed: ") and MASKED in found.text
    else:
        assert found.text == UNANSWERED


def test_a_conversation_shared_from_now_on_freezes_what_a_person_reads(monkeypatch):
    """A snapshot is frozen at publishing and read by anyone it is shared with, whoever published it."""
    import inspect

    from fastapi import HTTPException

    from app.gateway import snapshot_publication, transcript

    default = inspect.signature(transcript.read_conversation).parameters["administrator"].default
    asked = []

    async def recording(scope, thread_id, record, **kwargs):
        asked.append(kwargs.get("administrator", default))
        return None

    store = SimpleNamespace(get=AsyncMock(return_value={"thread_id": "thread-1"}))
    monkeypatch.setattr(snapshot_publication, "get_thread_store", lambda request: store)
    monkeypatch.setattr(snapshot_publication, "acting_user_id", lambda request: "owner")
    monkeypatch.setattr(snapshot_publication, "read_conversation", recording)
    request = SimpleNamespace(state=SimpleNamespace(user=user("admin")(), auth_source=None))

    with pytest.raises(HTTPException) as refused:
        asyncio.run(snapshot_publication.prepare(request, "thread-1", ("conversation", "owner")))

    assert refused.value.detail["code"] == "conversation-empty"
    assert asked == [False]


def test_a_failed_calls_text_blocks_read_as_the_sentence_and_other_blocks_stay():
    from deerflow.models.call_failures import person_view_of_messages

    image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
    stored = {"type": "ai", "content": [{"type": "text", "text": f"LLM request failed: {WORDS}"}, image], "additional_kwargs": {"deerflow_error_fallback": True, "error_reason": "generic", "error_detail": WORDS}}

    viewed = person_view_of_messages(stored)

    assert viewed["content"] == [{"type": "text", "text": UNANSWERED}, image]
    assert stored["content"][0]["text"].startswith("LLM request failed: ")
