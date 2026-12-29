"""Run completion, stored model attribution, and visibility."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_company_keys import lists as lists
from test_migration_0059_synths import template as template
from test_model_not_offered_events import _event, _rows, run
from test_model_stand_ins import key_of, stored
from test_model_stand_ins import places as places
from test_model_switch_middleware import LIMIT_SIGN

from deerflow.persistence.run import model
from deerflow.persistence.run.sql import RunRepository
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.runs.store.memory import MemoryRunStore

CHOICE = {"name": "plain", "display_name": "Light"}
RECORD = {"asked": CHOICE, "stand_ins": [], "rows": {}}
ANSWER = {"row": "plain", "display_name": "Light", "message_id": "msg", "model_provider": "cloud", "key_kind": "company", "subagent": False}


def test_answer_table_is_empty_on_upgrade_and_blocks_lossy_rollback(template):
    db = template.blank()
    db.upgrade("0073_service_questions")
    before = db.contents()
    db.upgrade("head")
    assert db.version() == [("0103_where_conversations_begin",)]
    assert db.rows("run_model_answers") == []
    db.write("INSERT INTO run_model_answers (id, run_id, row, display_name, message_id, key_kind, subagent, at) VALUES ('a', 'r', 'one', 'One', 'm', 'company', false, CURRENT_TIMESTAMP)")
    with pytest.raises(RuntimeError, match="answer"):
        db.downgrade("0073_service_questions")
    db.write("DELETE FROM run_model_answers")
    db.downgrade("0073_service_questions")
    assert db.contents() == before


@pytest_asyncio.fixture
async def sql(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'runs.db'}")
    async with engine.begin() as conn:
        for table in model.RunRow.metadata.tables.values():
            if table.name in {"runs", "run_model_answers", "completed_run_snapshots", "run_change_clock"}:
                await conn.run_sync(table.create)
    try:
        yield RunRepository(async_sessionmaker(engine, expire_on_commit=False))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["single", "thread", "race"])
async def test_completion_and_delete_share_the_run_fence(sql, method):
    await sql.put("r", thread_id="t", user_id="u", owner_worker_id="worker", status="error")
    before = await sql.get("r", user_id="u")
    assert before.get("model_record") is None

    async def save(owner="worker"):
        return await sql.update_run_completion("r", status="error", expected_owner_worker_id=owner, model_record=RECORD, model_answers=[ANSWER])

    assert not await save("old")
    assert await sql.answer_history(["r"]) == {}
    assert await save()
    assert await save()
    assert (await sql.get("r", user_id="u"))["model_record"] == RECORD
    assert await sql.last_model_label("plain") == "Light"
    async with sql._sf() as session:
        item = (await session.scalars(select(model.RunModelAnswerRow))).one()
        assert item.user_id == "u" and not item.subagent
        assert not any("key" in c.name and c.name != "key_kind" for c in item.__table__.columns)
    if method == "single":
        await sql.delete("r", user_id="u")
    elif method == "thread":
        assert await sql.delete_by_thread("t", user_id="u") == 1
    else:
        await asyncio.gather(save(), sql.delete_by_thread("t", user_id="u"))
    assert await sql.get("r", user_id="u") is None
    assert await sql.answer_history(["r"]) == {}
    assert not await save()


@pytest.mark.asyncio
@pytest.mark.parametrize("memory", [False, True])
async def test_admin_only_projection_of_answer_details(sql, memory, monkeypatch):
    from app.gateway.routers import thread_runs

    store = MemoryRunStore() if memory else sql
    manager = RunManager(store=store)
    await store.put("r", thread_id="t", user_id="u", status="success")
    await store.put("old", thread_id="t", user_id="u", status="success")
    await store.update_run_completion("r", status="success", model_record=RECORD, model_answers=[ANSWER])
    request = SimpleNamespace(state=SimpleNamespace())
    records = await manager.list_by_thread("t", user_id="u")
    monkeypatch.setattr(thread_runs, "get_run_store", lambda _: store)
    for admin in (False, True):
        monkeypatch.setattr(thread_runs, "is_admin_user", AsyncMock(return_value=admin))
        found = {r.run_id: r.model_dump() for r in await thread_runs._run_responses(request, records)}
        assert found["old"]["model_record"] is None and "answers" not in found["old"]
        assert found["r"]["model_record"] == RECORD
        if admin:
            assert found["r"]["answers"] == [{"message_id": "msg", "row": "plain", "model_provider": "cloud", "key_kind": "company"}]
        else:
            assert "answers" not in found["r"] and "model_provider" not in json.dumps(found)


@pytest.mark.asyncio
async def test_memory_label_orders_by_answer_time_across_overlapping_runs():
    from datetime import UTC, datetime

    store = MemoryRunStore()
    for run_id, label, month in (("new", "New", 6), ("old", "Old", 4)):
        await store.put(run_id, thread_id="chat", user_id=run_id)
        answer = dict(ANSWER, display_name=label, at=datetime(2025, month, 1, tzinfo=UTC))
        await store.update_run_completion(run_id, status="success", model_record=RECORD, model_answers=[answer])
    assert await store.last_model_label("plain") == "New"
    await store.put("new", thread_id="chat", status="success", user_id="new")
    assert (await store.get("new"))["model_record"] == RECORD
    await store.delete("new", user_id="new")
    assert await store.last_model_label("plain") == "Old"
    await store.delete_by_thread("chat")
    assert await store.last_model_label("plain") is None


def test_eviction_does_not_discard_the_journals_row_totals(monkeypatch):
    from deerflow.models import run_findings

    monkeypatch.setattr(run_findings, "MAX_TRACKED_RUNS", 1)
    monkeypatch.setattr(run_findings, "_registry", {})
    run_findings.findings_for("first").requested("choice", "Label")
    run_findings.findings_for("next")
    rows = {"choice": {"display_name": "Label", "total_tokens": 7, "input_tokens": 3, "output_tokens": 4}}
    data = run_findings.model_completion("first", SimpleNamespace(row_usage=lambda: rows), None)
    assert data["model_record"]["rows"] == rows
    assert data["model_answers"] == []
    assert run_findings.tracked_runs() == ["next"]


def test_worker_captures_default_answer_and_usage(places):
    _rows(places)
    ran = run(places, "default")
    (event,) = stored(ran, "llm.ai.response")
    assert event["metadata"]["row"] == "default"
    assert event["metadata"]["row_display_name"] == "Default Model"
    record = ran.record.model_record
    assert record["asked"] == {"name": "default", "display_name": "Default Model"}
    assert record["stand_ins"] == []
    assert record["rows"]["default"]["display_name"] == "Default Model"
    assert record["rows"]["default"]["total_tokens"] == ran.record.total_tokens
    assert key_of("default") not in json.dumps(record)


def test_worker_links_alternate_to_the_requested_row(places):
    places.configure(places.row("default"), places.row("asked", provider="signed"))
    places.stand_in.fail(key_of("asked"), **LIMIT_SIGN)
    ran = run(places, "asked")
    event = _event(ran)
    assert event["asked_row"] == "asked"
    (entry,) = ran.record.model_record["stand_ins"]
    assert entry["asked"] == {"name": "asked", "display_name": "Asked Model"}
    assert entry["answered"]["display_name"] == event["answered"]
    assert entry["reason"] == "limit_reached" and entry["not_offered"] is False


@pytest.mark.asyncio
async def test_admission_resolves_the_past_label_once_for_a_retired_name(lists, monkeypatch):
    from test_gateway_services import _make_start_run_request

    from app.gateway import services
    from app.gateway.run_models import RunCreateRequest

    store_lookup = AsyncMock(return_value="Previous")
    monkeypatch.setattr(MemoryRunStore, "last_model_label", store_lookup, raising=False)
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *a, **kw: object())
    start = AsyncMock()
    monkeypatch.setattr(services, "run_agent", start)
    for name in ("small", "retired"):
        manager = RunManager(store=MemoryRunStore())
        request = _make_start_run_request(manager, auth_source="session")
        body = RunCreateRequest(input={"messages": [{"role": "user", "content": "hello"}]}, context={"model_name": name})
        record = await services.start_run(body, "thread-1", request)
        if record.task:
            await record.task
        if name == "small":
            store_lookup.assert_not_awaited()
    store_lookup.assert_awaited_once_with("retired")
    assert start.call_args.kwargs["ctx"].previous_model == ("retired", "Previous")


@pytest.mark.asyncio
@pytest.mark.parametrize("replacing", [True, False])
async def test_admission_counts_only_visible_disclosures(lists, monkeypatch, replacing):
    from test_gateway_services import _make_start_run_request

    from app.gateway import services
    from app.gateway.run_models import RunCreateRequest

    monkeypatch.setattr(MemoryRunStore, "last_model_label", AsyncMock(return_value="Previous"))
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *a, **kw: object())
    start = AsyncMock()
    monkeypatch.setattr(services, "run_agent", start)
    request = _make_start_run_request(RunManager(store=MemoryRunStore()), auth_source="session")
    events = request.app.state.run_event_store
    line = dict(asked="Previous", answered="Current", kind="no_longer_offered")
    await events.put(thread_id="thread-1", run_id="old", event_type="llm.stand_in", category="trace", content={"asked_row": "retired", "message_id": "message-1", "line": line})
    metadata = {"regenerate_from_run_id": "old"} if replacing else {}
    body = RunCreateRequest(input={"messages": [{"role": "user", "content": "hello"}]}, context={"model_name": "retired"}, metadata=metadata)
    record = await services.start_run(body, "thread-1", request)
    if record.task:
        await record.task
    assert start.call_args.kwargs["ctx"].choice_announced is (not replacing)


@pytest.mark.asyncio
async def test_download_and_public_copy_only_contain_conversation_words(tmp_path, monkeypatch):
    from test_account_export import A_ID, PERSON_A, _anywhere, _archive, _Deployment

    from app.gateway.snapshot_manifest import freeze_manifest
    from app.gateway.transcript import read_conversation

    site = _Deployment(tmp_path, monkeypatch)
    store = site.app.state.run_store = MemoryRunStore()
    await site.conversation(PERSON_A, "chat", "Plans", [("human", "Question"), ("ai", "Answer")])
    await store.put("chat-run", thread_id="chat", user_id=A_ID, status="success")
    await store.update_run_completion("chat-run", status="success", model_record=RECORD, model_answers=[dict(ANSWER, model_provider="private-maker")])
    await site.events.put(thread_id="chat", run_id="chat-run", event_type="llm.stand_in", category="trace", content={"asked_row": "previous-choice", "message_id": "chat-1"})
    archive = _archive(await site.export(PERSON_A))
    assert _anywhere(archive, "Answer")
    assert not _anywhere(archive, "private-maker") and not _anywhere(archive, "previous-choice")
    chat = await read_conversation(SimpleNamespace(app=site.app), "chat", {}, user_id=A_ID)
    copy = freeze_manifest(chat.title, chat.messages, [])
    assert b"Answer" in copy.transcript
    assert "previous-choice" not in repr(copy) and "private-maker" not in repr(copy)


def test_history_uses_the_name_in_force_when_an_answer_arrived(places, monkeypatch):
    from deerflow.runtime.runs import worker

    original = worker.RunContext
    monkeypatch.setattr(worker, "RunContext", lambda **kwargs: original(previous_model=("retired", "Former label"), **kwargs))
    _rows(places)
    first = run(places, "retired")
    assert _event(first)["asked"] == "Former label"
    assert first.record.model_record["asked"] == {"name": "retired", "display_name": "Former label"}
    assert first.record.model_record["stand_ins"][0]["default"] == {"name": "default", "display_name": "Default Model"}
    places.configure(places.row("default", provider="signed", display_name="Different"))
    assert first.record.model_record["rows"]["default"]["display_name"] == "Default Model"
    second = run(places, "something-else")
    assert _event(second)["asked"] is None


def test_worker_failure_has_no_synthetic_answer(places):
    places.configure(places.row("asked", provider="signed"))
    places.stand_in.fail(key_of("asked"), **LIMIT_SIGN)
    ran = run(places, "asked")
    assert ran.record.status.value == "error"
    assert ran.record.model_record["asked"]["name"] == "asked"
    assert ran.record.model_record["rows"] == {}
    (notice,) = stored(ran, "llm.ai.response")
    assert notice["content"]["id"] == ran.last["id"] and notice["content"]["additional_kwargs"]["error_type"] == "model_failure"


@pytest.mark.asyncio
async def test_usage_survives_duplicate_callbacks_and_subagent_handoff():
    from uuid import uuid4

    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult

    from deerflow.models.call_failures import CALLED_ROW
    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.journal import RunJournal
    from deerflow.subagents.token_collector import SubagentTokenCollector

    journal = RunJournal("run", "thread", MemoryRunEventStore())
    collector = SubagentTokenCollector("subagent:helper")
    message = AIMessage(content="ok", usage_metadata={"input_tokens": 2, "output_tokens": 3, "total_tokens": 5}, response_metadata={"model_name": "same-id"})
    response = LLMResult(generations=[[ChatGeneration(message=message)]])
    for index, callback in enumerate((journal, collector)):
        ident = uuid4()
        token = CALLED_ROW.set((f"choice-{index}", f"Label {index}"))
        try:
            if callback is journal:
                journal.on_chat_model_start({}, [[]], run_id=ident)
            for _ in range(2):
                callback.on_llm_end(response, run_id=ident)
        finally:
            CALLED_ROW.reset(token)
    for _ in range(2):
        journal.record_external_llm_usage_records(collector.snapshot_records())
    assert journal.row_usage() == {f"choice-{i}": {"display_name": f"Label {i}", "input_tokens": 2, "output_tokens": 3, "total_tokens": 5} for i in range(2)}
    assert journal.get_completion_data()["token_usage_by_model"]["same-id"]["total_tokens"] == 10
    await journal.close()


@pytest.mark.asyncio
async def test_a_helper_call_without_usage_is_counted_once_under_the_model_choice_that_answered():
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult

    from deerflow.models.call_failures import CALLED_ROW
    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.journal import RunJournal
    from deerflow.subagents.token_collector import SubagentTokenCollector

    journal = RunJournal("run", "thread", MemoryRunEventStore())
    collector = SubagentTokenCollector("subagent:helper")
    message = AIMessage(content="ok", response_metadata={"model_name": "same-id"})
    token = CALLED_ROW.set(("choice", "Label"))
    try:
        collector.on_llm_end(LLMResult(generations=[[ChatGeneration(message=message)]]), run_id="call")
    finally:
        CALLED_ROW.reset(token)
    assert collector.snapshot_records(include_pending=False) == []
    for _ in range(2):
        journal.record_external_llm_usage_records(collector.snapshot_records())
    nothing = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    assert journal.row_usage() == {"choice": {"display_name": "Label", **nothing}}
    completion = journal.get_completion_data()
    assert completion["llm_call_count"] == 1
    assert completion["token_usage_by_model"] == {"same-id": {**nothing, "missing_usage_calls": 1}}
    await journal.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("flush", [False, True])
async def test_usage_arriving_after_text_keeps_the_original_selection(flush):
    from uuid import uuid4

    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult

    from deerflow.models.call_failures import CALLED_ROW
    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.journal import RunJournal

    journal = RunJournal("run", "thread", MemoryRunEventStore())
    ident = uuid4()
    choice = CALLED_ROW.set(("plain", "Light"))
    try:
        journal.on_chat_model_start({}, [[]], run_id=ident)
    finally:
        CALLED_ROW.reset(choice)
    usage = {"input_tokens": 2, "output_tokens": 3, "total_tokens": 5}
    try:
        for counts in (None, usage, usage):
            message = AIMessage(content="ok", usage_metadata=counts, response_metadata={"model_name": "shared"})
            journal.on_llm_end(LLMResult(generations=[[ChatGeneration(message=message)]]), run_id=ident)
            if flush:
                await journal.flush()
        assert journal.get_completion_data()["token_usage_by_model"]["shared"]["total_tokens"] == 5
        assert journal.row_usage() == {"plain": {**usage, "display_name": "Light"}}
    finally:
        await journal.close()


def test_long_identifiers_round_trip_without_losing_totals(template):
    from uuid import uuid4

    db = template.blank()
    db.upgrade("head")

    async def exercise():
        store = RunRepository(async_sessionmaker(db.engine, expire_on_commit=False))
        prefix = "".join(uuid4().hex for _ in range(160))
        provider = "provider-" + prefix
        for suffix in ("a", "b"):
            name = prefix + suffix
            await store.put(suffix, thread_id="chat", user_id="reader", owner_worker_id="worker", status="success")
            answer = dict(ANSWER, row=name, display_name=suffix, model_provider=provider)
            assert await store.update_run_completion(suffix, status="success", expected_owner_worker_id="worker", total_tokens=9, model_record=RECORD, model_answers=[answer])
            saved = await store.get(suffix, user_id="reader")
            assert saved["total_tokens"] == 9 and saved["model_record"] == RECORD
            entry = (await store.answer_history([suffix]))[suffix][0]
            assert entry["row"] == name and entry["model_provider"] == provider
        assert await store.last_model_label(prefix + "a") == "a"
        assert await store.last_model_label(prefix + "b") == "b"

    asyncio.run(exercise())


@pytest.mark.asyncio
async def test_run_page_filters_cached_owners_before_limiting():
    store = MemoryRunStore()
    manager = RunManager(store=store)
    await store.put("older", thread_id="chat", user_id="reader", status="success", created_at="2025-01-01T00:00:00+00:00")
    other = await manager.create("chat", user_id="other")
    assert [row.run_id for row in await manager.list_by_thread("chat", user_id="reader", limit=1)] == ["older"]
    assert [row.run_id for row in await manager.list_by_thread("chat", user_id=None, limit=1)] == [other.run_id]


def test_bound_is_shared_by_concurrent_writers(monkeypatch, caplog):
    from concurrent.futures import ThreadPoolExecutor

    from deerflow.models import run_findings

    monkeypatch.setattr(run_findings, "MAX_ANSWERS", 8)
    findings = run_findings.RunFindings()
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda i: findings.answered_by(str(i), "plain", "Light", None, "company", subagent=True), range(30)))
    assert len(findings.answers) == 8
    assert all(row["subagent"] for row in findings.answers)
    assert sum("answer limit" in line for line in caplog.messages) == 1
