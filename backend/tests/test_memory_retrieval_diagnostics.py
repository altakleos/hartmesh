"""Memory search and recovery diagnostics must omit private data at every log level."""

import json
import logging
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from deerflow.agents.memory import tools
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.core import storage
from deerflow.agents.memory.backends.deermem.deermem.core.retrieval import FTS5Retrieval

OWNER = "fixture-owner"
AGENT = "fixture-agent"
QUERY = "fixturequery"
SCOPE = {"userId": OWNER, "agentName": AGENT}
DETAIL = "fixtureexception"


@pytest.fixture
def manager(tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger="deerflow.agents.memory")
    backend = DeerMem(backend_config={"storage_path": str(tmp_path), "token_counting": "char"})
    try:
        yield backend
    finally:
        backend.close()


def _check_logs(caplog, tmp_path, *values):
    records = [record for record in caplog.records if record.name.startswith("deerflow.agents.memory")]
    assert records
    for record in records:
        assert record.exc_info is None and record.stack_info is None
        for private in (OWNER, AGENT, QUERY, DETAIL, str(tmp_path), *values):
            assert private not in record.getMessage()


def test_lazy_rebuild_and_freshness_failure_keep_the_local_result(manager, caplog, tmp_path):
    _, fact_id = manager.create_fact(QUERY, user_id=OWNER, agent_name=AGENT)
    with patch.object(manager._storage, "_load_memory_file", side_effect=OSError(DETAIL)):
        assert [fact["id"] for fact in manager.search(QUERY, user_id=OWNER, agent_name=AGENT)] == [fact_id]
    assert (OWNER, AGENT) not in manager._retrieval_warmed_scopes
    assert any(record.levelno == logging.ERROR and "lazily rebuild" in record.message for record in caplog.records)
    assert any(record.levelno == logging.WARNING and "serving the local index" in record.message for record in caplog.records)
    _check_logs(caplog, tmp_path, fact_id)


def test_warm_failure_leaves_lazy_retry_enabled(manager, caplog, tmp_path):
    with patch.object(manager._storage, "rebuild_index", side_effect=PermissionError(DETAIL)):
        assert not manager.warm_retrieval()
    assert not manager._retrieval_fully_warmed
    assert any(record.levelno == logging.ERROR and "warm-up" in record.message and "PermissionError" in record.message for record in caplog.records)
    _check_logs(caplog, tmp_path)


def test_full_rebuild_skips_a_malformed_file_without_logging_its_path(manager, caplog, tmp_path):
    _, fact_id = manager.create_fact(QUERY, user_id=OWNER, agent_name=AGENT)
    path = manager._storage._get_memory_file_path(AGENT, user_id=OWNER)
    storage.fact_file_path(path, fact_id, agent_name=AGENT).write_text(DETAIL, encoding="utf-8")
    assert manager.warm_retrieval()
    assert "1 fact(s) skipped" in caplog.text
    assert any(record.levelno == logging.ERROR and "rebuild" in record.message for record in caplog.records)
    _check_logs(caplog, tmp_path, fact_id)


@pytest.mark.parametrize("stage", ["prepare", "bulk", "individual"])
def test_scoped_rebuild_diagnostics_do_not_disclose_the_fact(manager, caplog, tmp_path, monkeypatch, stage):
    _, fact_id = manager.create_fact(QUERY, user_id=OWNER, agent_name=AGENT)
    adapter = manager._storage._retrieval
    if stage == "individual":
        monkeypatch.setattr(adapter, "rebuild", None)
    target, method = (storage, "fact_file_path") if stage == "prepare" else (adapter, "rebuild" if stage == "bulk" else "upsert")
    with patch.object(target, method, side_effect=ValueError(DETAIL)):
        result = manager._storage.rebuild_index([SCOPE])
    assert result["failed"] == 1 and result["indexed"] == 0
    assert bool(result.get("fatal")) == (stage == "bulk")
    assert any(record.levelno == logging.ERROR and "rebuild" in record.message and "ValueError" in record.message for record in caplog.records)
    _check_logs(caplog, tmp_path, fact_id)


def test_failed_adapter_notification_does_not_log_the_fact_or_its_scope(manager, caplog, tmp_path):
    fact_id = "fixture-fact"
    with patch.object(manager._storage._retrieval, "upsert", side_effect=RuntimeError(DETAIL)):
        manager._storage.upsert_fact({"id": fact_id, "content": QUERY}, user_id=OWNER, agent_name=AGENT)
    assert any(record.levelno == logging.ERROR and "notification failed" in record.message for record in caplog.records)
    assert (OWNER, AGENT) in manager._storage._retrieval_dirty_scopes
    assert [item["id"] for item in manager.search(QUERY, user_id=OWNER, agent_name=AGENT)] == [fact_id]
    _check_logs(caplog, tmp_path, fact_id)


@pytest.mark.skipif(os.name != "posix", reason="Inject a POSIX flock release failure")
def test_usage_lock_release_omits_the_scope_path(manager, caplog, tmp_path, monkeypatch):
    import fcntl

    _, fact_id = manager.create_fact(QUERY, user_id=OWNER, agent_name=AGENT)
    flock = fcntl.flock

    def fail_unlock(fd, operation):
        flock(fd, operation)
        if operation == fcntl.LOCK_UN:
            raise OSError(DETAIL)

    monkeypatch.setattr(fcntl, "flock", fail_unlock)
    manager._storage.record_fact_accesses([fact_id], user_id=OWNER, agent_name=AGENT)
    assert "release memory scope lock" in caplog.text
    _check_logs(caplog, tmp_path, fact_id)


@pytest.mark.parametrize("sidecar", ["invalid-json", "[]", None])
def test_usage_errors_preserve_results_and_omit_paths(tmp_path, caplog, sidecar):
    manager = DeerMem(backend_config={"storage_path": str(tmp_path), "token_counting": "char", "fact_eviction_shadow_enabled": True})
    try:
        _, fact_id = manager.create_fact(QUERY, user_id=OWNER, agent_name=AGENT)
        if sidecar is not None:
            path = storage.agent_usage_path(manager._storage._get_memory_file_path(AGENT, user_id=OWNER), AGENT)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(sidecar, encoding="utf-8")
            results = manager.search(QUERY, user_id=OWNER, agent_name=AGENT)
        else:
            with patch.object(manager._storage, "record_fact_accesses", side_effect=OSError(DETAIL)):
                results = manager.search(QUERY, user_id=OWNER, agent_name=AGENT)
        assert [item["id"] for item in results] == [fact_id]
        assert any(record.levelno == logging.WARNING and ("sidecar" in record.message or "access heat" in record.message) for record in caplog.records)
        _check_logs(caplog, tmp_path, fact_id)
    finally:
        manager.close()


@pytest.mark.parametrize("raw", [b"invalid", b"\xff", None])
def test_markdown_rebuild_quarantines_without_logging_paths(tmp_path, caplog, raw):
    manager = DeerMem(backend_config={"storage_path": str(tmp_path), "storage_class": "markdown", "token_counting": "char"})
    try:
        _, fact_id = manager.create_fact(QUERY, user_id=OWNER, agent_name=AGENT)
        path = manager._storage._get_memory_file_path(AGENT, user_id=OWNER)
        path.write_bytes(raw or b"invalid")
        if raw is None:
            with patch.object(Path, "replace", side_effect=PermissionError(DETAIL)):
                assert manager.warm_retrieval()
            assert path.read_bytes() == b"invalid"
            assert "Could not quarantine unreadable memory summary" in caplog.text
        else:
            assert manager.warm_retrieval()
            assert next(path.parent.glob("memory.json.corrupt-*")).read_bytes() == raw
            assert "Quarantined unreadable memory summary" in caplog.text
        _check_logs(caplog, tmp_path, fact_id)
    finally:
        manager.close()


@pytest.mark.parametrize("adapter", ["fts5", ""], ids=["fts5", "plain"])
def test_memory_search_tool_preserves_empty_category(tmp_path, monkeypatch, adapter):
    manager = DeerMem(backend_config={"storage_path": str(tmp_path), "token_counting": "char", "retrieval_adapter": adapter})
    try:
        _, fact_id = manager.create_fact(QUERY, user_id=OWNER, agent_name=AGENT)
        monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: manager)
        monkeypatch.setattr(tools, "resolve_runtime_user_id", lambda runtime: OWNER)
        runtime = SimpleNamespace(context={"agent_name": AGENT})
        unfiltered = json.loads(tools.memory_search_tool.func(runtime, QUERY))
        assert [item["id"] for item in unfiltered["results"]] == [fact_id]
        assert json.loads(tools.memory_search_tool.func(runtime, QUERY, category="")) == {"results": [], "count": 0}
    finally:
        manager.close()


def test_fts5_engine_filters_empty_category_before_ranking():
    engine = FTS5Retrieval()
    try:
        engine.index_fact("other", QUERY, confidence=1.0)
        engine.index_fact("match", QUERY, category="", confidence=0.1)
        assert [item["id"] for item in engine.search(QUERY, top_k=1, category="")] == ["match"]
    finally:
        engine.close()


def test_failed_sqlite_search_falls_back_to_exact_canonical_scope(manager, caplog, tmp_path):
    _, visible = manager.create_fact(QUERY + " current", user_id=OWNER, agent_name=AGENT)
    manager.create_fact(QUERY + " preference", user_id=OWNER, agent_name=AGENT, category="preference")
    manager.create_fact(QUERY + " other agent", user_id=OWNER, agent_name="agent-other")
    manager.create_fact(QUERY + " other user", user_id="owner-other", agent_name=AGENT)
    assert manager.warm_retrieval()
    manager._storage._retrieval._engine._conn.execute("DROP TABLE memory_fts")
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        manager._storage.search_facts(QUERY, scopes=[SCOPE])
    results = manager.search(QUERY, user_id=OWNER, agent_name=AGENT, category="context")
    assert [item["id"] for item in results] == [visible]
    assert manager.search(QUERY, user_id=OWNER, agent_name=AGENT, category="") == []
    assert any(record.levelno == logging.WARNING and "substring fallback" in record.message for record in caplog.records)
    _check_logs(caplog, tmp_path, visible)
