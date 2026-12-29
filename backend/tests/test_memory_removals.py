"""Removing what nobody reads any more: from the service, from the default backend's files, for an account."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import sqlite3
import threading
from collections import Counter
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import sqlalchemy as sa
from _mem0_standin import Mem0StandIn
from _named_memory_backend import NamedMemoryBackend
from langchain_core.messages import AIMessage, HumanMessage
from support.account_data import KEPT
from test_account_goes_completely import _delete, company
from test_chat_goes_completely import copies as copies
from test_chat_goes_completely import lived_in_postgres as lived_in_postgres
from test_chat_goes_completely import lived_in_sqlite as lived_in_sqlite

from app.gateway.account_data import removal
from app.gateway.auth import account_work
from app.gateway.message_times import stamp_accepted
from deerflow.agents.memory import manager as host
from deerflow.agents.memory import reach, removals
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.core.storage import FileMemoryStorage
from deerflow.agents.memory.backends.mem0.mem0_manager import Mem0Manager
from deerflow.agents.memory.manager import InstanceMemoryName, PersonMemoryName
from deerflow.agents.memory.names import memory_text
from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
from deerflow.config import memory_config
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence import engine
from deerflow.persistence.memory_clearings import InstanceMemoryNameLeftRow, MemoryClearings

OLD, NEW, OTHER = PersonMemoryName("ann", None, 0), PersonMemoryName("ann", None, 1), PersonMemoryName("ann", "helper", 0)
# Of the private synth that is deleted with the account.
OF_A_SYNTH = (InstanceMemoryName(KEPT["s-ann"], 2), InstanceMemoryName(KEPT["s-ann"], 1))


def keep(backend, *names):
    for name in names:
        backend.store.kept[memory_text(name)] = [{"content": "Likes tea"}]


# --- the service ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_what_the_service_refuses_is_named_and_the_rest_is_gone():
    backend = NamedMemoryBackend()
    keep(backend, OLD, OTHER)
    backend.store.refuse(OLD)
    assert await removals.remove_from(backend, [OLD, OTHER]) == (OLD,)
    assert set(backend.store.kept) == {"ann"}
    assert await removals.remove_from(backend, []) == ()


@pytest.mark.asyncio
async def test_an_unexpected_failure_leaves_every_name(caplog):
    class Broken(NamedMemoryBackend):
        def remove(self, names):
            raise RuntimeError("https://service.example/secret")

    assert await removals.remove_from(Broken(), [OLD, OTHER]) == (OLD, OTHER)
    assert "secret" not in caplog.text


@pytest.mark.asyncio
async def test_nobody_waits_longer_than_the_limit_and_the_removal_goes_on():
    goes_on, ended = threading.Event(), threading.Event()

    class Slow(NamedMemoryBackend):
        def remove(self, names):
            assert goes_on.wait(20)
            super().remove(names)
            ended.set()

    backend = Slow()
    keep(backend, OLD)
    assert await asyncio.wait_for(removals.remove_from(backend, [OLD], seconds=0.05), 5) == (OLD,)
    assert backend.store.kept
    goes_on.set()
    assert await asyncio.to_thread(ended.wait, 20)
    assert not backend.store.kept


@pytest.mark.asyncio
async def test_removals_that_hang_hold_up_no_copy_of_the_default_backend(files):
    goes_on = threading.Event()

    class Hanging(NamedMemoryBackend):
        def remove(self, names):
            goes_on.wait(20)

    try:
        for _ in range(4):
            assert await removals.remove_from(Hanging(), [OLD], seconds=0.01) == (OLD,)
        assert await removals.empty_default_copy("ann", seconds=10)
        assert files.held() == set()
    finally:
        goes_on.set()


@pytest.mark.asyncio
async def test_a_backend_without_names_is_not_built_to_remove_some(monkeypatch):
    monkeypatch.setattr(host, "_memory_manager", None)
    monkeypatch.setattr(memory_config, "_memory_config", MemoryConfig(manager_class="deermem"))
    assert await reach.remove_names([OLD]) == ()
    assert host._memory_manager is None


# --- the default backend's files ----------------------------------------------------------


@pytest.fixture
def files(tmp_path, monkeypatch):
    """The files of the default backend, while the settings name another one."""
    default = DeerMem.from_config({"storage_path": str(tmp_path)})
    monkeypatch.setattr(removals, "get_memory_config", lambda: MemoryConfig(manager_class="mem0", backend_config={"storage_path": str(tmp_path)}))

    def held(agent=None, user="ann", folder=tmp_path):
        fresh = DeerMem.from_config({"storage_path": str(folder), "retrieval_adapter": ""})
        return {fact["content"] for fact in fresh.get_memory(user_id=user, agent_name=agent)["facts"]}

    def indexed():
        with sqlite3.connect(tmp_path / ".retrieval/memory-fts5.sqlite3") as index:
            return set(index.execute("SELECT scope_user, scope_agent FROM memory_fts"))

    for user, agent in (("ann", None), ("ann", "helper"), ("ann", "scout"), ("ben", "helper")):
        default.create_fact("Likes tea", user_id=user, agent_name=agent)
        assert [found["content"] for found in default.search("tea", user_id=user, agent_name=agent)] == ["Likes tea"]
    default.close()
    return SimpleNamespace(held=held, indexed=indexed, folder=tmp_path)


@pytest.mark.asyncio
async def test_one_agents_copy_is_emptied_alone(files):
    assert await removals.empty_default_copy("ann", "Helper")
    assert [files.held(), files.held("helper"), files.held("scout"), files.held("helper", "ben")] == [{"Likes tea"}, set(), {"Likes tea"}, {"Likes tea"}]
    assert files.indexed() == {('"ann"', '"__default__"'), ('"ann"', '"scout"'), ('"ben"', '"helper"')}


@pytest.mark.asyncio
async def test_the_whole_copy_is_emptied_for_that_person_alone(files):
    assert await removals.empty_default_copy("ann")
    assert [files.held(), files.held("helper"), files.held("scout"), files.held("helper", "ben")] == [set(), set(), set(), {"Likes tea"}]
    assert files.indexed() == {('"ben"', '"helper"')}


@pytest.mark.asyncio
@pytest.mark.parametrize("agent", [None, "helper"])
async def test_nothing_is_made_where_the_default_backend_kept_nothing(files, agent):
    configured = files.folder / "users/cleo/agents/helper/config.yaml"
    configured.parent.mkdir(parents=True)
    configured.write_text("name: helper")
    before = {path for path in files.folder.rglob("*")}
    assert await removals.empty_default_copy("cleo", agent) and await removals.empty_default_copy("dora", agent)
    assert {path for path in files.folder.rglob("*")} == before


@pytest.mark.asyncio
async def test_a_copy_that_cannot_be_emptied_is_said(files, monkeypatch):
    def full(*_args, **_kwargs):
        raise OSError("disk")

    monkeypatch.setattr(FileMemoryStorage, "clear_all", full)
    assert not await removals.empty_default_copy("ann")


@pytest.mark.asyncio
@pytest.mark.parametrize("agent", [None, "helper"])
@pytest.mark.parametrize("left", ["an unfinished write", "an agent's items", "an agent's older file"])
async def test_a_copy_is_emptied_whatever_is_there_of_it(files, tmp_path, left, agent):
    """One of the files is enough to bring the content back, also without the person's ``memory.json``."""
    home = files.folder / "users/ben"
    [fact] = (home / "agents/helper/facts").rglob("*.md")
    if left == "an unfinished write":
        kept = home / ".recovery/one"
        kept.mkdir(parents=True)
        (home / "memory.json").rename(kept / "memory.json")
        fact.rename(kept / fact.name)
        (home / "agents").rename(tmp_path / "elsewhere")
        journal = {"operationId": "one", "state": "prepared", "agentName": "helper", "expectedRevision": 1, "factIds": [], "oldEntries": {fact.stem: {"path": str(fact.relative_to(home))}}}
        (home / ".memory.journal.json").write_text(json.dumps(journal))
    else:
        (home / "memory.json").unlink()
    if left == "an agent's older file":
        (home / "agents/helper/facts").rename(tmp_path / "elsewhere")
        (home / "agents/helper/memory.json").write_text(json.dumps({"facts": [{"id": "old", "content": "Likes tea", "category": "context", "confidence": 0.9}]}))
    before = tmp_path / "before"
    shutil.copytree(files.folder / "users", before / "users")
    assert files.held("helper", "ben", before) == {"Likes tea"}, "it would come back"
    assert await removals.empty_default_copy("ben", agent)
    assert files.held("helper", "ben") == set()


# --- an account ---------------------------------------------------------------------------


def test_an_accounts_removal_asks_for_every_name_until_none_is_left(copies, tmp_path, monkeypatch, caplog):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            backend = NamedMemoryBackend()
            made.memory = backend
            clearings = MemoryClearings(made.sf)
            await clearings.names("ann", "helper")
            await clearings.renew("ann")
            names = await clearings.names_so_far("ann", current=True)
            assert {OLD, NEW, OTHER} < set(names)
            keep(backend, *names, PersonMemoryName("ben"))
            backend.store.refuse(OTHER)
            await _delete(made)
            await made.space_is_reclaimed()
            for _ in range(3):
                await made.look()
            assert "memory" in await made.standing()
            assert set(backend.store.kept) == {memory_text(OTHER), "ben"}
            assert memory_text(OTHER) in caplog.text
            # An agent whose first name came late is asked for too.
            late = (await clearings.names("ann", "late")).write
            keep(backend, late)
            backend.store.refused.clear()
            backend.store.calls.clear()
            await made.finish()
            assert set(backend.store.kept) == {"ben"}
            # Every look asks for all, the last one after their rows went.
            asked = Counter(text for operation, _bound, texts in backend.store.calls if operation == "remove" for text in texts)
            assert set(asked) == {memory_text(name) for name in (*names, late, *OF_A_SYNTH)}
            assert min(asked.values()) == max(asked.values()) > 1

    with caplog.at_level(logging.WARNING, removal.__name__):
        asyncio.run(body())


def test_a_row_that_names_no_memory_does_not_hold_up_an_accounts_removal(copies, tmp_path, monkeypatch, caplog):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            backend = NamedMemoryBackend()
            made.memory = backend
            async with made.sf() as session, session.begin():
                session.add_all([InstanceMemoryNameLeftRow(account_id="ann", instance_id="no\nid", epoch=2), InstanceMemoryNameLeftRow(account_id="ann", instance_id="b" * 32, epoch=2)])
            keep(backend, *OF_A_SYNTH, InstanceMemoryName("b" * 32, 1), InstanceMemoryName("b" * 32, 2), OLD, PersonMemoryName("ben"))
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            assert set(backend.store.kept) == {"ben"}
            async with made.sf() as session:
                assert await session.scalar(sa.select(sa.func.count()).select_from(InstanceMemoryNameLeftRow).where(InstanceMemoryNameLeftRow.account_id == "ann")) == 0

    with caplog.at_level(logging.WARNING, removal.__name__):
        asyncio.run(body())
    assert caplog.text.count(r"'no\nid'") == 1 and "ValueError" not in caplog.text


def test_what_the_service_stores_after_the_first_removal_goes_with_the_last_look(copies, tmp_path, monkeypatch):
    stores_late = (OLD, NEW, OTHER, *OF_A_SYNTH)

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            backend = made.memory = NamedMemoryBackend()
            clearings = MemoryClearings(made.sf)
            await clearings.names("ann", "helper")
            await clearings.renew("ann")
            await _delete(made)
            await made.space_is_reclaimed()
            rows, late = removal.Removal._rows, []

            async def then_stored(self, mine, waiting):
                number = await rows(self, mine, waiting)
                if number and "memory" not in waiting and not late:
                    async with made.sf() as session:
                        late.extend([await session.scalar(sa.text(f"SELECT count(*) FROM {table} = 'ann'")) for table in ("memory_clearings WHERE user_id", "instance_memory_names_left WHERE account_id")])
                    keep(backend, *stores_late)
                return number

            monkeypatch.setattr(removal.Removal, "_rows", then_stored)
            await made.finish()
            assert late == [0, 0], "the rows with the names were gone"
            assert backend.store.kept == {}

    asyncio.run(body())


def test_an_account_with_names_in_mem0_is_removed_under_another_backend(copies, tmp_path, monkeypatch):
    service = Mem0StandIn().install(monkeypatch)

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            clearings = MemoryClearings(made.sf)
            await clearings.names("ann", "helper")
            await clearings.renew("ann")
            for name in await clearings.names_so_far("ann", current=True):
                service.seed("Likes tea", user_id=memory_text(name))
            held = len(service.records)
            await _delete(made)  # Another backend than mem0 is in use: the company's own.
            await made.space_is_reclaimed()
            await made.finish()
            assert "ann" in made.memory.cleared
            async with made.sf() as session:
                assert "ann" not in await account_work.removing(session)
                for table in ("memory_clearings WHERE user_id", "instance_memory_names_left WHERE account_id"):
                    assert await session.scalar(sa.text(f"SELECT count(*) FROM {table} = 'ann'")) == 0
            assert service.calls == [] and len(service.records) == held

    asyncio.run(body())


@pytest.mark.parametrize("kind", ["invented", "mem0"])
def test_what_is_handed_over_after_an_account_was_removed_reaches_no_backend(copies, tmp_path, monkeypatch, kind):
    service = Mem0StandIn().install(monkeypatch)

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            monkeypatch.setattr(engine, "_session_factory", made.sf)
            monkeypatch.setattr(engine, "_engine_loop", asyncio.get_running_loop())
            backend = made.memory = NamedMemoryBackend() if kind == "invented" else Mem0Manager.from_config({"startup_policy": "tolerate"})

            def added():
                if kind == "invented":
                    return len([call for call in backend.store.calls if call[0] == "add"])
                return len(service.requests("POST", "/v3/memories/add/"))

            async def hand_over():
                for agent in (None, "helper"):
                    [question] = stamp_accepted({"messages": [HumanMessage(content="Likes tea", id="q")]}, datetime.now(UTC).isoformat())["messages"]
                    runtime = SimpleNamespace(context={"thread_id": "desk", "user_id": "ann", **({"agent_name": agent} if agent else {})})
                    await MemoryMiddleware(agent_name=agent).aafter_agent({"messages": [question, AIMessage(content="Noted.", id="a")]}, runtime)

            await MemoryClearings(made.sf).renew("ann")
            await hand_over()
            assert added() == 2
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            await hand_over()
            assert added() == 2

    asyncio.run(body())


def test_a_memory_service_that_cannot_be_opened_is_said_with_the_reason(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            await _delete(made)
            monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", MagicMock(side_effect=OSError("settings")))
            await made.look()
            async with made.sf() as session:
                said = (await account_work.removing(session))["ann"]
            assert list(said["because"]) == [removal._REFUSED]

    asyncio.run(body())


def test_an_accounts_removal_holds_no_thread_of_the_file_pool(copies, tmp_path, monkeypatch):
    where = []

    class Watching(NamedMemoryBackend):
        def remove(self, names):
            where.append(threading.current_thread().name)
            super().remove(names)

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            made.memory = Watching()
            await _delete(made)
            await made.look()
        assert where and all(name.startswith("memory-removal") for name in where)

    asyncio.run(body())
