"""Importing into a memory and deleting a custom agent clear it: older messages teach it nothing.

No save finds the change without its record. As in ``test_cleared_memory_stays_cleared``
the scripted model and the stand-in for a remote service remember every sentence they are shown.
"""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import json
import os
import shutil
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from langchain_core.messages import AIMessage
from test_cleared_memory_stays_cleared import ANN, WAIT, Chat, RemoteMemory, _gate
from test_cleared_memory_stays_cleared import at_home as at_home
from test_compaction_learns_once import AUTUMN, NEOVIM, RUST, TEA
from test_memory_clearing_records import url as url

from app.gateway.routers import agents as agent_routes
from app.gateway.routers import memory as memory_routes
from deerflow.agents.memory import clearings
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.core.paths import DEFAULT_AGENT_BUCKET
from deerflow.agents.memory.backends.deermem.deermem.core.storage import FileMemoryStorage, MemoryLockTimeout, MemoryStorage, MemoryStorageCorruption, create_empty_memory
from deerflow.agents.memory.clearings import change_recorded
from deerflow.agents.memory.manager import MemoryConflictError, MemoryCorruptionError
from deerflow.config.paths import Paths
from deerflow.persistence import engine
from deerflow.persistence.agents import AgentExistsError
from deerflow.persistence.agents.file import FileAgentStore
from deerflow.persistence.agents.model import AgentRow
from deerflow.persistence.agents.sql import SqlAgentStore
from deerflow.persistence.memory_clearings import MemoryClearings
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.user_context import reset_current_user, set_current_user


class ImportingRemote(RemoteMemory):
    """A memory in another service that can also be replaced."""

    def get_memory(self, *, user_id=None, agent_name=None):
        return {"facts": [{"id": f"f{n}", "content": fact} for n, fact in enumerate(sorted(self.kept.get((user_id, agent_name and agent_name.lower()), ())))]}

    def import_memory(self, memory_data, *, user_id=None, agent_name=None):
        self.kept[(user_id, agent_name and agent_name.lower())] = {fact["content"] for fact in memory_data["facts"]}
        return self.get_memory(user_id=user_id, agent_name=agent_name)


both = pytest.mark.parametrize("kind", ["deermem", "remote"])
every = pytest.mark.parametrize("kind", ["deermem", "database", "remote"])


def ready(home):
    if type(home.memory) is RemoteMemory:
        home.memory = ImportingRemote(kept={})


async def as_ann(call):
    token = set_current_user(SimpleNamespace(id=ANN))
    try:
        return await call()
    finally:
        reset_current_user(token)


REQUEST = SimpleNamespace(state=SimpleNamespace(), headers={}, app=SimpleNamespace(state=SimpleNamespace()))


async def import_document(document, agent_name=None):
    body = memory_routes.MemoryImportRequest(**document)
    return await as_ann(lambda: inspect.unwrap(memory_routes.import_memory)(body, REQUEST, agent_name))


async def import_into(home, *facts, agent_name=None):
    return await import_document({"facts": [{"id": f"i{number}", "content": fact, "createdAt": "2026-05-01T12:00:00Z"} for number, fact in enumerate(facts)]}, agent_name)


def begin(home, coroutine):
    """From a thread of a save: start it on the host's loop as a request of its own, which knows nothing of that save."""
    return contextvars.Context().run(asyncio.run_coroutine_threadsafe, coroutine, home.loop)


def on_loop(home, coroutine):
    return begin(home, coroutine).result(WAIT)


async def records(home):
    """How many clearings are on record, and how many changes are under way. A row without a time only holds a name."""
    async with home.sf() as session:
        return [await session.scalar(sa.text(f"SELECT count(*) FROM {table}")) for table in ("memory_clearings WHERE cleared_at IS NOT NULL OR main_cleared_at IS NOT NULL", "memory_clearings_pending")]


async def until_under_way(home):
    while not (await records(home))[1]:
        await asyncio.sleep(0.01)


# --- an import ---------------------------------------------------------------------------------


@every
@pytest.mark.parametrize("agent", [None, "Helper"], ids=["main-chat", "one-agent"])
@pytest.mark.parametrize("then", ["goes-on", "restarts", "is-compacted"])
def test_what_was_said_before_an_import_is_not_learned_and_what_comes_after_is(at_home, kind, agent, then):
    async def body(home):
        ready(home)
        chat = Chat(home, agent_name=agent and agent.lower())
        chat.say(TEA)
        await import_into(home, NEOVIM, agent_name=agent)
        assert await records(home) == [1, 0]
        if then == "restarts":
            home.restart()
        chat.say(RUST)
        if then == "is-compacted":
            chat.say("Thanks.")
            await chat.compact()
        else:
            await chat.run()
        assert await chat.remembered() == {NEOVIM, RUST}

    at_home(body, kind)


@every
def test_an_import_into_one_agent_leaves_the_others_and_the_main_chat_learning(at_home, kind):
    async def body(home):
        ready(home)
        chats = [Chat(home, "desk"), Chat(home, "lab", "helper"), Chat(home, "field", "scout")]
        # Each its own: what one memory has, the person's others in the database are not given again.
        for chat, text in zip(chats, (TEA, RUST, AUTUMN), strict=True):
            chat.say(text)
        await import_into(home, NEOVIM, agent_name="HELPER")
        for chat in chats:
            await chat.run()
        assert [await chat.remembered() for chat in chats] == [{TEA}, {NEOVIM}, {AUTUMN}]

    at_home(body, kind)


class Summarizing:
    """Learns like ``Remembering`` and also keeps the first sentence it is shown as a summary."""

    def __init__(self, remembering):
        self.remembering, self.shown = remembering, remembering.shown

    def invoke(self, messages, **options):
        answer = json.loads(self.remembering.invoke(messages, **options).content)
        first = answer["newFacts"][0]["content"] if answer["newFacts"] else "Nothing."
        answer["user"] = {"workContext": {"shouldUpdate": True, "summary": first, "scope": "user", "authority": "descriptive"}}
        return AIMessage(content=json.dumps(answer))


def test_an_import_without_an_agent_covers_the_shared_summaries_so_no_old_conversation_changes_them(at_home):
    async def body(home):
        home.memory._updater._llm = Summarizing(home.model)

        async def summary():
            stored = await asyncio.to_thread(home.memory.get_memory, user_id=ANN)
            return stored["user"]["workContext"]["summary"]

        helper, field = Chat(home, "lab", "helper"), Chat(home, "field", "helper")
        await helper.run(TEA)
        assert await summary() == TEA
        field.say(RUST)
        await import_into(home, NEOVIM)
        shown = len(home.model.shown)
        await field.run()
        assert len(home.model.shown) == shown and await summary() == "" and await helper.remembered() == {TEA}
        await field.run(AUTUMN)
        assert RUST not in home.model.shown[-1] and await summary() == AUTUMN and await helper.remembered() == {TEA, AUTUMN}

    at_home(body)


@pytest.mark.parametrize("agent", [None, "helper"], ids=["main-chat", "one-agent"])
@pytest.mark.parametrize("change", ["import", "delete"])
def test_a_save_that_was_waiting_stores_nothing(at_home, agents, agent, change):
    async def body(home):
        store = agents(home)
        store.create("helper", {}, "", user_id=ANN)
        chat = Chat(home, agent_name="helper")
        chat.say(TEA)
        await chat.end_run()
        if change == "import":
            await import_into(home, NEOVIM, agent_name=agent)
        else:
            with patch.object(DeerMem, "cancel_by_agent", return_value=0):  # As in another process, which nobody tells.
                await delete(home, "helper")
        assert home.memory._queue.pending_count == 1
        await home.save()
        assert home.model.shown == [] and TEA not in await chat.remembered()

    at_home(body)


@pytest.mark.parametrize("change", ["import", "import-everything", "delete"])
def test_a_save_whose_extraction_is_running_stores_nothing(at_home, agents, change):
    async def body(home):
        store = agents(home)
        store.create("helper", {}, "", user_id=ANN)
        chat = Chat(home, agent_name="helper")
        invoke = home.model.invoke

        def meanwhile(messages, **options):
            home.model.invoke = invoke
            on_loop(home, delete(home, "helper") if change == "delete" else import_into(home, NEOVIM, agent_name="helper" if change == "import" else None))
            return invoke(messages, **options)

        home.model.invoke = meanwhile
        await chat.run(TEA)
        assert len(home.model.shown) == 1 and TEA not in await chat.remembered()
        assert change != "delete" or not folder(home).exists()

    at_home(body)


@pytest.mark.parametrize("agent", [None, "helper"], ids=["main-chat", "one-agent"])
@pytest.mark.parametrize("step", [2, 4], ids=["before-the-save", "before-its-place-is-kept"])
def test_an_import_in_another_process_just_before_the_lock_is_taken_leaves_only_what_was_imported(at_home, step, agent):
    """Here the save holds a lock of its process already. The one on the disk it takes next, and asks again with it."""

    async def body(home):
        chat, saving = Chat(home, agent_name=agent), home.memory
        chat.say(TEA)

        def meanwhile():
            home.memory = home.open()  # What another process has: the same files, and none of the locks.
            try:
                on_loop(home, import_into(home, NEOVIM, agent_name=agent))
            finally:
                home.memory = saving

        asked = _gate(home, step, meanwhile)
        await chat.end_run()
        await home.save()
        assert [len(answer) for answer in asked] == ([2, 2, 0, 0] if step == 2 else [2, 2, 2, 2, 0])
        assert await records(home) == [1, 0] and await chat.remembered() == {NEOVIM}
        assert home.memory._storage.get_extraction_watermark("desk", agent_name=agent or DEFAULT_AGENT_BUCKET, user_id=ANN) is None

    at_home(body)


def test_an_import_that_begins_while_a_save_holds_the_lock_ends_as_one_of_the_two(at_home):
    async def body(home):
        chat, importing = Chat(home), []
        chat.say(TEA)

        def meanwhile():
            importing.append(begin(home, import_into(home, NEOVIM)))
            on_loop(home, until_under_way(home))

        _gate(home, 3, meanwhile)
        await chat.run()
        try:
            await asyncio.wrap_future(importing[0])
        except HTTPException as refused:
            # The save was stored while the import had read the memory: it is refused as ever and leaves no record.
            assert refused.status_code == 409
            assert await records(home) == [0, 0] and await chat.remembered() == {TEA}
        else:
            assert await records(home) == [1, 0] and await chat.remembered() == {NEOVIM}

    at_home(body)


@both
@pytest.mark.parametrize("change", ["import", "delete"])
def test_a_save_that_comes_between_the_change_and_its_record_stores_nothing(at_home, agents, kind, change):
    async def body(home):
        ready(home)
        store = agents(home)
        store.create("helper", {}, "", user_id=ANN)
        chat, confirm = Chat(home, agent_name="helper"), MemoryClearings.confirm
        chat.say(TEA)

        async def later(self, token):
            await chat.run()
            await confirm(self, token)

        with patch.object(MemoryClearings, "confirm", later):
            await (import_into(home, NEOVIM, agent_name="helper") if change == "import" else delete(home, "helper"))
        assert TEA not in await chat.remembered()
        await chat.run(RUST)
        assert await chat.remembered() == ({NEOVIM, RUST} if change == "import" else {RUST})

    at_home(body, kind)


REFUSED = {
    "not supported": (NotImplementedError(), 501),
    "invalid": (ValueError("facts"), 400),
    "changed meanwhile": (MemoryConflictError("revision"), 409),
    "cannot be read": (MemoryCorruptionError("damaged"), 500),
}


@both
@pytest.mark.parametrize("why", REFUSED)
def test_a_refused_import_leaves_no_record_and_a_save_that_came_in_between_is_made_up_for(at_home, kind, why):
    async def body(home):
        ready(home)
        chat, (error, status) = Chat(home), REFUSED[why]
        chat.say(TEA)

        def refuse(*_args, **_options):
            on_loop(home, chat.run())
            raise error

        with patch.object(type(home.memory), "import_memory", refuse), pytest.raises(HTTPException) as refused:
            await import_into(home, NEOVIM)
        assert refused.value.status_code == status and await records(home) == [0, 0]
        assert await chat.remembered() == set()
        await chat.run()
        assert await chat.remembered() == {TEA}

    at_home(body, kind)


def test_a_memory_in_the_database_records_its_import_itself(at_home):
    async def body(home):
        with patch.object(MemoryClearings, "begin", side_effect=AssertionError("recorded twice")):
            await import_into(home, NEOVIM, agent_name="helper")
        assert await records(home) == [1, 0] and await home.remembered("helper") == {NEOVIM}

    at_home(body, "database")


def test_a_backend_that_cannot_import_is_not_asked_and_nothing_is_begun(at_home):
    async def body(home):
        with patch.object(MemoryClearings, "begin", side_effect=AssertionError("nothing to record")), pytest.raises(HTTPException) as refused:
            await import_into(home, NEOVIM)
        assert refused.value.status_code == 501
        assert refused.value.detail == "Operation 'import memory' not supported by memory backend 'ReadOnlyMemory'."

    at_home(body, "readonly")


def test_an_import_with_the_same_id_twice_is_refused_by_the_backend_itself(at_home):
    async def body(home):
        chat = Chat(home)
        chat.say(TEA)
        with pytest.raises(HTTPException) as refused:
            await import_document({"facts": [{"id": "same", "content": NEOVIM}, {"id": "same", "content": RUST}]})
        assert refused.value.status_code == 400 and await records(home) == [0, 0]
        await chat.run()
        assert await chat.remembered() == {TEA}

    at_home(body)


@every
def test_an_import_that_changes_nothing_leaves_no_record(at_home, kind):
    async def body(home):
        ready(home)
        await import_into(home, NEOVIM, agent_name="helper")
        first = (await home.clearings.read(ANN, "helper")).cleared_at
        chat = Chat(home, agent_name="helper")
        chat.say(TEA)
        exported = memory_routes.MemoryResponse(**await asyncio.to_thread(home.memory.get_memory, user_id=ANN, agent_name="helper"))
        answer = await import_document(exported.model_dump(exclude_none=True), "helper")
        assert [fact.content for fact in answer.facts] == [NEOVIM]
        assert (await home.clearings.read(ANN, "helper")) == (first, False)
        await chat.run()
        assert await chat.remembered() == {NEOVIM, TEA}

    at_home(body, kind)


@both
def test_if_it_is_not_known_whether_an_import_was_stored_it_counts(at_home, kind):
    async def body(home):
        ready(home)
        chat = Chat(home)
        chat.say(TEA)
        with patch.object(type(home.memory), "import_memory", side_effect=OSError("gone")), pytest.raises(HTTPException) as failed:
            await import_into(home, NEOVIM)
        assert failed.value.status_code == 500 and await records(home) == [1, 0]
        await chat.run(RUST)
        assert await chat.remembered() == {RUST}

    at_home(body, kind)


@every
@pytest.mark.parametrize("agent", [None, "helper"], ids=["main-chat", "one-agent"])
def test_an_empty_document_imported_into_a_memory_never_used_leaves_no_record(at_home, kind, agent):
    async def body(home):
        ready(home)
        chat = Chat(home, agent_name=agent)
        chat.say(TEA)
        await import_document({"facts": []}, agent)
        assert await records(home) == [0, 0]
        await chat.run()
        assert await chat.remembered() == {TEA}
        await import_document({"facts": []}, agent)
        assert await records(home) == [1, 0] and await chat.remembered() == set()

    at_home(body, kind)


@pytest.mark.parametrize("why", ["another-write-does-not-end", "the-person-may-not-write"])
def test_an_import_that_is_not_let_in_leaves_no_record(at_home, why):
    async def body(home):
        chat, storage = Chat(home), home.memory._storage
        chat.say(TEA)
        if why == "another-write-does-not-end":
            storage._config = home.memory._config.model_copy(update={"file_lock_timeout_seconds": 0.1})
            with storage._writing(home.folder / "users" / ANN / "memory.json", None), pytest.raises(HTTPException) as refused:
                await import_into(home, NEOVIM)
            assert (refused.value.status_code, refused.value.detail) == (500, "Failed to import memory data.")
        else:
            storage._config = home.memory._config.model_copy(update={"may_write": lambda _person: False})
            with pytest.raises(RuntimeError, match="Nothing more is remembered"):
                await import_into(home, NEOVIM)
        assert await records(home) == [0, 0]
        storage._config = home.memory._config
        await chat.run()
        assert await chat.remembered() == {TEA}

    at_home(body)


@pytest.mark.parametrize("what", ["the-read-of-what-was-stored", "the-tidying-after-the-store"])
def test_an_import_that_was_stored_counts_whatever_fails_after_it(at_home, what):
    async def body(home):
        chat, load = Chat(home), FileMemoryStorage.load
        await chat.run(RUST)
        chat.say(TEA)

        def damaged(storage, *args, **scope):
            document = load(storage, *args, **scope)
            if any(fact["content"] == NEOVIM for fact in document["facts"]):
                raise MemoryStorageCorruption("damaged")
            return document

        if what == "the-tidying-after-the-store":
            failing = patch.object(FileMemoryStorage, "clear_fact_metadata", side_effect=MemoryLockTimeout("busy"))
        else:
            failing = patch.object(FileMemoryStorage, "load", damaged)
        with failing, pytest.raises(HTTPException) as failed:
            await import_into(home, NEOVIM)
        assert failed.value.status_code == 500 and await records(home) == [1, 0]
        await chat.run()
        assert await chat.remembered() == {NEOVIM}

    at_home(body)


class WholeDocuments(MemoryStorage):
    """A storage of its own kind, which only saves a document whole. What it saved it cannot read."""

    saved = False

    def load(self, agent_name=None, *, user_id=None):
        if self.saved:
            raise MemoryStorageCorruption("damaged")
        return create_empty_memory()

    reload = load

    def save(self, memory_data, agent_name=None, *, user_id=None, expected_revision=None):
        self.saved = True
        return True


def test_an_import_counts_also_if_a_storage_of_another_kind_cannot_read_what_it_saved(at_home):
    async def body(home):
        home.memory._storage = home.memory._updater._storage = WholeDocuments()
        with pytest.raises(HTTPException) as failed:
            await import_into(home, NEOVIM)
        assert failed.value.status_code == 500 and home.memory._storage.saved and await records(home) == [1, 0]

    at_home(body)


def test_an_import_counts_also_when_the_memory_could_not_be_read_before_it(at_home):
    async def body(home):
        ready(home)
        chat = Chat(home)
        chat.say(TEA)
        read = ImportingRemote.get_memory
        with patch.object(ImportingRemote, "get_memory", lambda self, **scope: (_ for _ in ()).throw(OSError()) if not self.kept else read(self, **scope)):
            await import_into(home, NEOVIM)
        await chat.run()
        assert await chat.remembered() == {NEOVIM}

    at_home(body, "remote")


def test_an_import_counts_also_if_the_backend_answers_with_the_document_it_changes(at_home):
    async def body(home):
        home.memory, document = ImportingRemote(kept={}), {"facts": []}

        def replace(_self, memory_data, **_scope):
            document["facts"] = memory_data["facts"]
            return document

        with patch.object(ImportingRemote, "get_memory", return_value=document), patch.object(ImportingRemote, "import_memory", replace):
            await import_into(home, NEOVIM)
        assert await records(home) == [1, 0]

    at_home(body, "remote")


@both
def test_an_import_for_an_account_deleted_meanwhile_leaves_nothing_of_it(at_home, kind):
    async def body(home):
        ready(home)
        async with home.sf() as session, session.begin():
            session.add(UserRow(id=ANN, email="ann@example.com", system_role="user", released_at=datetime.now(UTC)))
        if kind == "deermem":
            with pytest.raises(RuntimeError, match="Nothing more is remembered"):
                await import_into(home, NEOVIM)
        else:
            with patch.object(ImportingRemote, "import_memory", side_effect=RuntimeError("no such person")), pytest.raises(RuntimeError):
                await import_into(home, NEOVIM)
        assert await records(home) == [0, 0]

    at_home(body, kind)


def test_if_an_import_cannot_be_begun_the_memory_is_kept_and_the_person_is_told(at_home):
    async def body(home):
        chat = Chat(home)
        await chat.run(TEA)
        async with home.sf() as session, session.begin():
            await session.execute(sa.text("ALTER TABLE memory_clearings_pending RENAME TO elsewhere"))
        with pytest.raises(HTTPException) as refused:
            await import_into(home, NEOVIM)
        assert (refused.value.status_code, refused.value.detail) == (500, "Failed to import memory data.")
        assert await chat.remembered() == {TEA}

    at_home(body)


def in_ten_minutes():
    return patch("deerflow.persistence.memory_clearings._now", lambda: datetime.now(UTC) + timedelta(minutes=10, seconds=1))


@pytest.mark.parametrize("change", ["import", "delete"])
def test_if_the_end_cannot_be_recorded_the_person_has_the_answer_and_it_counts_ten_minutes_later(at_home, agents, change, caplog):
    async def body(home):
        store = agents(home)
        store.create("helper", {}, "", user_id=ANN)
        chat = Chat(home, agent_name="helper")
        chat.say(TEA)
        failing = sa.exc.OperationalError("DELETE", {}, Exception("gone"))
        with patch.object(MemoryClearings, "confirm", side_effect=failing):
            if change == "import":
                assert [fact.content for fact in (await import_into(home, NEOVIM, agent_name="helper")).facts] == [NEOVIM]
            else:
                await delete(home, "helper")
        assert len([record for record in caplog.records if "could not be recorded" in record.message]) == 1
        chat.say(RUST)
        await chat.run()
        assert home.model.shown == [] and await records(home) == [0, 1]
        with in_ten_minutes():
            await chat.run()
        assert TEA not in home.model.shown[0] and RUST in await chat.remembered()

    at_home(body)


@both
def test_an_answer_that_comes_after_more_than_ten_minutes_is_still_recorded(at_home, kind):
    async def body(home):
        ready(home)
        chat = Chat(home)
        chat.say(TEA)
        began = datetime.now(UTC) - timedelta(minutes=11)
        with patch("deerflow.persistence.memory_clearings._now", side_effect=[began]):
            token = await home.clearings.begin(ANN)
        importing = home.memory.import_memory

        async def slowly():
            return await asyncio.to_thread(importing, {"facts": [{"id": "f", "content": NEOVIM}]}, user_id=ANN)

        async def made(_outcome):
            return True

        with patch.object(MemoryClearings, "begin", return_value=token):
            await change_recorded(ANN, None, slowly, made)
        assert (await home.clearings.read(ANN)).cleared_at > began + timedelta(minutes=10) and await records(home) == [1, 0]
        await chat.run(RUST)
        assert await chat.remembered() == {NEOVIM, RUST}

    at_home(body, kind)


@pytest.mark.parametrize("change", ["import", "delete"])
def test_a_person_who_stops_waiting_stops_neither_the_change_nor_its_record(at_home, agents, change):
    async def body(home):
        store = agents(home)
        store.create("helper", {}, "", user_id=ANN)
        chat = Chat(home, agent_name="helper")
        chat.say(TEA)
        begun, go = asyncio.Event(), threading.Event()
        whose, name = (DeerMem, "import_memory") if change == "import" else (type(store), "delete")
        real = getattr(whose, name)

        def slowly(*args, **options):
            home.loop.call_soon_threadsafe(begun.set)
            assert go.wait(WAIT)
            return real(*args, **options)

        with patch.object(whose, name, slowly):
            waiting = asyncio.create_task(import_into(home, NEOVIM, agent_name="helper") if change == "import" else delete(home, "helper"))
            await begun.wait()
            for _ in range(2):
                waiting.cancel()
                await asyncio.sleep(0)
            assert await records(home) == [0, 1]
            go.set()
            with pytest.raises(asyncio.CancelledError):
                await waiting
        assert await records(home) == [1, 0]
        await chat.run()
        assert await chat.remembered() == ({NEOVIM} if change == "import" else set())

    at_home(body)


DYING_PROCESS = """
import asyncio, os, sys
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from deerflow.persistence import engine, models
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.clearings import import_recorded

async def main(url, folder, user, fact):
    engine._session_factory, engine._engine_loop = async_sessionmaker(create_async_engine(url)), asyncio.get_running_loop()
    memory = DeerMem.from_config({"storage_path": folder, "retrieval_adapter": "", "host_llm": object()})

    async def ask():
        await asyncio.to_thread(memory.import_memory, {"facts": [{"id": "f", "content": fact}]}, user_id=user)
        os._exit(7)

    await import_recorded(memory, user, None, ask)

asyncio.run(main(*sys.argv[1:]))
"""


def test_an_import_whose_process_died_counts_after_ten_minutes_and_until_then_nothing_is_learned(at_home, url):
    async def body(home):
        chat = Chat(home)
        chat.say(TEA)
        done = await asyncio.to_thread(subprocess.run, [sys.executable, "-c", DYING_PROCESS, url[0], str(home.folder), ANN, NEOVIM], timeout=60, env=os.environ, capture_output=True)
        assert done.returncode == 7, done.stderr
        chat.say(RUST)
        await chat.run()
        assert home.model.shown == [] and await records(home) == [0, 1]
        with in_ten_minutes():
            await chat.run()
        assert await chat.remembered() == {NEOVIM, RUST}

    at_home(body)


# --- deleting a custom agent ---------------------------------------------------------------------


@pytest.fixture
def agents(monkeypatch, tmp_path):
    """Custom agents in the folder of the memory, as in the product, or in a database."""

    def open_store(home, kind="file"):
        paths = Paths(base_dir=home.folder)
        monkeypatch.setattr("deerflow.config.agents_config.get_paths", lambda: paths)
        monkeypatch.setattr("deerflow.persistence.agents.sql.get_paths", lambda: paths)
        if kind == "db":
            store = SqlAgentStore(f"sqlite:///{tmp_path / 'agents.db'}")
            with store._Session() as session:
                AgentRow.__table__.create(session.get_bind())
        else:
            store = FileAgentStore()
        monkeypatch.setattr(agent_routes, "get_agent_store", lambda: store)
        monkeypatch.setattr(agent_routes, "get_memory_manager", lambda: home.memory)
        monkeypatch.setattr(agent_routes, "_require_agents_api_enabled", lambda: None)
        return store

    return open_store


def folder(home, name="helper"):
    return home.folder / "users" / ANN / "agents" / name


async def delete(home, name):
    await as_ann(lambda: inspect.unwrap(agent_routes.delete_agent)(name, REQUEST))


both_stores = pytest.mark.parametrize("stored", ["file", "db"])


@both_stores
@pytest.mark.parametrize("kind", ["deermem", "remote", "readonly"])
def test_an_agent_made_again_under_the_name_learns_nothing_from_the_conversations_of_the_old_one(at_home, agents, kind, stored):
    async def body(home):
        ready(home)
        store = agents(home, stored)
        chats = [Chat(home, "desk"), Chat(home, "lab", "helper"), Chat(home, "field", "scout")]
        for name in ("helper", "scout"):
            store.create(name, {}, "", user_id=ANN)
        for chat in chats:
            chat.say(TEA)
        await delete(home, "Helper")
        assert await records(home) == [1, 0]
        store.create("helper", {}, "", user_id=ANN)
        home.restart()
        for chat in chats:
            await chat.run()
        assert [await chat.remembered() for chat in chats] == [{TEA}, set(), {TEA}]
        await chats[1].run(RUST)
        assert await chats[1].remembered() == {RUST}

    at_home(body, kind)


def shown_and_found(memory):
    """What a chat with the agent is given of its memory, and what a search in it finds."""
    found = [fact["content"] for word in ("beverage", "programming") for fact in memory.search(word, user_id=ANN, agent_name="helper")]
    return [memory.get_context(ANN, agent_name="helper"), found]


def with_index(folder, index, **hooks):
    return DeerMem.from_config({"storage_path": str(folder), "retrieval_index_path": str(index), "host_llm": object()}, **hooks)


# Another process, which has read the memory before the agent is deleted here.
READING_PROCESS = """
import json, sys
from test_replaced_memory_learns_nothing_older import shown_and_found, with_index

memory = with_index(*sys.argv[1:])
for _ in sys.stdin:
    print(json.dumps(shown_and_found(memory)), flush=True)
"""


@both_stores
@pytest.mark.parametrize("then", ["looks", "learns", "imports"])
def test_what_the_old_agent_had_learned_is_gone_for_the_new_one_in_every_process(at_home, agents, stored, then, tmp_path):
    async def body(home):
        store = agents(home, stored)
        store.create("helper", {}, "", user_id=ANN)
        store.create("scout", {}, "", user_id=ANN)
        home.memory = with_index(home.folder, tmp_path / "index")
        home.memory._updater._llm = home.model
        chat, other = Chat(home, agent_name="helper"), Chat(home, "field", "scout")
        await other.run(AUTUMN)
        await chat.run(TEA)
        reader = await asyncio.create_subprocess_exec(
            *(sys.executable, "-c", READING_PROCESS, str(home.folder), str(tmp_path / "elsewhere")),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env={**os.environ, "PYTHONPATH": os.pathsep.join([os.path.dirname(__file__), *sys.path])},
        )

        async def everywhere():
            reader.stdin.write(b"\n")
            answers = [json.loads(await asyncio.wait_for(reader.stdout.readline(), 60)), await asyncio.to_thread(shown_and_found, home.memory)]
            assert answers[0] == answers[1]
            return answers[0]

        shown, found = await everywhere()
        assert TEA in shown and found == [TEA]
        await delete(home, "helper")
        store.create("helper", {}, "", user_id=ANN)
        if then == "learns":
            await chat.run(RUST)
        elif then == "imports":
            await import_into(home, RUST, agent_name="helper")
        shown, found = await everywhere()
        assert TEA not in shown and found == ([] if then == "looks" else [RUST])
        assert await other.remembered() == {AUTUMN}
        reader.stdin.close()
        assert await asyncio.wait_for(reader.wait(), 60) == 0

    at_home(body)


@pytest.mark.parametrize("number", ["any", "the-old-one"])
def test_a_folder_made_anew_without_any_item_is_not_taken_for_the_old_one(tmp_path, monkeypatch, number):
    """A write that failed half way leaves such a folder, and the revision as it was. The disk can give it the old number."""
    if number == "the-old-one":
        stat = Path.stat

        def numbered(path, **options):
            found = stat(path, **options)
            if path.name != "facts":
                return found
            return SimpleNamespace(**{name: getattr(found, name) for name in dir(found) if name.startswith("st_")} | {"st_ino": 7})

        monkeypatch.setattr(Path, "stat", numbered)
    memory = with_index(tmp_path / "memory", tmp_path / "index")
    memory.import_memory({"facts": [{"id": "f", "content": TEA}]}, user_id=ANN, agent_name="helper")
    shown, found = shown_and_found(memory)
    assert TEA in shown and found == [TEA]
    helper = tmp_path / "memory" / "users" / ANN / "agents" / "helper"
    shutil.rmtree(helper)
    (helper / "facts").mkdir(parents=True)
    shown, found = shown_and_found(memory)
    assert TEA not in shown and found == []


def test_the_folder_of_one_agent_says_nothing_of_another_ones_index(tmp_path):
    memory = with_index(tmp_path / "memory", tmp_path / "index")
    for agent, fact in (("helper", "Tea in short sentences."), ("scout", "Rust in long sentences.")):
        memory.import_memory({"facts": [{"id": "f", "content": fact}]}, user_id=ANN, agent_name=agent)
        assert memory.search("sentences", user_id=ANN, agent_name=agent)
    shutil.rmtree(tmp_path / "memory" / "users" / ANN / "agents" / "helper")
    # A write to the other agent moves the shared revision on. The first one's rows are old all the same.
    memory.import_memory({"facts": [{"id": "f", "content": "Autumn has sentences."}]}, user_id=ANN, agent_name="scout")
    with patch.object(FileMemoryStorage, "rebuild_index", autospec=True, side_effect=FileMemoryStorage.rebuild_index) as rebuilt:
        assert [fact["content"] for fact in memory.search("sentences", user_id=ANN, agent_name="scout")] == ["Autumn has sentences."]
        assert not rebuilt.called
        assert memory.search("sentences", user_id=ANN, agent_name="helper") == []
        assert rebuilt.call_count == 1


@pytest.mark.parametrize("why", ["missing", "not-custom-agent", "legacy"])
def test_a_deletion_that_is_refused_or_finds_nothing_leaves_no_record(at_home, agents, why):
    async def body(home):
        agents(home)
        if why == "not-custom-agent":
            (folder(home) / "facts").mkdir(parents=True)
        elif why == "legacy":
            (home.folder / "agents" / "helper").mkdir(parents=True)
        chat = Chat(home, agent_name="helper")
        chat.say(TEA)
        # What nothing can come of is not begun, so there is nothing that could stay unanswered.
        with patch.object(MemoryClearings, "begin", side_effect=AssertionError("begun")), pytest.raises(HTTPException) as refused:
            await delete(home, "helper")
        assert refused.value.status_code == (404 if why == "missing" else 409)
        assert await records(home) == [0, 0]
        await chat.run()
        assert await chat.remembered() == {TEA}

    at_home(body)


@both_stores
@pytest.mark.parametrize("gone", [True, False], ids=["the-agent-is-gone", "it-is-still-there"])
def test_a_deletion_that_fails_half_way_counts_if_the_agent_is_gone(at_home, agents, stored, gone):
    async def body(home):
        store = agents(home, stored)
        store.create("helper", {}, "", user_id=ANN)
        folder(home).mkdir(parents=True, exist_ok=True)
        # One of the older shared layout has the same name. It is nobody's to delete.
        shared = home.folder / "agents" / "helper"
        shared.mkdir(parents=True)
        (shared / "config.yaml").write_text("name: helper\n")
        chat = Chat(home, agent_name="helper")
        chat.say(TEA)

        def fails(path, **_options):
            if gone and stored == "file":
                (path / "config.yaml").unlink()
            raise PermissionError("one file stays")

        where = patch(f"deerflow.persistence.agents.{'file' if stored == 'file' else 'sql'}.shutil.rmtree", fails)
        if stored == "db" and not gone:
            where = patch.object(store, "delete", side_effect=sa.exc.OperationalError("DELETE", {}, Exception("locked")))
        with where, pytest.raises(HTTPException) as failed:
            await delete(home, "helper")
        assert (failed.value.status_code, failed.value.detail) == (500, "Failed to delete agent")
        assert await records(home) == [int(gone), 0]
        await chat.run()
        assert await chat.remembered() == (set() if gone else {TEA})

    at_home(body)


def test_if_nobody_can_say_whether_the_agent_is_gone_it_counts(at_home, agents):
    async def body(home):
        store = agents(home)
        store.create("helper", {}, "", user_id=ANN)
        with patch.object(FileAgentStore, "delete", side_effect=OSError()), patch.object(FileAgentStore, "owns", side_effect=[True, OSError()]), pytest.raises(HTTPException):
            await delete(home, "helper")
        assert await records(home) == [1, 0]

    at_home(body)


def test_a_save_that_is_storing_ends_before_the_folder_goes(at_home, agents):
    async def body(home):
        store, deleting = agents(home), []
        store.create("helper", {}, "", user_id=ANN)
        chat = Chat(home, agent_name="helper")
        chat.say(TEA)

        async def not_yet():
            await until_under_way(home)
            await asyncio.wait({asyncio.wrap_future(deleting[0])}, timeout=0.5)
            return folder(home).exists()

        def meanwhile():
            deleting.append(begin(home, delete(home, "helper")))
            assert on_loop(home, not_yet())

        _gate(home, 3, meanwhile)  # It was let in, and holds the lock.
        await chat.run()
        await asyncio.wrap_future(deleting[0])
        assert not folder(home).exists() and await records(home) == [1, 0]
        store.create("helper", {}, "", user_id=ANN)

    at_home(body)


@pytest.mark.parametrize("handed", ["after-a-run", "not-worth-learning", "before-compacting"])
def test_the_place_in_a_conversation_is_not_kept_for_an_agent_deleted_since(at_home, agents, handed):
    """Its folder would be there again, and nobody could make an agent of that name."""

    async def body(home):
        store = agents(home)
        store.create("helper", {}, "", user_id=ANN)
        chat, keep, written, judged = Chat(home, agent_name="helper"), FileMemoryStorage.set_extraction_watermark, threading.Event(), []
        if handed == "before-compacting":
            chat.say(TEA)
            await chat.run(RUST)

        if handed == "not-worth-learning":
            home.memory.refresh_judge(lambda _context: judged.append(True) or SimpleNamespace(skip=True))
            # The save after a run asks the pre-screen, the one at the end of a process does not.
            home.save = lambda: asyncio.to_thread(home.memory._queue.flush)

        def deleted_first(storage, *args, **scope):
            on_loop(home, delete(home, "helper"))
            try:
                keep(storage, *args, **scope)
            finally:
                written.set()

        with patch.object(FileMemoryStorage, "set_extraction_watermark", deleted_first):
            if handed != "before-compacting":
                await chat.run(TEA)
            else:
                chat.messages.append(AIMessage(content="Later.", id="later"))
                learned = await asyncio.to_thread(home.memory._updater.learned_before_compaction, {"q2", "a2"}, chat.messages[:4], thread_id="desk", agent_name="helper", user_id=ANN)
                assert learned == {"q1", "a1", "q2", "a2"}
            assert await asyncio.to_thread(written.wait, WAIT)
        assert judged == ([True] if handed == "not-worth-learning" else [])
        assert not folder(home).exists()
        store.create("helper", {}, "", user_id=ANN)
        with pytest.raises(AgentExistsError):
            store.create("helper", {}, "", user_id=ANN)

    at_home(body)


def test_if_a_write_does_not_end_the_agent_is_kept_and_nothing_is_recorded(at_home, agents):
    async def body(home):
        store = agents(home)
        store.create("helper", {}, "", user_id=ANN)
        chat = Chat(home, agent_name="helper")
        await chat.run(TEA)
        home.memory._storage._config = home.memory._config.model_copy(update={"file_lock_timeout_seconds": 0.1})
        with home.memory._storage._writing(home.folder / "users" / ANN / "memory.json", None), pytest.raises(HTTPException) as failed:
            await delete(home, "helper")
        assert failed.value.status_code == 500 and store.owns("helper", user_id=ANN) and await records(home) == [0, 0]
        assert await chat.remembered() == {TEA}

    at_home(body)


def test_an_agent_is_deleted_also_when_no_memory_can_be_opened(at_home, agents, monkeypatch):
    async def body(home):
        store = agents(home)
        store.create("helper", {}, "", user_id=ANN)
        monkeypatch.setattr(agent_routes, "get_memory_manager", lambda: (_ for _ in ()).throw(ValueError("settings")))
        await delete(home, "helper")
        assert not folder(home).exists() and await records(home) == [1, 0]

    at_home(body)


def test_waiting_for_writes_makes_no_folder(tmp_path):
    DeerMem.from_config({"storage_path": str(tmp_path / "memory"), "retrieval_adapter": "", "host_llm": object()}).settle_writes(user_id="nobody")
    assert not (tmp_path / "memory" / "users").exists()


# --- what it costs ---------------------------------------------------------------------------------


@pytest.mark.parametrize("change", ["import", "delete", "refused"])
def test_how_often_a_change_asks_the_database(at_home, agents, change):
    async def body(home):
        store, asked = agents(home), []
        store.create("helper", {}, "", user_id=ANN)
        sa.event.listen(home.sf.kw["bind"].sync_engine, "before_cursor_execute", lambda _c, _u, statement, *_: asked.append("account" if statement.startswith("UPDATE users") else statement.split()[0]))
        if change == "import":
            await import_into(home, NEOVIM, agent_name="helper")
        elif change == "delete":
            await delete(home, "helper")
        else:
            with pytest.raises(HTTPException):
                await delete(home, "nobody")
        # The second insert keeps the main chat's row locked, which a clearing of the whole memory takes first too.
        # The memory's own question whether the person may still write is asked by the import before and with its lock.
        writes = {"import": ["INSERT", "DELETE", "INSERT", "INSERT"], "delete": ["INSERT", "DELETE", "INSERT", "INSERT", "UPDATE"], "refused": []}
        assert [word for word in asked if word not in ("SELECT", "account")] == writes[change]
        # A deletion holds the account at its beginning and at its end, and asks for the last runs and for items in the database. One that is refused begins nothing.
        assert change == "import" or len(asked) == {"delete": 9, "refused": 0}[change]

    at_home(body)


@pytest.mark.parametrize("change", ["import", "delete"])
def test_after_the_database_was_closed_nothing_is_replaced_or_deleted(at_home, agents, monkeypatch, change):
    async def body(home):
        store = agents(home)
        store.create("helper", {}, "", user_id=ANN)
        chat = Chat(home, agent_name="helper")
        await chat.run(TEA)
        with monkeypatch.context() as closed:
            closed.setattr(engine, "_session_factory", None)
            closed.setattr(engine, "_closed", True)
            with pytest.raises((RuntimeError, HTTPException)):
                await (import_into(home, NEOVIM, agent_name="helper") if change == "import" else delete(home, "helper"))
        assert store.owns("helper", user_id=ANN) and await chat.remembered() == {TEA}

    at_home(body)


def test_without_a_database_of_the_host_a_change_is_only_made(monkeypatch):
    monkeypatch.setattr(clearings, "open_session_factory", lambda: None)
    memory = ImportingRemote(kept={})

    async def ask():
        return memory.import_memory({"facts": [{"content": TEA}]}, user_id=ANN)

    with patch.object(ImportingRemote, "get_memory", return_value={"facts": []}) as read:
        assert asyncio.run(clearings.import_recorded(memory, ANN, None, ask)) == {"facts": []}
    # Only the import itself reads the memory, for its answer.
    assert read.call_count == 1 and memory.kept == {(ANN, None): {TEA}}
