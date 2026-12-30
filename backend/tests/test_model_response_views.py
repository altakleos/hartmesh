"""Storage, replay and accounting describe the same reply to different readers."""

import asyncio
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage
from support.model_provider_stand_in import provider_message
from support.run_start import reporting_reuse
from test_answer_history import sql as sql
from test_console_router import client as client
from test_console_router import session_factory as session_factory
from test_model_stand_ins import key_of, listed_to, run, stored
from test_model_stand_ins import places as places
from test_model_switch_middleware import pack
from test_person_view_of_stored_failures import checkpoint_snapshot, message_app, thread_app

from app.gateway import services
from app.gateway.auth_disabled import AUTH_SOURCE_PAT
from app.gateway.channel_execution import CHANNEL_EXECUTION_REQUEST_HEADER, CHANNEL_EXECUTION_RESPONSE_HEADER
from app.gateway.hidden_context import hide_context
from app.gateway.routers import runs, thread_runs, threads
from deerflow.config import company_keys
from deerflow.config.company_keys import CompanyKey
from deerflow.config.model_provider_catalog import load_providers
from deerflow.persistence.run.model import RunRow
from deerflow.runtime import RunManager, RunStatus
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.runtime.runs.worker import _publish_stream_item
from deerflow.runtime.stream_bridge import MemoryStreamBridge

ROW = "cloud-wide"
IDENTIFIER = "upstream/body"
DETAILS = {"model_provider": "upstream", "model_name": IDENTIFIER, "model": IDENTIFIER, "finish_reason": "stop"}
USAGE = {"input_tokens": 2, "output_tokens": 5, "total_tokens": 7}
ANSWER = AIMessage(id="answer", content="A reply", response_metadata=DETAILS, usage_metadata=USAGE)


@pytest.mark.parametrize("role", ["user", "admin"])
@pytest.mark.parametrize("path", ["threads/thread-1/messages", "threads/thread-1/messages/page", "threads/thread-1/runs/run-1/messages", "runs/run-1/messages", "threads/thread-1/runs/run-1/events"])
def test_answer_and_legacy_answer_read_from_journal(role, path, monkeypatch):
    store = MemoryRunEventStore()
    app = message_app(role, store)
    app.state.run_manager.get = AsyncMock(return_value=None)
    app.include_router(runs.router)
    monkeypatch.setattr(thread_runs, "_require_run_visible_to_scope", AsyncMock(return_value=None))
    monkeypatch.setattr(runs, "_resolve_run", AsyncMock(return_value={"thread_id": "thread-1"}))
    monkeypatch.setattr(runs, "require_conversation", AsyncMock(return_value=False))
    original = {"caller": "lead_agent", "model": IDENTIFIER, "provider": "upstream"}
    for mid, meta in (("answer", {"row": ROW}), ("past", {})):
        asyncio.run(store.put(thread_id="thread-1", run_id="run-1", event_type="llm.ai.response", category="message", content={**ANSWER.model_dump(), "id": mid}, metadata={**original, **meta}))
    with TestClient(app) as client:
        response = client.get("/api/" + path)
    assert response.status_code == 200, response.text
    body = response.json()
    data = body["data"] if isinstance(body, dict) else body
    assert len(data) == 2
    for event in data:
        recorded = event["content"]["id"] == "answer"
        expected = {"row": ROW} if recorded else {}
        if role == "admin":
            assert event["metadata"] == {**original, **expected}
            assert event["content"]["response_metadata"] == DETAILS
        else:
            assert event["metadata"] == {"caller": "lead_agent", **expected, **({"model": ROW} if recorded else {})}
            assert event["content"]["response_metadata"] == {"finish_reason": "stop", **({"model": ROW, "model_name": ROW} if recorded else {})}
            assert "upstream" not in response.text
        assert event["content"]["usage_metadata"] == USAGE
    after = asyncio.run(store.list_events("thread-1", "run-1"))
    assert all(row["metadata"]["model"] == IDENTIFIER and row["content"]["response_metadata"] == DETAILS for row in after)


@pytest.mark.parametrize("role", ["user", "admin"])
@pytest.mark.parametrize("path", ["state", "history"])
@pytest.mark.parametrize("reason", ["key_refused", "limit_reached"])
def test_snapshots_without_an_answer_row(role, path, reason, monkeypatch):
    snapshot = checkpoint_snapshot()
    failed = _failure(reason)
    snapshot.values["messages"] = [ANSWER, failed]
    snapshot.metadata["writes"]["model"]["messages"] = [ANSWER, failed]
    accessor = SimpleNamespace(aget=AsyncMock(return_value=snapshot), ahistory=AsyncMock(return_value=[snapshot]))
    monkeypatch.setattr(threads, "build_thread_checkpoint_state_accessor", AsyncMock(return_value=(accessor, {})))
    with TestClient(thread_app(role)) as client:
        response = client.get("/api/threads/thread-1/state") if path == "state" else client.post("/api/threads/thread-1/history", json={"limit": 1})
    assert response.status_code == 200, response.text
    data = response.json() if path == "state" else response.json()[0]
    assert data["values"]["messages"][0]["response_metadata"] == (DETAILS if role == "admin" else {"finish_reason": "stop"})
    assert ("upstream" in response.text) == (role == "admin")
    assert ANSWER.response_metadata == DETAILS
    assert data["values"]["messages"][1]["additional_kwargs"]["error_reason"] == (reason if role == "admin" else "did_not_answer")
    assert (reason in response.text) == (role == "admin")
    assert failed.additional_kwargs["error_reason"] == reason


def _failure(reason):
    return AIMessage(content="Unavailable", id="failed", additional_kwargs={"deerflow_error_fallback": True, "error_type": "model_failure", "error_reason": reason})


def test_personal_token_and_nested_custom_message_are_restricted():
    request = SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(system_role="admin"), auth_source=AUTH_SOURCE_PAT))
    payload = {"type": "task_running", "message": ANSWER}
    viewed = hide_context(request, "t", payload)
    assert viewed["message"].response_metadata == {"finish_reason": "stop"}
    assert viewed["message"].usage_metadata == USAGE
    assert ANSWER.response_metadata == DETAILS


def test_choice_with_matching_prefix_is_still_a_choice():
    from deerflow.models.response_view import person_view_of_message

    event = {"event_type": "llm.ai.response", "content": ANSWER.model_dump(), "metadata": {"provider": "cloud", "row": ROW, "model": IDENTIFIER}}
    visible = person_view_of_message(event)
    assert visible["metadata"] == {"model": ROW, "row": ROW}
    assert visible["content"]["response_metadata"] == {"model": ROW, "model_name": ROW, "finish_reason": "stop"}


def test_compact_subagent_call_retains_inventory_fields():
    from deerflow.models.call_failures import person_view_of_run_events
    from deerflow.models.response_view import serialize_for_stream
    from deerflow.subagents.step_events import subagent_run_event

    args = {"response_metadata": {"model": "car", "model_name": "mechanical"}}
    message = AIMessage(content="", tool_calls=[{"name": "inventory", "args": args, "id": "t"}])
    event = subagent_run_event({"type": "task_running", "task_id": "1", "message": message.model_dump(), "message_index": 0})
    assert event is not None
    step = event["content"]
    assert step["tool_calls"] == [{"name": "inventory", "args": args}]
    step["response_metadata"] = DETAILS
    viewed = person_view_of_run_events([event], None)[0]["content"]
    streamed = serialize_for_stream(step, mode="custom")
    for output in (viewed, streamed):
        assert output["tool_calls"] == [{"name": "inventory", "args": args}]
        assert "model" not in output["response_metadata"]


def test_tool_call_parameters_are_application_data():
    from deerflow.models.call_failures import person_view_of_messages
    from deerflow.models.response_view import serialize_for_stream

    args = {"response_metadata": {"model": "car"}, "metadata": {"ls_tool": "input"}}
    message = AIMessage(content="", tool_calls=[{"name": "inventory", "args": args, "id": "t"}], response_metadata=DETAILS)
    dumped = message.model_dump()
    viewed = person_view_of_messages(dumped)
    streamed = serialize_for_stream({"messages": [message]}, mode="values")
    assert viewed["tool_calls"][0]["args"] == args
    assert streamed["messages"][0]["tool_calls"][0]["args"] == args


@pytest.mark.parametrize("role", ["user", "admin"])
def test_terminal_outputs_stored_with_a_stringified_message(tmp_path, monkeypatch, role):
    from deerflow.runtime.events.store.jsonl import JsonlRunEventStore

    store = JsonlRunEventStore(base_dir=tmp_path)
    app = message_app(role, store)
    monkeypatch.setattr(thread_runs, "_require_run_visible_to_scope", AsyncMock(return_value=None))
    lookup = AIMessage(content="", tool_calls=[{"name": "memory_search", "args": {"query": "private question"}, "id": "lookup"}])
    result = ToolMessage(content="private result", name="memory_search", tool_call_id="lookup")
    outputs = {"title": "Example", "messages": [lookup, result, ANSWER, ANSWER.model_dump()]}
    asyncio.run(store.put(thread_id="thread-1", run_id="run-1", event_type="run.end", category="outputs", content=outputs))
    (stored_event,) = asyncio.run(store.list_events("thread-1", "run-1", user_id=None))
    assert stored_event["content"]["messages"][:2] == [str(lookup), str(result)]
    with TestClient(app) as client:
        response = client.get("/api/threads/thread-1/runs/run-1/events?event_types=run.end")
    assert response.status_code == 200, response.text
    (event,) = response.json()
    assert event["content"]["title"] == "Example"
    assert "private question" not in response.text
    assert "private result" not in response.text
    if role == "admin":
        assert event["content"]["messages"] == [ANSWER.model_dump()]
    else:
        assert "upstream" not in response.text
        assert event["content"]["messages"] == [{**ANSWER.model_dump(), "response_metadata": {"finish_reason": "stop"}}]


@pytest.mark.asyncio
@pytest.mark.parametrize("namespace", [(), ("nested",)])
@pytest.mark.parametrize("mode", ["checkpoints", "custom", "debug", "messages", "messages-tuple", "tasks", "updates", "values"])
async def test_publish_before_replay(mode, namespace):
    msg = AIMessageChunk(id="chunk", content="word", response_metadata={**DETAILS, "future_field": "upstream"}, usage_metadata=USAGE)
    state = {"messages": [msg, ANSWER]}
    pair = (msg, {"ls_provider": "upstream", "ls_model_name": IDENTIFIER, "ls_future": IDENTIFIER, "langgraph_node": "chat"})
    chunk = {
        "messages": pair,
        "messages-tuple": pair,
        "values": state,
        "updates": {"chat": state},
        "custom": {"type": "task_running", "message": msg.model_dump()},
        "tasks": {"input": state, "result": state},
        "checkpoints": {"values": state},
        "debug": {"payload": {"values": state}},
    }[mode]
    before = deepcopy(chunk)
    bridge = MemoryStreamBridge()
    await bridge.publish("r", "custom", {"ready": True})
    stream = bridge.subscribe("r")
    cursor = (await anext(stream)).id
    await stream.aclose()
    await _publish_stream_item(bridge=bridge, run_id="r", mode=mode, chunk=chunk, namespace=namespace, file_tool_chunk_batcher=None, subagent_events=AsyncMock())
    await bridge.publish_end("r")
    replay = bridge.subscribe("r", last_event_id=cursor)
    item = (await anext(replay)).data
    await replay.aclose()
    assert "upstream" not in repr(item)
    assert "future_field" not in repr(item)
    assert str(USAGE) in repr(item)
    assert "chunk" in repr(item)
    if mode in {"messages", "messages-tuple"}:
        assert item[1] == {"langgraph_node": "chat"}
        assert item[0]["response_metadata"] == {}
    assert chunk == before


@pytest.mark.asyncio
@pytest.mark.parametrize("memory", [True, False])
@pytest.mark.parametrize("admin", [True, False])
async def test_token_counts_keep_legacy_totals_without_guessing_a_row(sql, memory, admin, monkeypatch):
    store = MemoryRunStore() if memory else sql
    for rid, record in (("current", {"rows": {ROW: USAGE}}), ("old", None)):
        await store.put(rid, thread_id="t", user_id="u", status="success")
        await store.update_run_completion(rid, status="success", model_record=record, token_usage_by_model={IDENTIFIER: USAGE}, total_tokens=7)
    monkeypatch.setattr(thread_runs, "_run_scope_user_id", AsyncMock(return_value="u"))
    monkeypatch.setattr(thread_runs, "get_run_store", lambda _: store)
    monkeypatch.setattr(thread_runs, "build_context_usage", AsyncMock(return_value=None))
    request = SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(system_role="admin" if admin else "user")), app=SimpleNamespace(state=SimpleNamespace()))
    usage = await thread_runs.thread_token_usage.__wrapped__("t", request, include_active=False)
    assert usage.total_tokens == 14 and usage.total_runs == 2
    assert usage.model_dump()["by_model"] == ({IDENTIFIER: {"tokens": 14, "runs": 2}} if admin else {ROW: {"tokens": 7, "runs": 1}})


@pytest.mark.parametrize("role", ["user", "admin"])
@pytest.mark.parametrize("module", [runs, thread_runs])
@pytest.mark.parametrize("reason", ["key_refused", "limit_reached"])
def test_wait_returns_the_same_view_as_state(monkeypatch, role, module, reason):
    app = message_app(role, MemoryRunEventStore())
    app.include_router(runs.router)
    app.state.run_manager = manager = RunManager()
    monkeypatch.setattr(module, "get_stream_bridge", lambda _: None)
    monkeypatch.setattr(runs, "admit_run", AsyncMock())
    root = {"configurable": {"thread_id": "thread-1", "checkpoint_ns": "", "checkpoint_id": "own-checkpoint"}}

    async def finished_run(*args, **kwargs):
        record = await manager.create("thread-1")
        record.final_checkpoint_id = "own-checkpoint"
        await manager.set_status(record.run_id, RunStatus.success)
        return record

    monkeypatch.setattr(module, "start_run_reporting_reuse", reporting_reuse(finished_run))
    snapshot = checkpoint_snapshot()
    snapshot.config = root
    snapshot.values["messages"] = [ANSWER, _failure(reason)]
    accessor = SimpleNamespace(aget=AsyncMock(return_value=snapshot))
    monkeypatch.setattr(services, "abuild_checkpoint_state_accessor", AsyncMock(return_value=(accessor, root)))
    with TestClient(app) as client:
        path = "/api/runs/wait" if module is runs else "/api/threads/thread-1/runs/wait"
        result = client.post(path, json={"assistant_id": "lead_agent", "input": {"messages": []}, "config": {"configurable": {"thread_id": "thread-1"}}})
    assert result.status_code == 200, result.text
    assert ("upstream" in result.text) == (role == "admin")
    assert result.json()["messages"][0]["response_metadata"] == (DETAILS if role == "admin" else {"finish_reason": "stop"})
    assert result.json()["messages"][1]["additional_kwargs"]["error_reason"] == (reason if role == "admin" else "did_not_answer")


@pytest.mark.parametrize("status,code", [(429, "spend_limit_reached"), (403, "key_disabled")])
@pytest.mark.parametrize("stream", [False, True])
def test_second_connection_in_one_choice_with_echoed_error(places, tmp_path, client, session_factory, monkeypatch, stream, status, code):
    places.configure(places.row("asked", provider="signed"), places.row("other"))
    providers = load_providers(pack(tmp_path / "aliases")).providers
    alias = providers["plain"].model_copy(update={"same_as": {IDENTIFIER: "signed:model-asked"}})
    joined = CompanyKey(id="extra", sequence=1, provider="plain", address=places.stand_in.base_url(), key="extra-example", models=(IDENTIFIER,), own_address=False)
    assert company_keys.hold((joined,), {**providers, "plain": alias}, version=999)
    places.stand_in.fail(key_of("asked"), status=status, body=provider_message(f"credit for {key_of('asked')} at example.test", code=code))
    ran = run(places, "asked", stream=stream)
    assert places.stand_in.keys_asked() == [key_of("asked"), "extra-example"]
    (event,) = stored(ran, "llm.ai.response")
    assert event["metadata"]["row"] == "asked" and event["metadata"]["model"] == IDENTIFIER
    assert IDENTIFIER in repr(listed_to(ran, "admin"))

    async def keep_usage():
        async with session_factory() as session:
            row = await session.get(RunRow, "r1")
            row.token_usage_by_model = ran.record.token_usage_by_model
            row.model_record = ran.record.model_record
            row.model_name = IDENTIFIER
            await session.commit()
        store = MemoryRunStore()
        await store.put("r1", thread_id="thread-1", user_id="u", status="success")
        await store.update_run_completion("r1", status="success", model_record=ran.record.model_record, token_usage_by_model=ran.record.token_usage_by_model, total_tokens=ran.record.total_tokens)
        return store

    from test_model_stand_ins import THREAD

    app = message_app("user", ran.events)
    app.state.run_store = places.loop.run_until_complete(keep_usage())
    monkeypatch.setattr(thread_runs, "_run_scope_user_id", AsyncMock(return_value="u"))
    monkeypatch.setattr(thread_runs, "build_context_usage", AsyncMock(return_value=None))
    with TestClient(app) as reader:
        messages = reader.get(f"/api/threads/{THREAD}/messages/page").json()["data"]
        thread = reader.get("/api/threads/thread-1/token-usage").json()
    assert any(row["metadata"].get("model") == "asked" for row in messages)
    usage = client.get("/api/console/usage").json()
    history = client.get("/api/console/runs").json()["runs"]
    assert set(thread["by_model"]) == set(usage["by_model"]) == {"asked"}
    assert thread["by_model"]["asked"]["tokens"] == usage["by_model"]["asked"]["tokens"] == ran.record.total_tokens
    visible = repr((ran.published, listed_to(ran, "user"), messages, thread, usage, history, ran.record.model_record))
    for word in (IDENTIFIER, "'plain'", "'signed'", key_of("asked"), "extra-example", "credit", "example.test", "limit_reached", "key_refused"):
        assert word not in visible


@pytest.mark.parametrize("reason", ["key_refused", "limit_reached"])
@pytest.mark.parametrize("role", ["user", "admin"])
def test_routing_diagnostics_across_reader_endpoints(monkeypatch, role, reason, subtests):
    from deerflow.runtime.runs.manager import RunRecord
    from deerflow.runtime.runs.schemas import DisconnectMode, RunStatus

    store = MemoryRunEventStore()
    app = message_app(role, store)
    app.include_router(runs.router)
    change = {"asked": "First", "answered": "Second", "reason": reason, "message_id": "answer"}
    retry = {**change, "reason": "no_longer_offered", "default_reason": reason, "pictures_left_out": True}
    failure = _failure(reason).additional_kwargs
    message = {**ANSWER.model_dump(), "additional_kwargs": failure}
    saved = {"stand_ins": [change, retry]}
    original = deepcopy(saved)
    record = RunRecord("run-1", "thread-1", "lead_agent", RunStatus.running, DisconnectMode.continue_, model_record=saved, user_id="u")
    monkeypatch.setattr("app.gateway.channel_execution_reads.live_channel_human", AsyncMock(return_value="u"))
    monkeypatch.setattr("app.gateway.channel_execution_reads._thread_scope", AsyncMock(return_value=None))
    app.state.run_manager.lookup_idempotent_run = AsyncMock(return_value=record)
    app.state.run_manager.get = AsyncMock(return_value=record)
    app.state.run_manager.list_by_thread = AsyncMock(return_value=[record])
    app.state.run_store = MemoryRunStore()
    app.state.stream_bridge = MemoryStreamBridge()
    monkeypatch.setattr(thread_runs, "_run_scope_user_id", AsyncMock(return_value=None))
    monkeypatch.setattr(thread_runs, "_require_run_visible_to_scope", AsyncMock())
    monkeypatch.setattr(thread_runs, "start_run", AsyncMock(return_value=record))
    monkeypatch.setattr(runs, "_resolve_run", AsyncMock(return_value={"thread_id": "thread-1"}))
    monkeypatch.setattr(runs, "require_conversation", AsyncMock(return_value=False))

    async def seed():
        for kind, content, metadata in [
            ("llm.stand_in", change, {}),
            ("llm.stand_in", retry, {}),
            ("llm.error", reason, {"status_code": 403 if reason == "key_refused" else 429, "class_from": "signs"}),
            ("run.error", reason, {"error_type": "ModelCallFailed"}),
            ("llm.ai.response", message, {"caller": "lead_agent", "provider": "upstream", "model": IDENTIFIER, "row": ROW}),
        ]:
            category = {"llm.ai.response": "message", "run.error": "error"}.get(kind, "trace")
            await store.put(thread_id="thread-1", run_id="run-1", event_type=kind, category=category, content=content, metadata=metadata)
        for item in (change, retry):
            await app.state.stream_bridge.publish("run-1", "custom", {"type": "llm.stand_in", **item})
        await app.state.stream_bridge.publish("run-1", "values", {"messages": [message]})
        await app.state.stream_bridge.publish_end("run-1")

    admin = role == "admin"
    shown = reason if admin else "did_not_answer"

    def check_changes(items):
        first, second = items
        assert first["reason"] == shown
        assert second["reason"] == "no_longer_offered"
        assert second["default_reason"] == shown and second["pictures_left_out"] is True
        assert saved == original

    base = "/api/threads/thread-1"
    path = base + "/runs/run-1"
    with TestClient(app) as client:
        client.portal.call(seed)
        for response in [client.get(base + "/runs"), client.get(base + "/runs/page"), client.get(path), client.post(base + "/runs", json={"assistant_id": "lead_agent", "input": {"messages": []}})]:
            with subtests.test(method=response.request.method, url=response.request.url.path):
                assert response.status_code == 200, response.text
                data = response.json()
                if isinstance(data, dict):
                    data = data.get("data", [data])
                check_changes(data[0]["model_record"]["stand_ins"])
        headers = {CHANNEL_EXECUTION_REQUEST_HEADER: "1"}
        with subtests.test(surface="channel failure"):
            response = client.get(path + "/events?event_types=run.error&limit=64", headers=headers)
            assert response.status_code == 200 and response.headers.get(CHANNEL_EXECUTION_RESPONSE_HEADER) == "1"
            assert [event["content"] for event in response.json()] == [shown]
        for url in (base + "/runs/page", path, base + "/runs/by-idempotency-key"):
            with subtests.test(channel=url):
                response = client.get(url, headers={**headers, "Idempotency-Key": "example"})
                assert response.status_code == 200 and response.headers.get(CHANNEL_EXECUTION_RESPONSE_HEADER) == "1"
                data = response.json()
                check_changes(data.get("data", [data])[0]["model_record"]["stand_ins"])
        events = client.get(path + "/events").json()
        with subtests.test(surface="substitution events"):
            check_changes([e["content"] for e in events if e["event_type"] == "llm.stand_in"])
        with subtests.test(surface="diagnostics"):
            assert [e["content"] for e in events if e["event_type"] in ("llm.error", "run.error")] == [shown, shown]
            assert ("status_code" in events[2]["metadata"]) == admin
            assert ("class_from" in events[2]["metadata"]) == admin
            assert events[-1]["content"]["additional_kwargs"]["error_reason"] == shown
            assert ("upstream" in repr(events)) == admin
        for url in (base + "/messages", base + "/messages/page", path + "/messages", "/api/runs/run-1/messages"):
            with subtests.test(url=url):
                response = client.get(url)
                assert response.status_code == 200, response.text
                data = response.json()
                row = (data if isinstance(data, list) else data["data"])[0]
                assert row["metadata"]["model"] == (IDENTIFIER if admin else ROW)
                assert ("upstream" in response.text) == admin
                assert row["content"]["additional_kwargs"]["error_reason"] == shown
        joined = client.get(path + "/join")
        assert joined.status_code == 200
        frames = [json.loads(line[5:]) for line in joined.text.splitlines() if line.startswith("data: {")]
        with subtests.test(surface="stream"):
            check_changes([item for item in frames if item.get("type") == "llm.stand_in"])
        values = next(item for item in frames if "messages" in item)
        assert values["messages"][0]["additional_kwargs"]["error_reason"] == shown
        assert failure["error_reason"] == reason


@pytest.mark.parametrize("role", ["user", "admin"])
def test_search_window_returns_text_and_coordinates_only(role):
    from _router_auth_helpers import make_authed_test_app
    from langgraph.store.memory import InMemoryStore
    from test_person_view_of_stored_failures import user
    from test_workspace_search import manager

    from app.gateway.routers import search
    from deerflow.persistence.thread_meta.memory import MemoryThreadMetaStore

    actor = user(role)()
    app = make_authed_test_app(user_factory=lambda: actor, bind_current_user=True)
    app.include_router(search.router)
    app.state.thread_store = MemoryThreadMetaStore(InMemoryStore())
    app.state.run_manager = manager()
    app.state.run_event_store = MemoryRunEventStore()
    asyncio.run(app.state.thread_store.create("thread-1", user_id=str(actor.id), display_name="Chat"))
    asyncio.run(app.state.run_event_store.put(thread_id="thread-1", run_id="run-1", event_type="llm.ai.response", category="message", content=ANSWER.model_dump(), metadata={"model": IDENTIFIER, "provider": "upstream", "row": ROW}))
    with TestClient(app) as reader:
        result = reader.get("/api/threads/thread-1/messages/around?message_id=answer")
    assert result.status_code == 200, result.text
    (msg,) = result.json()["messages"]
    assert set(msg) == {"thread_id", "incarnation", "message_id", "run_id", "seq", "role", "text", "created_at"}
    assert msg["text"] == "A reply"
    assert "upstream" not in result.text


@pytest.mark.asyncio
async def test_cache_hits_kept_per_choice_for_both_callers():
    from uuid import uuid4

    from langchain_core.outputs import ChatGeneration, LLMResult

    from deerflow.models.call_failures import CALLED_ROW
    from deerflow.runtime.journal import RunJournal
    from deerflow.subagents.token_collector import SubagentTokenCollector

    journal = RunJournal("run", "thread", MemoryRunEventStore())
    collector = SubagentTokenCollector("subagent:worker")
    message = AIMessage(content="ok", usage_metadata={**USAGE, "input_token_details": {"cache_read": 1}})
    response = LLMResult(generations=[[ChatGeneration(message=message)]])
    for index, callback in enumerate((journal, collector)):
        rid = uuid4()
        token = CALLED_ROW.set((f"choice-{index}", "Item"))
        try:
            if callback is journal:
                journal.on_chat_model_start({}, [[]], run_id=rid)
            callback.on_llm_end(response, run_id=rid)
        finally:
            CALLED_ROW.reset(token)
    journal.record_external_llm_usage_records(collector.snapshot_records())
    await journal.close()
    assert journal.row_usage() == {f"choice-{i}": {**USAGE, "display_name": "Item", "cache_read_tokens": 1} for i in range(2)}
