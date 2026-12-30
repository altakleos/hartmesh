"""A Gateway starts serving only after moving the installation's memory files."""

import asyncio
import threading
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from test_gateway_run_recovery import _fake_context
from test_memories_move_out_of_files import BAKER, RYE, TRAM, keep, left
from test_memories_move_out_of_files import config as config
from test_memories_move_out_of_files import files as files
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template
from test_people_memory_in_rows import texts

from app.gateway import deps
from deerflow.agents.memory import memory_files, vectors
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence import engine


@pytest.mark.parametrize("kind", ["deermem", "mem0", "disabled", "failed"])
@pytest.mark.asyncio
async def test_gateway_moves_after_the_schema_is_ready_and_before_serving(kind, db, config, files, process, monkeypatch, caplog):
    keep(files, TRAM)
    keep(files, RYE, agent=BAKER)
    memory = MemoryConfig(enabled=kind != "disabled", manager_class="mem0" if kind == "mem0" else "deermem", backend_config={"storage_path": config.storage_path})
    database = SimpleNamespace(
        backend="postgres" if db.dialect == "postgresql" else "sqlite",
        app_sync_sqlalchemy_url=db.engine.url.render_as_string(hide_password=False),
        checkpoint_channel_mode="full",
        checkpoint_delta=SimpleNamespace(snapshot_frequency=10),
    )
    settings = SimpleNamespace(memory=memory, database=database, run_events=SimpleNamespace(backend="memory"))
    order, main = [], threading.get_ident()
    move = memory_files.move

    def moving(pool, settings):
        order.append("move")
        assert threading.get_ident() != main
        if kind == "failed":
            raise OSError("private database address")
        return move(pool, settings)

    class Ready(Exception):
        pass

    monkeypatch.setattr("deerflow.runtime.make_stream_bridge", lambda _: _fake_context(None))
    monkeypatch.setattr(engine, "init_engine_from_config", AsyncMock(side_effect=lambda _: order.append("schema")))
    monkeypatch.setattr(engine, "close_engine", AsyncMock())
    monkeypatch.setattr(memory_files, "move", moving)
    monkeypatch.setattr(deps, "_pin_provider_accounts_to_their_issuer", AsyncMock(side_effect=Ready))
    with pytest.raises(RuntimeError if kind == "failed" else Ready):
        async with deps.langgraph_runtime(FastAPI(), settings):
            pytest.fail("A request was admitted")
    assert order == ["schema", "move"]
    if kind == "failed":
        assert "could not be moved" in caplog.text and "private database address" not in caplog.text
        assert left(config)
    else:
        assert not left(config)
        backend = process()
        assert await asyncio.to_thread(texts, backend) == [TRAM]
        assert await asyncio.to_thread(texts, backend, BAKER) == [RYE]


@pytest.mark.parametrize(("backend", "options"), [("memory", {}), ("sqlite", {"storage_class": "own.Custom"}), ("postgres", {"retrieval_adapter": "own.Custom"})])
def test_gateway_leaves_files_for_other_storage_and_search(monkeypatch, backend, options):
    monkeypatch.setattr(memory_files, "move", lambda *_: pytest.fail("unexpected move"))
    memory_files.move_at_start(MemoryConfig(backend_config=options), SimpleNamespace(backend=backend))


@pytest.mark.asyncio
async def test_the_gateway_owns_the_vector_worker_even_if_later_startup_fails(monkeypatch):
    database = SimpleNamespace(backend="sqlite", checkpoint_channel_mode="full", checkpoint_delta=SimpleNamespace(snapshot_frequency=10))
    settings = SimpleNamespace(memory=MemoryConfig(), database=database, run_events=SimpleNamespace(backend="memory"))
    order = []

    class StopHere(Exception):
        pass

    @asynccontextmanager
    async def background(memory, storage):
        assert memory is settings.memory and storage is database
        order.append("start")
        try:
            yield
        finally:
            order.append("stop")

    monkeypatch.setattr("deerflow.runtime.make_stream_bridge", lambda _: _fake_context(None))
    monkeypatch.setattr(engine, "init_engine_from_config", AsyncMock(side_effect=lambda _: order.append("schema")))
    monkeypatch.setattr(engine, "close_engine", AsyncMock(side_effect=lambda: order.append("close")))
    monkeypatch.setattr(engine, "get_session_factory", lambda: None)
    monkeypatch.setattr(memory_files, "move_at_start", lambda *_: order.append("move"))
    monkeypatch.setattr(deps, "_pin_provider_accounts_to_their_issuer", AsyncMock())
    monkeypatch.setattr(vectors, "background", background)

    def fail_later(_config):
        raise StopHere

    monkeypatch.setattr("deerflow.runtime.checkpointer.async_provider.make_checkpointer", fail_later)
    with pytest.raises(StopHere):
        async with deps.langgraph_runtime(FastAPI(), settings):
            pytest.fail("A request was admitted")
    assert order == ["schema", "move", "start", "stop", "close"]
