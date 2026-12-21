"""The /events route forwards task_id + after_seq to the store (#3779).

The subtask card pages through one subagent task's persisted steps via these
query params; this locks the wiring so a rename/typo can't silently drop them
(which would make reload backfill fetch the whole run again, or nothing).
"""

import hashlib
from types import SimpleNamespace
from unittest import mock

import pytest
from langchain_core.messages import HumanMessage

from deerflow.agents.middlewares.dynamic_context_middleware import DynamicContextMiddleware
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.runtime.journal import RunJournal


class _ModelRequestFake:
    """Minimal ModelRequest stand-in for the wrap_model_call hooks."""

    def __init__(self, messages, runtime):
        self.messages = list(messages)
        self.runtime = runtime

    def override(self, **kwargs):
        return _ModelRequestFake(kwargs.get("messages", self.messages), self.runtime)


@pytest.mark.anyio
async def test_list_run_events_forwards_task_id_and_after_seq():
    from app.gateway.routers.thread_runs import list_run_events

    calls: dict = {}

    class FakeStore:
        async def list_events(self, thread_id, run_id, *, event_types=None, task_id=None, limit=500, after_seq=None, user_id=None):
            calls.update(thread_id=thread_id, run_id=run_id, event_types=event_types, task_id=task_id, limit=limit, after_seq=after_seq, user_id=user_id)
            return [{"seq": 1, "event_type": "subagent.step"}]

    class FakeState:
        run_event_store = FakeStore()

    class FakeApp:
        state = FakeState()

    class FakeRequest:
        app = FakeApp()
        _deerflow_test_bypass_auth = True
        cookies: dict = {}
        headers: dict = {}

    result = await list_run_events(
        thread_id="t1",
        run_id="r1",
        request=FakeRequest(),
        event_types="subagent.start,subagent.step,subagent.end",
        task_id="task-A",
        limit=500,
        after_seq=7,
    )

    assert result == [{"seq": 1, "event_type": "subagent.step"}]
    assert calls["task_id"] == "task-A"
    assert calls["after_seq"] == 7
    assert calls["event_types"] == ["subagent.start", "subagent.step", "subagent.end"]
    assert calls["user_id"] is None


@pytest.mark.anyio
async def test_list_run_events_redacts_historical_run_start_metadata():
    from app.gateway.routers.thread_runs import list_run_events

    stored_row = {
        "seq": 1,
        "event_type": "run.start",
        "metadata": {
            "caller": "lead_agent",
            "auth_token": "legacy-secret",
            "token_usage": 7,
        },
    }

    class FakeStore:
        async def list_events(self, thread_id, run_id, *, event_types=None, task_id=None, limit=500, after_seq=None, user_id=None):
            return [stored_row]

    class FakeState:
        run_event_store = FakeStore()

    class FakeApp:
        state = FakeState()

    class FakeRequest:
        app = FakeApp()
        _deerflow_test_bypass_auth = True
        cookies: dict = {}
        headers: dict = {}

    events = await list_run_events(
        thread_id="legacy-thread",
        run_id="legacy-run",
        request=FakeRequest(),
        event_types=None,
        task_id=None,
        limit=500,
        after_seq=None,
    )

    assert events[0]["metadata"] == {
        "caller": "lead_agent",
        "token_usage": 7,
    }
    assert stored_row["metadata"]["auth_token"] == "legacy-secret"
    assert events[0] is not stored_row


@pytest.mark.anyio
@pytest.mark.parametrize(
    "role, auth_source, reads_provider",
    [("user", None, False), ("admin", None, True), ("admin", "pat", False)],
    ids=["person", "administrator", "administrators-token"],
)
async def test_a_failed_calls_provider_is_read_by_an_administrators_session_alone(monkeypatch, role, auth_source, reads_provider):
    """A person reads the row's name as the model and no provider; the stored event keeps both."""
    from app.gateway.routers import thread_runs

    stored = {"seq": 2, "event_type": "llm.error", "content": "limit_reached", "metadata": {"caller": "lead_agent", "provider": "openai", "model": "model-a", "status_code": 429}}
    unlisted = {"seq": 3, "event_type": "llm.error", "content": "did_not_answer", "metadata": {"provider": "openai", "model": "model-q"}}
    answered = {"seq": 4, "event_type": "llm.ai.response", "content": {}, "metadata": {"provider": "openai", "model": "model-a"}}

    class FakeStore:
        async def list_events(self, thread_id, run_id, *, event_types=None, task_id=None, limit=500, after_seq=None, user_id=None):
            return [stored, unlisted, answered]

    class FakeRequest:
        app = SimpleNamespace(state=SimpleNamespace(run_event_store=FakeStore()))
        state = SimpleNamespace(auth_source=auth_source, user=SimpleNamespace(id="owner-1", system_role=role))
        _deerflow_test_bypass_auth = True
        cookies: dict = {}
        headers: dict = {}

    entries = [SimpleNamespace(name="signed-model", model="model-a"), SimpleNamespace(name="plain-model", model="model-b")]
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(models=entries, row_of=lambda name: name))

    events = await thread_runs.list_run_events(thread_id="t1", run_id="r1", request=FakeRequest(), event_types=None, task_id=None, limit=500, after_seq=None)

    if reads_provider:
        assert [event["metadata"] for event in events[:2]] == [stored["metadata"], unlisted["metadata"]]
    else:
        assert events[0]["metadata"] == {"caller": "lead_agent", "model": "signed-model"}
        assert events[0]["content"] == "did_not_answer"
        # No single listed row offers the model under that id: no model is named.
        assert events[1]["metadata"] == {}
    # An old answer has no recorded choice, even if its identifier now matches one.
    assert events[2]["metadata"] == (answered["metadata"] if reads_provider else {})
    assert answered["metadata"] == {"provider": "openai", "model": "model-a"}
    assert stored["metadata"] == {"caller": "lead_agent", "provider": "openai", "model": "model-a", "status_code": 429}


@pytest.mark.anyio
@pytest.mark.parametrize("role", ["user", "admin"])
async def test_a_person_reads_no_client_class_and_no_stored_words_of_a_failed_call(monkeypatch, role):
    """``error_type`` is the client's exception class, which can name a company; an older row's content is the error's own text.

    A person reads a fixed word for each; an administrator's session and the stored events keep them.
    """
    from app.gateway.routers import thread_runs

    words = "Incorrect API key provided: sk-proj-stand-in-4417. You can find your API key at the company's page."
    # Written before failed calls were stored by their class: the error's text, and no metadata at all.
    older = {"seq": 1, "event_type": "llm.error", "content": words, "metadata": None}
    current = {"seq": 2, "event_type": "llm.error", "content": "key_refused", "metadata": {"caller": "lead_agent", "error_type": "ChatExampleCorpError", "status_code": 401}}
    older_with_metadata = {"seq": 3, "event_type": "llm.error", "content": words, "metadata": {"error_type": "ExampleCorpAPIError"}}

    class FakeStore:
        async def list_events(self, thread_id, run_id, *, event_types=None, task_id=None, limit=500, after_seq=None, user_id=None):
            return [older, current, older_with_metadata]

    class FakeRequest:
        app = SimpleNamespace(state=SimpleNamespace(run_event_store=FakeStore()))
        state = SimpleNamespace(auth_source=None, user=SimpleNamespace(id="owner-1", system_role=role))
        _deerflow_test_bypass_auth = True
        cookies: dict = {}
        headers: dict = {}

    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(models=[], row_of=lambda name: name))

    events = await thread_runs.list_run_events(thread_id="t1", run_id="r1", request=FakeRequest(), event_types=None, task_id=None, limit=500, after_seq=None)

    if role == "admin":
        assert [(event["content"], event["metadata"]) for event in events] == [(words, None), ("key_refused", current["metadata"]), (words, {"error_type": "ExampleCorpAPIError"})]
        return
    # The word the journal itself writes for a failure it cannot read.
    assert [event["content"] for event in events] == ["did_not_answer", "did_not_answer", "did_not_answer"]
    assert [event["metadata"] for event in events] == [None, {"caller": "lead_agent", "error_type": "model_failure"}, {"error_type": "model_failure"}]
    assert "sk-proj" not in repr(events) and "ExampleCorp" not in repr(events)
    # The stored events are unchanged.
    assert (older["content"], current["metadata"]["error_type"]) == (words, "ChatExampleCorpError")


@pytest.mark.anyio
@pytest.mark.parametrize("role", ["user", "admin"])
async def test_a_person_reads_a_runs_error_by_fixed_words_alone(monkeypatch, role):
    """``run.error`` holds ``str(error)`` and the error's class for any error but the model handler's.

    An earlier release wrote a model error that escaped the run so, the provider's words with it; any
    other error is written so still. A person reads fixed words; the handler's own row, a class and
    the model its sentence names, reads as it is; an administrator's session reads every row as stored.
    """
    from app.gateway.routers import thread_runs

    words = "Error code: 401 - Incorrect API key provided: sk-proj-stand-in-4417."
    escaped = {"seq": 1, "event_type": "run.error", "category": "error", "content": words, "metadata": {"error_type": "ExampleCorpAuthenticationError"}}
    other = {"seq": 2, "event_type": "run.error", "category": "error", "content": "could not read /srv/example/settings.yaml", "metadata": {"error_type": "FileNotFoundError"}}
    handled = {"seq": 3, "event_type": "run.error", "category": "error", "content": "rejected_request", "metadata": {"error_type": "ModelCallFailed", "model": "large"}}
    bare = {"seq": 4, "event_type": "run.error", "category": "error", "content": words, "metadata": None}

    class FakeStore:
        async def list_events(self, thread_id, run_id, *, event_types=None, task_id=None, limit=500, after_seq=None, user_id=None):
            return [escaped, other, handled, bare]

    class FakeRequest:
        app = SimpleNamespace(state=SimpleNamespace(run_event_store=FakeStore()))
        state = SimpleNamespace(auth_source=None, user=SimpleNamespace(id="owner-1", system_role=role))
        _deerflow_test_bypass_auth = True
        cookies: dict = {}
        headers: dict = {}

    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(models=[], row_of=lambda name: name))

    events = await thread_runs.list_run_events(thread_id="t1", run_id="r1", request=FakeRequest(), event_types=None, task_id=None, limit=500, after_seq=None)

    if role == "admin":
        assert events == [escaped, other, handled, bare]
        return
    assert [(event["content"], event["metadata"]) for event in events] == [
        ("run_failed", {"error_type": "run_failure"}),
        ("run_failed", {"error_type": "run_failure"}),
        ("rejected_request", {"error_type": "ModelCallFailed", "model": "large"}),
        ("run_failed", {"error_type": "run_failure"}),
    ]
    assert "sk-proj" not in repr(events) and "ExampleCorp" not in repr(events) and "/srv/" not in repr(events)
    assert escaped["content"] == words


@pytest.mark.anyio
@pytest.mark.parametrize("role", ["user", "admin"])
async def test_a_person_reads_a_subagents_failure_by_fixed_words(monkeypatch, role):
    """A subagent's end event keeps its error's own text, and a step keeps its message's text without the mark.

    An earlier release's failed call left the provider's words in both; any other error of a subagent
    still leaves its own. A person reads the product's sentence as written and fixed words otherwise.
    """
    from app.gateway.routers import thread_runs
    from deerflow.models.call_failures import UNANSWERED

    words = "LLM request failed: Error code: 401 - Incorrect API key provided: sk-proj-stand-in-4417."
    failed = {"seq": 1, "event_type": "subagent.end", "category": "subagent", "content": {"task_id": "call-1", "status": "failed", "error": words}, "metadata": {"task_id": "call-1"}}
    step = {"seq": 2, "event_type": "subagent.step", "category": "subagent", "content": {"task_id": "call-2", "message_index": 0, "kind": "ai", "text": words, "truncated": False, "tool_calls": []}, "metadata": {"task_id": "call-2"}}
    timed_out = {"seq": 3, "event_type": "subagent.end", "category": "subagent", "content": {"task_id": "call-3", "status": "timed_out", "error": "could not read /srv/example/settings.yaml"}, "metadata": {}}
    told = {"seq": 4, "event_type": "subagent.end", "category": "subagent", "content": {"task_id": "call-4", "status": "failed", "error": UNANSWERED}, "metadata": {}}

    class FakeStore:
        async def list_events(self, thread_id, run_id, *, event_types=None, task_id=None, limit=500, after_seq=None, user_id=None):
            return [failed, step, timed_out, told]

    class FakeRequest:
        app = SimpleNamespace(state=SimpleNamespace(run_event_store=FakeStore()))
        state = SimpleNamespace(auth_source=None, user=SimpleNamespace(id="owner-1", system_role=role))
        _deerflow_test_bypass_auth = True
        cookies: dict = {}
        headers: dict = {}

    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(models=[], row_of=lambda name: name))

    events = await thread_runs.list_run_events(thread_id="t1", run_id="r1", request=FakeRequest(), event_types=None, task_id=None, limit=500, after_seq=None)

    if role == "admin":
        assert events == [failed, step, timed_out, told]
        return
    assert [event["content"].get("error") for event in events] == ["Task failed.", None, "Task timed out.", UNANSWERED]
    assert events[1]["content"]["text"] == UNANSWERED
    assert "sk-proj" not in repr(events) and "/srv/" not in repr(events)


def test_a_model_id_two_rows_call_names_no_row_to_a_person():
    """Two rows whose entries send the same model id: which one failed cannot be told, so ``model`` is left out."""
    from deerflow.models.call_failures import person_view_of_run_events

    entries = [SimpleNamespace(name="first", model="shared-id"), SimpleNamespace(name="first~key", model="shared-id"), SimpleNamespace(name="second", model="shared-id"), SimpleNamespace(name="own", model="own-id")]
    config = SimpleNamespace(models=entries, row_of=lambda name: name.split("~")[0])
    stored = [
        {"event_type": "llm.error", "content": "limit_reached", "metadata": {"provider": "signed", "model": "shared-id"}},
        {"event_type": "llm.error", "content": "limit_reached", "metadata": {"provider": "signed", "model": "own-id"}},
    ]

    viewed = person_view_of_run_events(stored, config)

    assert [event["metadata"] for event in viewed] == [{}, {"model": "own"}]


@pytest.mark.parametrize("run_id", ["run.1", "a%20b", "%2e%2e"])
@pytest.mark.parametrize("route", ["events", "messages", "workspace-changes"])
def test_run_scoped_reads_of_a_noncanonical_run_id_on_jsonl_match_the_memory_store(tmp_path, route, run_id):
    """The URL's run_id reaches the event store unvalidated; JSONL must answer it as an unknown run, not a 500."""
    from _router_auth_helpers import make_authed_test_app
    from fastapi.testclient import TestClient

    from app.gateway.routers import thread_runs
    from deerflow.runtime.events.store.jsonl import JsonlRunEventStore

    def get(store):
        app = make_authed_test_app()
        app.include_router(thread_runs.router)
        app.state.run_event_store = store
        with TestClient(app, raise_server_exceptions=False) as client:
            return client.get(f"/api/threads/t1/runs/{run_id}/{route}")

    jsonl = get(JsonlRunEventStore(tmp_path))
    memory = get(MemoryRunEventStore())

    assert (jsonl.status_code, jsonl.json()) == (200, memory.json())


@pytest.mark.parametrize(("role", "failures_listed"), [("user", ["did_not_answer"]), ("admin", ["limit_reached", "did_not_answer"])])
def test_a_failure_marked_for_administrators_is_listed_to_them_alone(role, failures_listed):
    """A person reads nothing of a key the journal marked; an administrator reads it, and both read the rest."""
    import asyncio
    from uuid import uuid4

    from _router_auth_helpers import make_authed_test_app
    from fastapi.testclient import TestClient

    from app.gateway.auth.models import User
    from app.gateway.routers import thread_runs

    store = MemoryRunEventStore()

    async def record() -> None:
        await store.put(thread_id="t1", run_id="r1", event_type="llm.error", category="trace", content="limit_reached", metadata={"provider": "signed", "model": "model-asked", "administrators_only": True})
        await store.put(thread_id="t1", run_id="r1", event_type="llm.error", category="trace", content="did_not_answer", metadata={"provider": "signed", "model": "model-asked"})
        await store.put(thread_id="t1", run_id="r1", event_type="llm.ai.response", category="message", content={"type": "ai", "content": "hello"})

    asyncio.run(record())
    app = make_authed_test_app(user_factory=lambda: User(email="person@example.com", password_hash="x", system_role=role, id=uuid4()))
    app.include_router(thread_runs.router)
    app.state.run_event_store = store

    with TestClient(app) as client:
        listed = client.get("/api/threads/t1/runs/r1/events").json()
        asked_for = client.get("/api/threads/t1/runs/r1/events", params={"event_types": "llm.error"}).json()

    assert [event["content"] for event in listed if event["event_type"] == "llm.error"] == failures_listed
    assert "llm.ai.response" in [event["event_type"] for event in listed]
    assert [event["content"] for event in asked_for] == failures_listed
    # The store keeps the failure for the journal whoever reads.
    assert [event["event_type"] for event in asyncio.run(store.list_events("t1", "r1"))] == ["llm.error", "llm.error", "llm.ai.response"]


@pytest.mark.anyio
async def test_effective_memory_flows_from_injection_to_the_existing_debug_api():
    """The production run-events route is the field-level consumer for M1.

    The event fires at the first model-request assembly (wrap_model_call),
    once injection results are known.
    """
    from app.gateway.routers.thread_runs import list_run_events

    store = MemoryRunEventStore()
    journal = RunJournal("r1", "t1", store, flush_threshold=100)
    runtime = SimpleNamespace(context={"__run_journal": journal})
    memory = "<memory>\nUser prefers Python.\n</memory>\n"
    mw = DynamicContextMiddleware()

    with (
        mock.patch("deerflow.agents.lead_agent.prompt._get_memory_context", return_value=memory),
        mock.patch("deerflow.agents.middlewares.dynamic_context_middleware.datetime") as mock_dt,
    ):
        mock_dt.now.return_value.strftime.return_value = "2026-05-08, Friday"
        update = mw.before_agent(
            {"messages": [HumanMessage(content="Hi", id="msg-1")]},
            runtime,
        )

    from langgraph.graph.message import add_messages

    assembled = add_messages([HumanMessage(content="Hi", id="msg-1")], update["messages"])

    mw.wrap_model_call(_ModelRequestFake(assembled, runtime), lambda _request: "response")
    await journal.flush()

    class FakeState:
        run_event_store = store

    class FakeApp:
        state = FakeState()

    class FakeRequest_:
        app = FakeApp()
        _deerflow_test_bypass_auth = True
        cookies: dict = {}
        headers: dict = {}

    events = await list_run_events(
        thread_id="t1",
        run_id="r1",
        request=FakeRequest_(),
        event_types="context:memory",
        task_id=None,
        limit=500,
        after_seq=None,
    )

    effective_content = update["messages"][1].content
    assert events[0]["content"] == {
        "content_sha256": hashlib.sha256(effective_content.encode("utf-8")).hexdigest(),
        "project_context_revision": None,
        "project_shelf_revision": None,
    }


@pytest.mark.parametrize("count", [100, 101])
@pytest.mark.anyio
async def test_list_run_events_bounds_event_type_filter_cardinality(count: int) -> None:
    from fastapi import HTTPException

    from app.gateway.routers.thread_runs import MAX_EVENT_TYPE_FILTERS, list_run_events

    calls: dict = {}

    class FakeStore:
        async def list_events(
            self,
            thread_id,
            run_id,
            *,
            event_types=None,
            task_id=None,
            limit=500,
            after_seq=None,
            user_id=None,
        ):
            calls["event_types"] = event_types
            return []

    class FakeState:
        run_event_store = FakeStore()

    class FakeApp:
        state = FakeState()

    class FakeRequest:
        app = FakeApp()
        _deerflow_test_bypass_auth = True
        cookies: dict = {}
        headers: dict = {}

    event_types = ",".join(f"type-{i}" for i in range(count))
    kwargs = {
        "thread_id": "t1",
        "run_id": "r1",
        "request": FakeRequest(),
        "event_types": event_types,
        "task_id": None,
        "limit": 500,
        "after_seq": None,
    }

    if count > MAX_EVENT_TYPE_FILTERS:
        with pytest.raises(HTTPException) as exc_info:
            await list_run_events(**kwargs)
        assert exc_info.value.status_code == 422
        assert str(MAX_EVENT_TYPE_FILTERS) in exc_info.value.detail
        assert calls == {}
    else:
        assert await list_run_events(**kwargs) == []
        assert len(calls["event_types"]) == MAX_EVENT_TYPE_FILTERS


async def _event_type_filter_reaches_store(event_types: str | None) -> object:
    """Call the route with *event_types* and return what the store received."""

    from app.gateway.routers.thread_runs import list_run_events

    calls: dict = {}

    class FakeStore:
        async def list_events(self, thread_id, run_id, *, event_types=None, task_id=None, limit=500, after_seq=None, user_id=None):
            calls["event_types"] = event_types
            return []

    class FakeState:
        run_event_store = FakeStore()

    class FakeApp:
        state = FakeState()

    class FakeRequest:
        app = FakeApp()
        _deerflow_test_bypass_auth = True
        cookies: dict = {}
        headers: dict = {}

    await list_run_events(
        thread_id="t1",
        run_id="r1",
        request=FakeRequest(),
        event_types=event_types,
        task_id=None,
        limit=500,
        after_seq=None,
    )
    return calls["event_types"]


@pytest.mark.parametrize("raw", ["message, tool", " message ,tool ", "message,\ttool\n"])
@pytest.mark.anyio
async def test_event_type_filter_entries_are_trimmed_before_reaching_the_store(raw: str) -> None:
    """A padded filter must not silently match nothing.

    The entries are handed to a SQL ``IN``, so ``" tool"`` (leading space, the
    natural result of ``?event_types=message, tool``) matched no row and the
    endpoint returned 200 with a truncated audit trail.
    """
    assert await _event_type_filter_reaches_store(raw) == ["message", "tool"]


@pytest.mark.parametrize(
    "text, tool_calls",
    [
        ("The log says LLM request failed: check settings.\n\nIt means the key was refused.", []),
        ("LLM request failed: the log said so, so I will check the key.", [{"name": "read_file", "args": {"path": "log.txt"}}]),
    ],
    ids=["several-lines", "with-a-tool-call"],
)
def test_a_subagents_answer_that_quotes_the_failure_words_is_its_own(text, tool_calls):
    """Embedded quotes and steps that call tools are distinguishable from fallback output."""
    from deerflow.models.call_failures import person_view_of_run_events

    step = {"event_type": "subagent.step", "category": "subagent", "content": {"task_id": "call-1", "message_index": 0, "kind": "ai", "text": text, "truncated": False, "tool_calls": tool_calls}}

    assert person_view_of_run_events([step], None) == [step]


@pytest.mark.parametrize("detail", ["diagnostic\nprivate detail", "private detail " + "a" * 8500], ids=["multiline", "clipped"])
def test_legacy_failure_step_filters_the_entire_diagnostic_on_an_isolated_page(detail):
    from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware
    from deerflow.models.call_failures import UNANSWERED, person_view_of_run_events
    from deerflow.subagents.step_events import subagent_run_event

    handler = object.__new__(LLMErrorHandlingMiddleware)
    message = handler._build_user_fallback_message(Exception(detail), "generic")
    step = subagent_run_event({"type": "task_running", "task_id": "1", "message": message.model_dump(), "message_index": 0})
    assert step["content"]["truncated"] is (len(detail) > 8192)
    assert person_view_of_run_events([step], None)[0]["content"]["text"] == UNANSWERED
    assert "private detail" in step["content"]["text"]


@pytest.mark.anyio
@pytest.mark.parametrize("event_types", [None, "llm.ai.response"])
@pytest.mark.parametrize("role", ["user", "admin"])
async def test_a_person_reads_a_runs_messages_as_the_thread_page_gives_them(monkeypatch, role, event_types):
    """Event payloads include legacy failure details and task results with stored subagent errors."""
    from test_person_view_of_stored_failures import MASKED, failed_task, stored_fallback

    from app.gateway.routers import thread_runs
    from deerflow.models.call_failures import UNANSWERED

    answer = {"seq": 1, "event_type": "llm.ai.response", "category": "message", "content": {**stored_fallback("generic").model_dump(), "id": "ai-1"}, "metadata": {"caller": "lead_agent"}}
    task = {"seq": 2, "event_type": "llm.tool.result", "category": "message", "content": {**failed_task(stored_fallback("generic").content).model_dump(), "id": "tool-1"}, "metadata": {"caller": "lead_agent"}}

    class FakeStore:
        async def list_events(self, thread_id, run_id, *, event_types=None, task_id=None, limit=500, after_seq=None, user_id=None):
            return [event for event in (answer, task) if event_types is None or event["event_type"] in event_types]

    class FakeRequest:
        app = SimpleNamespace(state=SimpleNamespace(run_event_store=FakeStore()))
        state = SimpleNamespace(auth_source=None, user=SimpleNamespace(id="owner-1", system_role=role))
        _deerflow_test_bypass_auth = True
        cookies: dict = {}
        headers: dict = {}

    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(models=[], row_of=lambda name: name))

    events = await thread_runs.list_run_events(thread_id="t1", run_id="r1", request=FakeRequest(), event_types=event_types, task_id=None, limit=500, after_seq=None)

    if role == "admin":
        assert MASKED in repr(events) and events[0] == answer
        return
    assert MASKED not in repr(events) and "LLM request failed" not in repr(events)
    assert events[0]["content"]["content"] == UNANSWERED and "error_detail" not in events[0]["content"]["additional_kwargs"]
    if event_types is None:
        assert events[1]["content"]["content"] == "Task failed."


@pytest.mark.parametrize("raw, expected", [("message,,tool", ["message", "tool"]), (" , ", None), (",", None), ("", None)])
@pytest.mark.anyio
async def test_event_type_filter_drops_blank_entries(raw: str, expected) -> None:
    assert await _event_type_filter_reaches_store(raw) == expected
