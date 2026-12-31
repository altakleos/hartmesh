"""Run history and event storage use the same scope at each read and deletion."""

from types import SimpleNamespace

import pytest
from sqlalchemy import false

from deerflow.access import conversations, run_scope
from deerflow.persistence.engine import close_engine, get_session_factory, init_engine
from deerflow.runtime.events.store.db import DbRunEventStore
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.runs.store.memory import MemoryRunStore


def test_uploading_an_unstamped_event_and_reading_evidence_have_distinct_requirements():
    event = {"thread_id": "t", "run_id": "r"}
    receipt = SimpleNamespace(**event, owner_user_id="a")
    assert run_scope.producer_stamp(event, "a")
    assert not run_scope.output_event(event, receipt)
    assert not run_scope.producer_stamp(event | {"user_id": None}, "a")
    assert run_scope.output_event(event | {"user_id": "a"}, receipt)
    assert not run_scope.output_event(event | {"user_id": "b"}, receipt)


def test_seeding_unowned_history_does_not_allow_another_persons_preview():
    assert run_scope.may_seed(None, "a")
    assert run_scope.may_seed("a", "a")
    assert not run_scope.may_seed("b", "a")
    run = SimpleNamespace(user_id="a", thread_id="t")
    assert run_scope.preview_for({"thread_id": "t", "owner_user_id": "a"}, run)
    assert not run_scope.preview_for({"thread_id": "t", "owner_user_id": "b"}, run)
    assert not run_scope.preview_for({"thread_id": "u", "owner_user_id": "a"}, run)


@pytest.mark.asyncio
async def test_memory_run_scope_before_limit_and_deletion(monkeypatch):
    store = MemoryRunStore()
    for name in ("a", "b"):
        await store.put(name, thread_id="t", user_id=name)
    assert [r["run_id"] for r in await store.list_by_thread("t", user_id="a", limit=1)] == ["a"]
    assert await store.get("b", user_id="a") is None
    monkeypatch.setattr(conversations, "record_of", lambda *_: False)
    assert await store.get("a", user_id="a") is None
    assert not await store.list_by_thread("t", user_id="a")
    assert await store.delete_by_thread("t", user_id="a") == 0
    assert len(await store.list_by_thread("t", user_id=None)) == 2


@pytest.mark.asyncio
async def test_local_run_list_and_key_lookup_recheck_requester(monkeypatch):
    manager = RunManager()
    record = await manager.create("t", user_id="a")
    record.idempotency_key = "key"
    assert await manager.list_by_thread("t", user_id="a") == [record]
    monkeypatch.setattr(conversations, "requested_by", lambda *_: False)
    assert not await manager.list_by_thread("t", user_id="a")
    with pytest.raises(RuntimeError, match="different thread or user"):
        await manager.find_idempotent_run("t", "key", user_id="a")


@pytest.mark.asyncio
async def test_scoped_event_reads_and_deletion(tmp_path, monkeypatch):
    await init_engine("sqlite", url=f"sqlite+aiosqlite:///{tmp_path / 'events.db'}", sqlite_dir=str(tmp_path))
    try:
        store = DbRunEventStore(get_session_factory())
        for name in ("a", "b"):
            await store.put_if_absent(thread_id="t", run_id=name, event_type="llm.ai.response", category="message", user_id=name)
        assert [e["run_id"] for e in await store.list_messages("t", user_id="a", limit=1)] == ["a"]
        assert await store.count_messages("t", user_id="a") == 1
        monkeypatch.setattr(conversations, "requested_by", lambda *_: false())
        assert not await store.list_messages("t", user_id="a")
        assert await store.count_messages("t", user_id="a") == 0
        assert await store.delete_by_run("t", "a", user_id="a") == 0
        assert await store.delete_by_thread("t", user_id="a") == 0
        assert await store.count_messages("t", user_id=None) == 2
    finally:
        await close_engine()
