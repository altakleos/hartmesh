"""Storage, replay and accounting describe the same reply to different readers."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, AIMessageChunk
from support.model_provider_stand_in import provider_message
from test_answer_history import sql as sql
from test_console_router import client as client
from test_console_router import session_factory as session_factory
from test_model_stand_ins import key_of, listed_to, run, stored
from test_model_stand_ins import places as places
from test_model_switch_middleware import pack
from test_person_view_of_stored_failures import checkpoint_snapshot, message_app, thread_app

from app.gateway.auth_disabled import AUTH_SOURCE_PAT
from app.gateway.hidden_context import hide_context
from app.gateway.routers import runs, thread_runs, threads
from deerflow.config import company_keys
from deerflow.config.company_keys import CompanyKey
from deerflow.config.model_provider_catalog import load_providers
from deerflow.persistence.run.model import RunRow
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
def test_snapshots_without_an_answer_row(role, path, monkeypatch):
    snapshot = checkpoint_snapshot()
    snapshot.values["messages"] = [ANSWER]
    snapshot.metadata["writes"]["model"]["messages"] = [ANSWER]
    accessor = SimpleNamespace(aget=AsyncMock(return_value=snapshot), ahistory=AsyncMock(return_value=[snapshot]))
    monkeypatch.setattr(threads, "build_thread_checkpoint_state_accessor", AsyncMock(return_value=(accessor, {})))
    with TestClient(thread_app(role)) as client:
        response = client.get("/api/threads/thread-1/state") if path == "state" else client.post("/api/threads/thread-1/history", json={"limit": 1})
    assert response.status_code == 200, response.text
    data = response.json() if path == "state" else response.json()[0]
    assert data["values"]["messages"][0]["response_metadata"] == (DETAILS if role == "admin" else {"finish_reason": "stop"})
    assert ("upstream" in response.text) == (role == "admin")
    assert ANSWER.response_metadata == DETAILS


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
    asyncio.run(store.put(thread_id="thread-1", run_id="run-1", event_type="run.end", category="outputs", content={"title": "Example", "messages": [ANSWER, ANSWER.model_dump()]}))
    with TestClient(app) as client:
        response = client.get("/api/threads/thread-1/runs/run-1/events?event_types=run.end")
    assert response.status_code == 200, response.text
    (event,) = response.json()
    assert event["content"]["title"] == "Example"
    if role == "admin":
        assert event["content"]["messages"] == [str(ANSWER), ANSWER.model_dump()]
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
def test_wait_returns_the_same_view_as_state(monkeypatch, role, module):
    app = message_app(role, MemoryRunEventStore())
    app.include_router(runs.router)
    record = SimpleNamespace(run_id="r", task=None, status="success")
    monkeypatch.setattr(module, "get_stream_bridge", lambda _: None)
    monkeypatch.setattr(module, "start_run_reporting_reuse", AsyncMock(return_value=SimpleNamespace(record=record, reused=False)))
    monkeypatch.setattr(module, "require_conversation", AsyncMock())
    monkeypatch.setattr(runs, "admit_run", AsyncMock())
    monkeypatch.setattr(thread_runs, "_refresh_store_backed_run", AsyncMock(return_value=record))
    snapshot = checkpoint_snapshot()
    snapshot.values["messages"] = [ANSWER]
    accessor = SimpleNamespace(aget=AsyncMock(return_value=snapshot))
    monkeypatch.setattr(module, "abuild_checkpoint_state_accessor", AsyncMock(return_value=(accessor, {})))
    with TestClient(app) as client:
        path = "/api/runs/wait" if module is runs else "/api/threads/thread-1/runs/wait"
        result = client.post(path, json={"assistant_id": "lead_agent", "input": {"messages": []}})
    assert result.status_code == 200, result.text
    assert result.json()["messages"][0]["response_metadata"] == (DETAILS if role == "admin" else {"finish_reason": "stop"})


@pytest.mark.parametrize("stream", [False, True])
def test_second_connection_in_one_choice_with_echoed_error(places, tmp_path, client, session_factory, monkeypatch, stream):
    places.configure(places.row("asked", provider="signed"), places.row("other"))
    providers = load_providers(pack(tmp_path / "aliases")).providers
    alias = providers["plain"].model_copy(update={"same_as": {IDENTIFIER: "signed:model-asked"}})
    joined = CompanyKey(id="extra", sequence=1, provider="plain", address=places.stand_in.base_url(), key="extra-example", models=(IDENTIFIER,), own_address=False)
    assert company_keys.hold((joined,), {**providers, "plain": alias}, version=999)
    places.stand_in.fail(key_of("asked"), status=429, body=provider_message(f"credit for {key_of('asked')} at example.test", code="spend_limit_reached"))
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
    for word in (IDENTIFIER, "'plain'", "'signed'", key_of("asked"), "extra-example", "credit", "example.test", "limit_reached"):
        assert word not in visible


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
