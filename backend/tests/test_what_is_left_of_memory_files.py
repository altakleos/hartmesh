"""Old files cannot bring back a memory after a clearing, even with a different backend in use."""

import asyncio
import inspect
from types import SimpleNamespace

import pytest
from _named_memory_backend import NamedMemoryBackend
from test_memories_move_out_of_files import BAKER, RYE, TRAM, folder, keep, spoil
from test_memories_move_out_of_files import config as config
from test_memories_move_out_of_files import files as files
from test_memories_move_out_of_files import pool as pool
from test_people_memory_in_rows import ANN, BEN, add, clearing, texts
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template
from test_what_a_deletion_leaves_of_a_memory import on_loop

from app.gateway.account_data import removal
from app.gateway.routers import agents as agent_routes
from deerflow.agents.memory import clearings, database_storage, memory_files, reach, removals
from deerflow.persistence.memory_clearings import MemoryClearings


@pytest.fixture
def backups(config):
    """A file save that stopped just before writing its journal."""
    recovery = folder(config) / ".recovery"
    operation = recovery / ("a" * 32)
    operation.mkdir(parents=True)
    (operation / "memory.json").write_text("old summary")
    (operation / "fact_one.md").write_text("old fact")
    return recovery


def test_a_whole_clear_removes_backups_without_a_journal(process, backups, tmp_path):
    elsewhere = tmp_path / "unrelated"
    elsewhere.write_text("keep")
    (backups / "link").symlink_to(elsewhere)
    process().clear_memory(user_id=ANN)
    assert not backups.exists()
    assert elsewhere.read_text() == "keep"


def test_the_recovery_folder_can_be_a_link(config, process, tmp_path):
    elsewhere = tmp_path / "unrelated"
    elsewhere.mkdir()
    folder(config).mkdir(parents=True)
    recovery = folder(config) / ".recovery"
    recovery.symlink_to(elsewhere, target_is_directory=True)
    process().clear_memory(user_id=ANN)
    assert not recovery.is_symlink() and elsewhere.is_dir()


@pytest.fixture
def kept(config, files, pool, monkeypatch):
    settings = SimpleNamespace(backend_config={"storage_path": config.storage_path})
    monkeypatch.setattr(database_storage, "people_in_database", lambda: True)
    for module in (removal, removals):
        monkeypatch.setattr(module, "get_memory_config", lambda: settings)
    path = spoil(config, keep(files, RYE, agent=BAKER), agent=BAKER)
    memory_files.move(pool, config)
    assert path.exists()
    return path


@pytest.mark.asyncio
async def test_deleting_an_agent_removes_its_unreadable_file_and_refuses_a_backup(db, kept, monkeypatch, config, pool, files, process):
    monkeypatch.setattr(reach, "installation", object)
    async with on_loop(db) as sf:
        record = MemoryClearings(sf)
        assert await record.confirm(await record.begin(ANN, BAKER, renews=True))
        await reach.agent_deleted(ANN, BAKER)
    assert not kept.exists()
    assert clearing(db, BAKER).files == memory_files.MOVED
    keep(files, RYE, agent=BAKER)
    await asyncio.to_thread(memory_files.move, pool, config)
    assert not await asyncio.to_thread(texts, process(), BAKER)


@pytest.mark.asyncio
@pytest.mark.parametrize("replaced", [False, True])
async def test_deleting_an_agent_created_after_the_first_look_removes_its_files(db, kept, monkeypatch, replaced):
    store = SimpleNamespace(owns=lambda _name, *, user_id: False)
    monkeypatch.setattr(agent_routes, "_require_agents_api_enabled", lambda: None)
    monkeypatch.setattr(agent_routes, "get_effective_user_id", lambda: ANN)
    monkeypatch.setattr(agent_routes, "get_agent_store", lambda: store)
    after = SimpleNamespace(owns=lambda _name, *, user_id: replaced)
    monkeypatch.setattr("deerflow.persistence.agents.get_agent_store", lambda: after)
    monkeypatch.setattr(agent_routes, "_delete_agent_with_memory_cancel", lambda _name, _user_id: "deleted")
    monkeypatch.setattr(reach, "installation", object)
    async with on_loop(db) as sf:
        monkeypatch.setattr(clearings, "open_session_factory", lambda: sf)
        await inspect.unwrap(agent_routes.delete_agent)(BAKER, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace())))
    assert kept.exists() == replaced
    assert clearing(db, BAKER).files == (memory_files.KEPT if replaced else memory_files.MOVED)


@pytest.mark.asyncio
@pytest.mark.parametrize("agent", [None, BAKER])
async def test_clearing_under_a_service_also_empties_the_rows_of_the_default_backend(db, kept, monkeypatch, process, agent):
    manager = NamedMemoryBackend.from_config({})
    memory = process()
    await asyncio.to_thread(add, memory, TRAM)
    await asyncio.to_thread(add, memory, RYE, BAKER)
    await asyncio.to_thread(add, memory, RYE, BAKER, BEN)
    before = clearing(db, BAKER).number
    async with on_loop(db) as sf:
        monkeypatch.setattr(clearings, "open_session_factory", lambda: sf)
        await clearings.clear_recorded(manager, ANN, agent, lambda: pytest.fail("Asked for a second clearing"))
    assert not await asyncio.to_thread(texts, memory, BAKER)
    assert await asyncio.to_thread(texts, memory) == ([TRAM] if agent else [])
    assert await asyncio.to_thread(texts, memory, BAKER, BEN) == [RYE]
    assert clearing(db, BAKER).number == before + 1
    assert not kept.exists()
    assert clearing(db, agent or "").files == (memory_files.MOVED if agent else memory_files.CLEARED_ALL)


@pytest.mark.asyncio
async def test_account_removal_revisits_leftovers_outside_the_data_folder_even_with_a_service(db, kept, backups, monkeypatch):
    monkeypatch.setattr(removal, "backend_of_people", lambda: NamedMemoryBackend.from_config({}))
    async with on_loop(db) as sf:
        work = removal.Removal(None, sf)
        await work._own_memory(SimpleNamespace(account_id=ANN))
        assert not kept.exists()
        assert not backups.exists()
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_text("another copy")
        await work._own_memory(SimpleNamespace(account_id=ANN))
        assert not kept.exists()
