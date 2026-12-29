"""Regression anchor: a backend that takes names is looked up, asked and told to remove off the event loop.

Which class is configured can mean importing it, and ``remove`` is a blocking call of the backend.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from deerflow.agents.memory import manager as host
from deerflow.agents.memory import reach
from deerflow.agents.memory.clearings import clear_recorded, clearing_for_flush
from deerflow.config import memory_config
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence import engine, models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base
from deerflow.persistence.memory_clearings import MemoryState

pytestmark = pytest.mark.asyncio


async def test_a_persons_memory_by_name_keeps_the_event_loop_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    made = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/work.db")
    monkeypatch.setattr(engine, "_session_factory", async_sessionmaker(made, expire_on_commit=False))
    monkeypatch.setattr(engine, "_engine_loop", asyncio.get_running_loop())
    monkeypatch.setattr(memory_config, "_memory_config", MemoryConfig(manager_class="_named_memory_backend:NamedMemoryBackend", backend_config={"storage_path": str(tmp_path / "home")}))
    monkeypatch.setattr(host, "_memory_manager", None)
    monkeypatch.delitem(sys.modules, "_named_memory_backend", raising=False)
    try:
        async with made.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

        # Before anything built the backend, as after a start that finds a long conversation.
        state = await clearing_for_flush(SimpleNamespace(context={"user_id": "ann"}), "helper")
        assert isinstance(state, MemoryState) and host._memory_manager is None

        manager = await reach.of_person("ann", "helper", write=True)
        probe, removed = tmp_path / "probe.txt", []
        monkeypatch.setattr(type(manager), "remove", lambda _self, names: (probe.write_text("removed"), removed.extend(names)))
        await clear_recorded(reach.installation(), "ann", None, lambda: None)
        assert [name.agent_name for name in removed] == [None, "helper"] and state.write in removed
        assert await reach.remove_names([state.write]) == ()
        await reach.agent_deleted("ann", "helper")
        assert (await reach.to_learn(None, [], user_id="ann", agent_name="helper")) is not None
    finally:
        await made.dispose()
