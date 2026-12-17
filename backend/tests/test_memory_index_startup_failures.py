"""Operational startup failures must not be treated as index corruption."""

import sqlite3
from contextlib import closing
from unittest.mock import Mock

import pytest

from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.config import DeerMemConfig
from deerflow.agents.memory.backends.deermem.deermem.core import retrieval, storage


def test_unavailable_index_directory_preserves_target_and_scoped_search(tmp_path, caplog):
    root = tmp_path / "canonical"
    config = {"storage_path": str(root), "token_counting": "char"}
    scope = {"user_id": "fixture-owner", "agent_name": "fixture-agent"}
    with closing(DeerMem(backend_config={**config, "retrieval_adapter": ""})) as writer:
        _, visible = writer.create_fact("fixturequery visible", **scope)
        writer.create_fact("fixturequery preference", category="preference", **scope)
        writer.create_fact("fixturequery other user", user_id="other-owner", agent_name=scope["agent_name"])
        writer.create_fact("fixturequery other agent", agent_name="other-agent", user_id=scope["user_id"])

    target = tmp_path / "fixture-index-path"
    target.write_bytes(b"existing file")
    caplog.clear()
    with closing(DeerMem(backend_config={**config, "retrieval_index_path": str(target)})) as reader:
        assert reader._storage.retrieval_status()["mode"] == "substring_fallback"
        results = reader.search("TUREQUERY", category="context", **scope)
        assert [fact["id"] for fact in results] == [visible]
        assert reader.search("fixturequery", category="", **scope) == []

    assert target.read_bytes() == b"existing file"
    assert not (root / ".retrieval").exists()
    warnings = [record for record in caplog.records if record.name == retrieval.__name__ and record.levelname == "WARNING"]
    assert len(warnings) == 1 and "use substring retrieval" in warnings[0].message
    assert warnings[0].exc_info is None
    for value in (str(tmp_path), target.name, "fixturequery", visible, *scope.values()):
        assert value not in caplog.text


def test_bundled_index_resolution_only_downgrades_io_errors(monkeypatch, caplog):
    error = PermissionError("fixture-resolution-detail")
    monkeypatch.setattr(retrieval, "retrieval_index_directory", Mock(side_effect=[error, ValueError("invalid configuration")]))
    assert retrieval.create_fts5_retrieval(DeerMemConfig()) is None
    assert "PermissionError" in caplog.text and str(error) not in caplog.text
    with pytest.raises(ValueError, match="invalid configuration"):
        retrieval.create_fts5_retrieval(DeerMemConfig())


def test_index_failure_reports_configured_relevance_search(tmp_path, caplog):
    target = tmp_path / "index"
    target.write_bytes(b"existing file")
    config = DeerMemConfig(storage_path=str(tmp_path), retrieval_index_path=str(target), retrieval_relevance_enabled=True)
    assert retrieval.create_fts5_retrieval(config) is None
    assert "relevance ranking" in caplog.text
    assert "substring" not in caplog.text


def _unavailable_custom_adapter(config):
    raise PermissionError("custom adapter failed")


def test_custom_adapter_io_error_still_fails_startup():
    with pytest.raises(ValueError, match="retrieval_adapter") as failure:
        storage.create_storage(DeerMemConfig(retrieval_adapter=f"{__name__}._unavailable_custom_adapter"))
    assert isinstance(failure.value.__cause__, PermissionError)


@pytest.mark.parametrize("code", [sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_READONLY, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_ERROR])
def test_operational_startup_failure_preserves_existing_index(tmp_path, monkeypatch, code, caplog):
    config = DeerMemConfig(storage_path=str(tmp_path))
    adapter = retrieval.create_fts5_retrieval(config)
    adapter._engine.index_fact("existing", "remember deployment preference")
    adapter.close()
    index = tmp_path / ".retrieval" / "memory-fts5.sqlite3"
    original = index.read_bytes()
    attempts = []

    def unavailable(self):
        attempts.append(self)
        error = sqlite3.OperationalError("temporary startup failure")
        error.sqlite_errorcode = code
        raise error

    with monkeypatch.context() as patched:
        patched.setattr(retrieval.FTS5Retrieval, "_init_schema", unavailable)
        assert retrieval.create_fts5_retrieval(config) is None

    assert index.read_bytes() == original
    assert len(attempts) == 1
    assert "OperationalError" in caplog.text
    assert "temporary startup failure" not in caplog.text
    assert "use substring retrieval" in caplog.text
    recovered = retrieval.FTS5Retrieval(index)
    try:
        assert [fact["id"] for fact in recovered.search("deployment")] == ["existing"]
    finally:
        recovered.close()


def test_corruption_recovery_omits_sqlite_and_filesystem_details(tmp_path, monkeypatch, caplog):
    errors = [sqlite3.DatabaseError("private-index-detail"), PermissionError(str(tmp_path))]
    errors[0].sqlite_errorcode = sqlite3.SQLITE_CORRUPT

    def fail(self):
        raise errors.pop(0)

    monkeypatch.setattr(retrieval.FTS5Retrieval, "_init_schema", fail)
    assert retrieval.create_fts5_retrieval(DeerMemConfig(storage_path=str(tmp_path))) is None
    assert errors == []
    warnings = [r for r in caplog.records if r.name == retrieval.__name__ and r.levelname == "WARNING"]
    assert len(warnings) == 2
    assert "recreating" in warnings[0].message and "DatabaseError" in warnings[0].message
    assert "use substring retrieval" in warnings[1].message and "PermissionError" in warnings[1].message
    assert all(r.exc_info is None for r in warnings)
    assert "private-index-detail" not in caplog.text
    assert str(tmp_path) not in caplog.text
