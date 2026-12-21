import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.gateway import snapshot_manifest as manifest
from app.gateway.transcript import transcript_json, transcript_markdown
from deerflow.runtime.events.store.memory import MemoryRunEventStore

LINE = {"asked": "Ochre", "answered": "Gold", "kind": "other_model"}
TEXT = "Ochre could not answer, so Gold did."
MESSAGE = {"type": "ai", "id": "a", "content": "Tomorrow"}
ROW = {"run_id": "run", "event_type": "llm.ai.response", "content": MESSAGE}
EVENT = {"run_id": "run", "content": {"message_id": "a", "line": LINE}}


@pytest.mark.parametrize("path", ["threads/thread-1/messages", "threads/thread-1/messages/page", "threads/thread-1/runs/run/messages", "runs/run/messages"])
def test_caption_routes_return_one_decorated_response(path):
    import asyncio

    from fastapi.testclient import TestClient
    from test_thread_messages_page import _make_app, _put_message

    from app.gateway.routers import runs

    store = MemoryRunEventStore()

    async def populate():
        await _put_message(store, "run", "ai", "a")
        await store.put(thread_id="thread-1", run_id="run", event_type="llm.stand_in", category="trace", content=EVENT["content"])

    asyncio.run(populate())
    app = _make_app(store)
    app.include_router(runs.router)
    app.state.run_manager.list_by_thread.return_value = []
    app.state.run_manager.get.return_value = None
    app.state.run_store = SimpleNamespace(get=AsyncMock(return_value={"thread_id": "thread-1"}))
    with TestClient(app) as client:
        reply = client.get("/api/" + path)
    assert reply.status_code == 200
    body = reply.json()
    row = body[0] if isinstance(body, list) else body["data"][0]
    answer = row["content"]
    assert LINE == answer["additional_kwargs"]["model_line"]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure,expected", [("did_not_answer", "model unavailable during task"), ("rejected_request", "task message rejected by: Gold"), (None, "old")])
async def test_schedule_error_class(failure, expected):
    from app.scheduler.service import ScheduledTaskService
    from deerflow.models.call_failures import RUN_ERROR_TYPE

    events = MemoryRunEventStore()
    if failure:
        await events.put(thread_id="c", run_id="r", event_type="run.error", category="trace", content=failure, metadata={"error_type": RUN_ERROR_TYPE, "model": "Gold"})
    repo = SimpleNamespace(complete_run=AsyncMock())
    service = ScheduledTaskService(task_repo=repo, task_run_repo=None, launch_run=None, poll_interval_seconds=5, lease_seconds=10, max_concurrent_runs=1, event_store=events)
    record = SimpleNamespace(thread_id="c", run_id="r", user_id="owner", status=SimpleNamespace(value="error"), error="old", metadata={"scheduled_task_id": "task", "scheduled_task_run_id": "occ"})
    await service.handle_run_completion(record)
    assert repo.complete_run.await_args.kwargs["error"] == expected


@pytest.mark.asyncio
async def test_callback_assigns_ids_before_storage():
    from uuid import uuid4

    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult

    from deerflow.models.answer_caption import streamed
    from deerflow.runtime.journal import RunJournal

    store = MemoryRunEventStore()
    journal = RunJournal("answer", "thread", store)
    replies = [AIMessage(content=text) for text in ("First", "Second")]
    response = LLMResult(generations=[[ChatGeneration(message=item) for item in replies]])
    token = streamed.set(set())
    try:
        journal.on_llm_end(response, run_id=uuid4())
    finally:
        streamed.reset(token)
    await journal.flush()
    rows = await store.list_messages("thread", user_id=None)
    assert all(item.id for item in replies)
    assert len({item.id for item in replies}) == 2
    assert [row["content"]["id"] for row in rows] == [item.id for item in replies]


@pytest.mark.parametrize("reason,expected", [("did_not_answer", {"kind": "unanswered"}), ("rejected_request", {"kind": "not_accepted", "model": "Gold"})])
def test_snapshot_after_reading_a_failed_response(reason, expected):
    from langchain_core.messages import AIMessage

    from deerflow.models.call_failures import person_view_of_messages

    fields = dict(deerflow_error_fallback=True, error_type="model_failure", error_model="Gold", error_reason=reason, error_detail="example diagnostic")
    message = AIMessage(content="Failed", additional_kwargs=fields)
    for item in [person_view_of_messages(message).model_dump(), person_view_of_messages(message.model_dump())]:
        assert "error_detail" not in item["additional_kwargs"]
        frozen = manifest.freeze_manifest("title", [item], [])
        assert json.loads(frozen.document)["messages"][0]["failure"] == expected
    assert message.additional_kwargs == fields


def test_payload_format_and_validation():
    ordinary = manifest.freeze_manifest("title", [MESSAGE], [])
    assert ordinary.digest == "cfe20cf768ed298f76637acb427fd2e9ff075b121372f2c58498bfa27072a54c"
    assert json.loads(ordinary.document)["messages"] == [{"type": "ai", "content": "Tomorrow"}]
    assert manifest.parse_manifest(ordinary.document) == ordinary.manifest
    rejection = {"type": "ai", "content": "Failed", "additional_kwargs": {"error_type": "model_failure", "error_model": "Gold", "error_reason": "rejected_request"}}
    fields = {"model_line": LINE}
    tagged = dict(MESSAGE, additional_kwargs=fields)
    frozen = manifest.freeze_manifest("title", [tagged, rejection], [])
    assert manifest.parse_manifest(frozen.document) == frozen.manifest
    ai, failure = json.loads(frozen.document)["messages"]
    assert ai == {"type": "ai", "content": "Tomorrow", "line": LINE}
    assert failure["failure"] == {"kind": "not_accepted", "model": "Gold"}
    assert TEXT + "\nTomorrow" in frozen.transcript.decode()
    params = dict(title="title", created_at=None, messages=[tagged], exported_at=datetime.now(UTC))
    assert TEXT + "\nTomorrow" in transcript_markdown(**params)
    assert json.loads(transcript_json(thread_id="test", **params))["messages"][0]["content"] == TEXT + "\nTomorrow"
    manifest.SnapshotMessage.model_validate(dict(ai, line=dict(LINE, asked="x" * 255)))
    for invalid in [dict(line=dict(LINE, asked="x" * 256)), dict(line=dict(LINE, key="wrong")), dict(failure={"kind": "typo"}), dict(line=LINE, type="human")]:
        with pytest.raises(ValidationError):
            manifest.SnapshotMessage.model_validate({**ai, **invalid})


@pytest.mark.parametrize("has_words", [True, False])
def test_publication_after_presenting_a_file(has_words):
    from app.gateway.model_lines import ModelLine, overlay

    call = dict(ROW, content=dict(MESSAGE, content="", tool_calls=[{"id": "tool", "name": "present_files", "args": {"filepaths": ["timeline.txt"]}}]))
    decorated = overlay(call, {("run", "a"): (ModelLine.model_validate(LINE), "internal")})
    messages = [decorated["content"], {"type": "tool", "content": "internal"}]
    if has_words:
        messages.extend([dict(MESSAGE, id="b", content="<think>internal</think>"), dict(MESSAGE, id="c")])
    messages.extend([{"type": "human", "content": "Next"}, dict(MESSAGE, id="d", content="Later")])
    original = json.dumps(messages)
    frozen = manifest.freeze_manifest("title", iter(messages), [])
    assert json.loads(frozen.document)["messages"] == [
        {"type": "ai", "line": LINE, "content": "Tomorrow" if has_words else ""},
        {"type": "human", "content": "Next"},
        {"type": "ai", "content": "Later"},
    ]
    params = dict(title="title", created_at=None, messages=messages, exported_at=datetime.now(UTC))
    expected = TEXT + "\nTomorrow" if has_words else TEXT
    for document in [frozen.transcript.decode(), transcript_markdown(**params)]:
        assert expected in document and document.count(TEXT) == 1
        assert "internal" not in document
    rows = json.loads(transcript_json(thread_id="test", **params))["messages"]
    assert rows == [{"type": "ai", "id": "c" if has_words else "a", "content": expected}, {"type": "human", "content": "Next"}, {"type": "ai", "id": "d", "content": "Later"}]
    assert json.dumps(messages) == original


@pytest.mark.parametrize("source", ["ask_clarification", "service_question"])
def test_branch_caption_stops_at_an_interactive_reply(source):
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    from app.gateway.model_lines import ModelLine, overlay
    from deerflow.runtime.journal import build_branch_history_seed_events

    response = {"version": 1, "kind": "human_input_response", "source": source, "request_id": "item", "response_kind": "text", "value": "private reply"}
    history = [
        HumanMessage(content="When?"),
        AIMessage(content="", id="a", tool_calls=[{"name": source, "args": {}, "id": "call"}]),
        ToolMessage(content="internal", tool_call_id="call"),
        HumanMessage(content="private reply", additional_kwargs={"hide_from_ui": True, "human_input_response": response}),
        AIMessage(content="Tomorrow", id="b"),
    ]
    events = build_branch_history_seed_events(history, thread_id="branch", run_id_prefix="branch-seed", parent_thread_id="root")
    assert events[1]["run_id"] != events[-1]["run_id"]
    labels = {(events[1]["run_id"], "a"): (ModelLine.model_validate(LINE), None)}
    messages = [overlay(event, labels)["content"] for event in events]
    frozen = manifest.freeze_manifest("Calendar", messages, [])
    assert json.loads(frozen.document)["messages"] == [{"type": "human", "content": "When?"}, {"type": "ai", "content": "", "line": LINE}, {"type": "ai", "content": "Tomorrow"}]
    params = dict(title="Calendar", created_at=None, messages=messages, exported_at=datetime.now(UTC))
    rows = json.loads(transcript_json(thread_id="branch", **params))["messages"]
    assert [row["content"] for row in rows] == ["When?", TEXT, "Tomorrow"]
    for document in [frozen.transcript.decode(), transcript_markdown(**params)]:
        assert document.count(TEXT) == 1 and TEXT + "\nTomorrow" not in document
        assert "private reply" not in document


@pytest.mark.asyncio
async def test_row_overlay_respects_turn_and_task():
    from app.gateway.model_lines import decorate

    events = [dict(EVENT, metadata={"task_id": "task"}), dict(EVENT, run_id="obsolete"), dict(EVENT, run_id="different")]
    events += [dict(EVENT, run_id=f"run-{n}") for n in range(2000)]
    storage = SimpleNamespace(list_thread_events=AsyncMock(return_value=events))
    original = json.dumps(ROW)
    for n in [0, 1]:
        projected = await decorate(storage, "thread", [ROW] * 1000, {"obsolete"})
        assert storage.list_thread_events.await_count == n + 1
        assert all(row["content"].get("additional_kwargs", {}).get("model_line") == (LINE if n else None) for row in projected)
        events.append(EVENT)
    assert json.dumps(ROW) == original


@pytest.mark.asyncio
async def test_history_joins_for_export_and_publication(tmp_path, monkeypatch):
    from test_account_export import A_ID, PERSON_A, _anywhere, _archive, _Deployment

    from app.gateway.transcript import read_conversation

    site = _Deployment(tmp_path, monkeypatch)
    await site.conversation(PERSON_A, "chat", "Plans", [("human", "Question"), ("ai", "Tomorrow")])
    await site.events.put(thread_id="chat", run_id="chat-run", event_type="llm.stand_in", category="trace", content={"asked_row": "private-row", "message_id": "chat-1", "line": LINE})
    chat = await read_conversation(SimpleNamespace(app=site.app), "chat", {}, user_id=A_ID)
    snapshot = manifest.freeze_manifest(chat.title, chat.messages, [])
    assert TEXT in snapshot.transcript.decode()
    assert b"private-row" not in snapshot.document
    archive = _archive(await site.export(PERSON_A))
    assert _anywhere(archive, TEXT) and not _anywhere(archive, "private-row")


@pytest.mark.asyncio
async def test_derived_history_keeps_ids_and_selection():
    from langchain_core.messages import AIMessage

    from app.gateway.model_lines import choice_seen, decorate, seed_branch
    from deerflow.runtime.journal import build_branch_history_seed_events

    store = MemoryRunEventStore()
    await store.put(thread_id="thread", run_id="r", event_type="llm.stand_in", category="trace", content={"asked_row": "a-key", "line": dict(LINE, kind="no_longer_offered"), "message_id": "abc"})
    parent = "thread"
    for dest in ["first", "second"]:
        events = build_branch_history_seed_events([AIMessage(id="abc", content="hi")], thread_id=dest, run_id_prefix="branch-seed-" + dest, parent_thread_id=parent)
        await seed_branch(store, parent, events, set())
        await store.put_batch(events)
        data = await decorate(store, dest, events)
        answer = data[0]["content"]
        assert answer["additional_kwargs"]["model_line"]["asked"] == "Ochre"
        assert "inherited_selection" not in data[0]["metadata"]
        assert await choice_seen(store, dest, "a-key", "Ochre", set(), unique_label=False)
        assert not await choice_seen(store, dest, "b-key", "Ochre", set())
        hidden = {events[-1]["run_id"]}
        assert not await choice_seen(store, dest, "a-key", "Ochre", hidden)
        another = build_branch_history_seed_events([AIMessage(id="abc", content="hi")], thread_id="third", run_id_prefix="branch-seed-third", parent_thread_id=dest)
        await seed_branch(store, dest, another, hidden)
        assert "inherited_line" not in another[-1]["metadata"]
        cleaned = await decorate(store, dest, events, hidden)
        assert "inherited_selection" not in cleaned[-1]["metadata"]
        assert "model_line" not in cleaned[-1]["content"].get("additional_kwargs", {})
        parent = dest


@pytest.mark.asyncio
async def test_prior_disclosure_filters_replaced_and_unrelated_runs():
    from app.gateway.model_lines import choice_seen

    store = MemoryRunEventStore()
    label = dict(LINE, kind="no_longer_offered")
    await store.put(thread_id="thread", run_id="r", event_type="llm.stand_in", category="trace", content={"asked_row": "retired", "line": label, "message_id": "a"})
    assert await choice_seen(store, "thread", "retired", "Ochre", set())
    assert not await choice_seen(store, "thread", "other", "Ochre", set())
    assert not await choice_seen(store, "thread", "retired", "Ochre", {"r"})
