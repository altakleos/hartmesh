"""Account deletion where a chat is shared with a colleague, and where memory is involved."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import sqlalchemy as sa
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy.dialects import postgresql
from support.account_data import NOW
from test_account_goes_completely import MEMORY, OPEN, OWN, _delete, _own_folders, company
from test_chat_goes_completely import copies as copies
from test_chat_goes_completely import lived_in_postgres as lived_in_postgres
from test_chat_goes_completely import lived_in_sqlite as lived_in_sqlite
from test_personal_data_register import ENTRIES

from app.gateway.account_data import chats, removal, selection
from app.gateway.account_data.delete import delete_account
from app.gateway.account_data.register import LEFTOVER, PERSON, Gone, Whose
from app.gateway.auth import account_work
from app.gateway.auth.account_acts import OPERATOR
from app.gateway.routers.threads import delete_thread_remains
from deerflow.agent_instances import conversation_people
from deerflow.agents.memory import backends, manager
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryOwnerGone
from deerflow.agents.memory.backends.honcho.honcho_manager import HonchoMemoryManager
from deerflow.agents.memory.backends.mem0 import mem0_manager
from deerflow.agents.memory.backends.mem0.client import Mem0Client
from deerflow.agents.memory.backends.noop.noop_manager import NoopMemoryManager
from deerflow.agents.memory.backends.openviking.openviking_manager import OpenVikingMemoryManager
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence import engine
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.memory_items import MemoryItemRow
from deerflow.persistence.thread_meta import ThreadMetaRepository
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.runtime import ThreadOperationKind


@pytest.mark.parametrize("off", [False, True], ids=["on", "off"])
@pytest.mark.parametrize("row", [True, False], ids=["whole", "without its row"])
def test_a_chat_a_colleague_is_in_stays_whole_also_while_the_colleague_is_off(copies, tmp_path, monkeypatch, row, off):
    """Turned off is not gone. And a chat whose own row was lost is still theirs together."""

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            if not row:
                await made.made.write("DELETE FROM threads_meta WHERE thread_id = 't-both'")
            if off:
                async with made.sf.begin() as session:
                    session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="ben", disabled_at=NOW))
            rows, files = await made.made.seen()
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            rows_after, files_after = await made.made.seen()
            # What is only Ann's own goes: what she read, rated, was asked or scheduled there.
            own = {name for name, entry in ENTRIES.items() if PERSON in entry.found.values()}
            shared = {key for key, content in rows.items() if content.get("thread_id") == '"t-both"' and key[0] not in own}
            assert {key[0] for key in shared} >= {"runs", "run_events", "agent_conversation_participants", "checkpoints"}
            assert {key for key in shared if rows_after.get(key) != rows[key]} == set()
            theirs = {path for path in files if "t-both" in path and ".queued-uploads" not in path}
            assert theirs and {path for path in theirs if files_after.get(path) != files[path]} == set()

    asyncio.run(body())


async def _nobody_waits(made):
    """Look until no account has anything left to do, long after every process had its turn."""
    for _ in range(10):
        await made.made.write("UPDATE account_work SET lease_expires_at = 0, asked_at = 1")
        await made.work.look()
        async with made.sf() as session:
            waits = (await session.execute(sa.text("SELECT account_id, detail FROM account_work"))).all()
        if not waits:
            return
    raise AssertionError(f"It never ends: {waits}")


async def _chat_is_deleted(made, *, died=False):
    """What "Delete chat" does for Ben, the only one left in it."""
    async with made.made.app.state.run_manager.reserve_thread_operation("t-both", kind=ThreadOperationKind.delete, user_id=None):
        await ThreadMetaRepository(made.sf).delete("t-both", user_id=None, admission=lambda session: conversation_people.ends(session, "t-both"))
        if not died:
            await delete_thread_remains(SimpleNamespace(app=made.made.app), "t-both")


@pytest.mark.parametrize("ends", ["the other account goes too", "the other one deletes it", "that process dies"])
def test_what_kept_a_shared_chat_together_goes_when_its_last_person_ends_it(copies, tmp_path, monkeypatch, ends):
    """A row that stayed for the sake of somebody else has to go once nobody else is there, however the chat ends."""

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            await _delete(made)
            await made.made.write("DELETE FROM storage_space_backings")
            await made.finish()

            async def hers():
                rows, files = await made.made.seen()
                # A shared synth stays, and with it what is found by the synth.
                named = {key[0] for key, row in rows.items() if '"t-both"' in row.values() and '"ann"' in row.values() and selection._in_chats(ENTRIES[key[0]])}
                return named, {path for path in files if "t-both" in path and "/ann/" in f"/{path}"}

            waits_for_others = {name for name, entry in ENTRIES.items() if LEFTOVER in entry.found.values()}
            named, files = await hers()
            assert named >= waits_for_others and files
            if ends == "the other account goes too":
                # Nothing works for him any more, nothing links the Space of his own here, and the made-up history of the other one has the numbers that come next.
                await made.made.write("UPDATE storage_spaces SET status = 'deleted' WHERE id = 'u-ben'")
                await made.made.write("DELETE FROM extension_execution_leases")
                await made.made.write("UPDATE storage_space_events SET generation = generation + 1000 WHERE space_id = 'p-ben'")
                async with made.sf.begin() as session:
                    session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="ben", disabled_at=NOW))
                await delete_account(made.users, "ben", actor=OPERATOR, allow_no_administrator=True)
                await made.made.write("DELETE FROM storage_space_backings")
            else:
                await _chat_is_deleted(made, died=ends == "that process dies")
            made.restart()
            await made.work.begin_again()
            await _nobody_waits(made)
            assert await hers() == (set(), set())
            assert not (made.home / "users/ann").exists() and not (made.home / "chat-runtime/ann").exists()
            async with made.sf() as session:
                assert not await session.scalar(sa.text("SELECT count(*) FROM checkpoints WHERE thread_id = 't-both'"))

    asyncio.run(body())


def test_no_question_reads_a_whole_list_again_for_each_row():
    """PostgreSQL does that for NOT IN with a query once the list is long, and the look for what is left never ends."""
    gone = Gone("ann", thread_ids=("t",), synth_ids=("s",), space_ids=("p",), rowless=("r",))
    asked = [query for _name, query in (*selection.left_behind(), *selection.statements(gone, "postgresql"), *selection.left(gone, "postgresql"), *selection.names_of_chats(gone), *selection.in_chats_of_nobody("ann"))]
    asked += [statement for _name, _found_by, statement in selection.chat_statements(gone)] + [selection.allowed(whose, gone) for whose in (Whose.CHAT, Whose.SYNTH, Whose.SPACE, Whose.RECLAIMED)]
    said = [str(query.compile(dialect=postgresql.dialect())) for query in asked]
    assert len(said) > 100 and "NOT (EXISTS" in said[0]
    assert [text for text in said if re.search(r"NOT IN\s*\(\s*SELECT", text)] == []


def test_a_null_neither_hides_what_is_absent_nor_counts_as_absent():
    with sa.create_engine("sqlite://").begin() as database:
        for name, values in (("wanted", "(1), (2), (NULL)"), ("listed", "(1), (NULL)")):
            database.execute(sa.text(f"CREATE TABLE {name} (id INTEGER)"))
            database.execute(sa.text(f"INSERT INTO {name} VALUES {values}"))
        listed = sa.table("listed", sa.column("id"))
        # The same name in both, as with the ids of conversations.
        absent = sa.select(sa.column("id")).select_from(sa.table("wanted")).where(selection._absent(sa.column("id"), sa.select(listed.c.id)))
        assert database.scalars(absent).all() == [2]


@pytest.mark.parametrize("restarted", [False, True], ids=["the same process", "after a restart"])
@pytest.mark.parametrize("place", removal._OF_CHATS)
def test_files_alone_in_a_shared_chat_go_when_its_last_person_ends_it(copies, tmp_path, monkeypatch, place, restarted):
    """She only added a file, so no row of hers names the chat."""

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            for name, entry in ENTRIES.items():
                for column in (column for column, whose in entry.found.items() if whose is LEFTOVER):
                    await made.made.write(f"DELETE FROM {name} WHERE thread_id = 't-both' AND {column} = 'ann'")
            for other in removal._OF_CHATS:
                shutil.rmtree(made.home / other.format(person="ann") / "t-both", ignore_errors=True)
            file = made.home / place.format(person="ann") / "t-both" / "hers.txt"
            file.parent.mkdir(parents=True)
            file.write_text(OWN)
            await _delete(made)
            await made.made.write("DELETE FROM storage_space_backings")
            await made.finish()
            await made.work.begin_again()
            assert await made.standing() is None and file.exists(), "Ben is still in it."
            await _chat_is_deleted(made)
            if restarted:
                made.restart()
            await made.work.begin_again()
            assert await made.standing() is not None, "Nothing says that her files are still there."
            await _nobody_waits(made)
            assert not file.exists() and not (made.home / "users/ann").exists() and not (made.home / "chat-runtime/ann").exists()
            await made.work.begin_again()
            assert await made.standing() is None

    asyncio.run(body())


def test_of_many_conversations_that_wait_the_list_names_some_and_counts_the_others(copies, tmp_path, monkeypatch):
    waiting = {f"t-{number:02}" for number in range(account_work.NAMED + 3)}

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            await _delete(made)
            claim = await account_work.claim(made.sf, "ann")
            await account_work.report(made.sf, claim, [account_work.Open("chats", 23), account_work.Open(f"chats{account_work.BECAUSE}why", 23, which=frozenset(waiting)), account_work.Open("space", 1)])
            async with made.sf() as session:
                said = (await account_work.removing(session))["ann"]
            assert said | {"since": None} == {
                "since": None,
                "left": {"chats": 23, "space": 1},
                "because": {"why": 23},
                "conversations": {"why": {"ids": sorted(waiting)[:20], "more": 3}},
            }

    asyncio.run(body())


def test_of_an_account_a_release_before_let_go_nothing_is_begun_when_a_shared_chat_ends(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            await made.made.write("UPDATE users SET released_at = created_at WHERE id = 'ann'")
            await _chat_is_deleted(made)
            await made.work.begin_again()
            async with made.sf() as session:
                assert not await session.scalar(sa.text("SELECT count(*) FROM account_work"))

    asyncio.run(body())


def test_files_in_a_chat_that_nobody_began_keep_the_work_open(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            await made.made.write("UPDATE threads_meta SET user_id = NULL WHERE thread_id = 't-ann'")
            await _delete(made)
            await made.space_is_reclaimed()
            for _ in range(3):
                await made.look()
            async with made.sf() as session:
                said = (await account_work.removing(session))["ann"]
            assert said["left"] == {"chats": 1} and list(said["because"]) == [chats.UNPROVED]
            assert (made.home / "users/ann/threads/t-ann").exists()
            await made.made.write("UPDATE threads_meta SET user_id = 'ann' WHERE thread_id = 't-ann'")
            await made.finish()
            assert not (made.home / "users/ann").exists() or not (made.home / "users/ann/threads/t-ann").exists()

    asyncio.run(body())


@pytest.mark.parametrize("place", ["users/ann/threads", "chat-runtime/ann"])
def test_what_a_colleague_adds_to_a_shared_chat_while_her_files_go_stays(copies, tmp_path, monkeypatch, place):
    """The folder of a chat she began lies among hers, and the others in it go on writing there."""
    remove_folders = removal._remove_folders

    def meanwhile(*args):
        added = tmp_path / "home" / place / "t-both"
        added.mkdir(parents=True)
        (added / "new.txt").write_text("words of Ben")
        monkeypatch.setattr(removal, "_remove_folders", remove_folders)
        return remove_folders(*args)

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            shutil.rmtree(made.home / place / "t-both", ignore_errors=True)
            monkeypatch.setattr(removal, "_remove_folders", meanwhile)
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            assert (made.home / place / "t-both" / "new.txt").read_text() == "words of Ben"

    asyncio.run(body())


def _mem0(_made, monkeypatch):
    monkeypatch.setenv("MEM0_API_KEY", "synthetic-key")
    refuses = httpx.MockTransport(lambda _request: httpx.Response(503))
    monkeypatch.setattr(mem0_manager, "Mem0Client", lambda **options: Mem0Client(**options, transport=refuses))
    # A failed write is only noted by default; a deletion is none.
    return mem0_manager.Mem0Manager.from_config({"startup_policy": "tolerate"})


def _locked_index(made, _monkeypatch):
    """The files can go, but somebody else is writing in the index."""
    made.writer = sqlite3.connect(made.home / MEMORY, isolation_level=None)
    made.writer.execute("BEGIN IMMEDIATE")
    return made.memory


CANT, REFUSED = "the memory service can't delete", "the memory service refused to delete"
# Every memory service there is, refusing or without a way to delete; one that keeps nothing has nothing to refuse.
REFUSALS = {
    "mem0": (_mem0, REFUSED),
    "deermem": (_locked_index, REFUSED),
    "honcho": (lambda _made, _patch: HonchoMemoryManager.__new__(HonchoMemoryManager), CANT),
    "openviking": (lambda _made, _patch: OpenVikingMemoryManager.__new__(OpenVikingMemoryManager), CANT),
    "noop": (lambda _made, _patch: NoopMemoryManager(), None),
}


def test_every_memory_service_is_among_those_that_refuse():
    assert {folder.name for folder in Path(backends.__file__).parent.iterdir() if (folder / "__init__.py").exists()} == set(REFUSALS)


@pytest.mark.parametrize("service", list(REFUSALS))
def test_a_memory_service_that_does_not_delete_is_not_called_done(copies, tmp_path, monkeypatch, service):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            make, reason = REFUSALS[service]
            in_use = make(made, monkeypatch)
            monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: in_use)
            await _delete(made)
            await made.space_is_reclaimed()
            if reason is None:
                return await made.finish()
            for _ in range(3):
                await made.look()
                made.restart()
            async with made.sf() as session:
                said = (await account_work.removing(session))["ann"]
            assert said["left"] == {"memory": 1} and list(said["because"]) == [reason]

    asyncio.run(body())


def test_what_the_file_memory_indexed_goes_whatever_memory_is_in_use_now(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: NoopMemoryManager())
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            with sqlite3.connect(made.home / MEMORY) as index:
                assert index.execute("SELECT scope_user FROM memory_fts").fetchall() == [('"ben"',)]

    asyncio.run(body())


def test_what_a_shared_synth_learned_from_the_person_stays_and_names_nobody(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            by = {"id": "ann", "name": "Ann of the yard"}
            said = {"kind": "person", "at": NOW.isoformat(), "by": by, "thread": "t-both"}
            named = {"text": "The gate opens at eight", "same": "x", "origin": said, "changed": said}
            async with made.sf.begin() as session:
                await session.execute(sa.delete(AgentMemoryRow).where(AgentMemoryRow.instance_id == "s-team"))
                session.add(AgentMemoryRow(instance_id="s-team", epoch=1, revision=1))
                columns = {"instance_id": "s-team", "user_id": "", "agent_name": "", "category": "context", "confidence": 0.5, "revision": 1, "made_at": NOW, "used_at": NOW}
                session.add(MemoryItemRow(**columns, id="learned", text="The gate opens at nine", same="y", earlier=[named], data={"origin": said}))
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            async with made.sf() as session:
                item = await session.scalar(sa.select(MemoryItemRow).where(MemoryItemRow.id == "learned"))
            nobody = {key: value for key, value in said.items() if key != "by"}
            assert item.text == "The gate opens at nine" and item.data == {"origin": nobody}
            assert item.earlier == [{**named, "origin": nobody, "changed": nobody}]

    asyncio.run(body())


def test_a_memory_is_asked_for_again_under_its_lock(tmp_path):
    """The account may be deleted while the writer waits for the lock."""
    asked = []
    memory = DeerMem.from_config({"storage_path": str(tmp_path)}, may_write=lambda user_id: asked.append(user_id) or len(asked) == 1)
    with pytest.raises(MemoryOwnerGone):
        memory.create_fact("Likes tea.", user_id="ann", agent_name="helper")
    assert asked == ["ann", "ann"] and not list(tmp_path.rglob("memory.json")) and not list(tmp_path.rglob("*.md"))


# --- not reached yet: each of these fails on purpose ------------------------------------------


@pytest.mark.parametrize("folder", list(OPEN))
def test_open_what_says_of_nobody_whose_it_is_keeps_the_work_open(copies, tmp_path, monkeypatch, folder):
    """Nothing removes it yet, so nobody is told that the person is gone, also when no chat of theirs is left."""

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            await _delete(made)
            for _ in range(3):
                await made.look()
            assert await made.standing() == {"space": 1}
            await made.space_is_reclaimed()
            planted = made.home / _own_folders()[folder]
            planted.parent.mkdir(parents=True, exist_ok=True)
            planted.write_text(OWN)
            for _ in range(4):
                await made.look()
            async with made.sf() as session:
                said = (await account_work.removing(session))["ann"]
            assert said["left"] == {"contents": 1} and len(said["because"]) == 1 and planted.exists()
            planted.unlink()
            await made.finish()

    asyncio.run(body())


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="without the native storage nothing says that a sandbox has stopped, so the work never ends")
def test_open_sandboxes_without_the_native_storage_are_ended(copies, tmp_path, monkeypatch):
    unknown = SimpleNamespace(stop_for_user=lambda _user: None)

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch, sandboxes=unknown) as made:
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()

    asyncio.run(body())


# --- memory that is written late ---------------------------------------------------------------


SAID = json.dumps({"user": {}, "history": {}, "newFacts": [{"content": "Likes tea.", "category": "preference", "confidence": 0.95, "scope": "user", "durability": "durable", "authority": "descriptive"}], "factsToRemove": []})


class _Model:
    """What makes facts of a conversation; ``meanwhile`` happens while it thinks."""

    def __init__(self, meanwhile=None):
        self.asked, self.meanwhile = 0, meanwhile

    def invoke(self, *_args, **_options):
        self.asked += 1
        if self.meanwhile:
            self.meanwhile()
        return SimpleNamespace(content=SAID, text=SAID, usage_metadata=None, response_metadata={})


def _another_gateway(made, monkeypatch, meanwhile=None):
    """The memory of a process that nobody tells about the deletion, with its own queue."""
    monkeypatch.setattr(engine, "_session_factory", made.sf)
    monkeypatch.setattr(engine, "_engine_loop", asyncio.get_running_loop())
    model = _Model(meanwhile)
    hooks = {"may_write": manager._collect_host_hooks()["may_write"], "host_llm_factory": lambda: model}
    return DeerMem.from_config({"storage_path": str(made.home), "debounce_seconds": 300}, **hooks), model


def _folder(made) -> set[str]:
    """What is in the person's folder; the files of a chat with somebody else stay there."""
    return {str(path.relative_to(made.home)) for path in (made.home / "users/ann").rglob("*")}


def _queued(memory, user_id="ann"):
    memory.add("t-new", [HumanMessage("I like tea."), AIMessage("Good to know.")], user_id=user_id)
    assert memory._queue.pending_count == 1


def test_a_memory_update_that_waited_elsewhere_writes_nothing_afterwards(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            memory, model = _another_gateway(made, monkeypatch)
            _queued(memory)
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            left = _folder(made)
            # The update was refused, so the flush does not call it saved.
            assert not await asyncio.to_thread(memory._queue.flush_sync, 20)
            assert memory._queue.pending_count == 0 and not memory._queue.is_processing
            assert model.asked == 0 and _folder(made) == left
            # For everybody else it goes on.
            shutil.rmtree(made.home / "users/ben")
            _queued(memory, "ben")
            assert await asyncio.to_thread(memory._queue.flush_sync, 20)
            assert model.asked == 1 and [fact["content"] for fact in (await asyncio.to_thread(memory.get_memory, user_id="ben"))["facts"]] == ["Likes tea."]

    asyncio.run(body())


def test_a_memory_update_that_was_being_made_writes_nothing_afterwards(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            thinks, goes_on = threading.Event(), threading.Event()
            memory, model = _another_gateway(made, monkeypatch, lambda: thinks.set() or goes_on.wait(100))
            _queued(memory)
            update = asyncio.create_task(asyncio.to_thread(memory._queue.flush))
            assert await asyncio.to_thread(thinks.wait, 20)
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            left = _folder(made)
            goes_on.set()
            await update
            assert model.asked == 1 and _folder(made) == left

    asyncio.run(body())


WRITERS = {
    "a fact by hand": lambda memory: memory.create_fact("Likes tea.", user_id="ann"),
    "an import": lambda memory: memory.import_memory({"facts": [{"id": "f", "content": "Likes tea."}]}, user_id="ann"),
    "a change of a fact": lambda memory: memory.update_fact("f", "Likes tea.", user_id="ann"),
    "that a fact was used": lambda memory: memory._storage.record_fact_accesses(["f"], agent_name="helper", user_id="ann"),
    "how far it read": lambda memory: memory._storage.set_extraction_watermark("t-ann", ["x"], agent_name="helper", user_id="ann"),
}


@pytest.mark.parametrize("writer", WRITERS)
def test_no_writer_of_memory_makes_the_folder_again(copies, tmp_path, monkeypatch, writer):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            memory, _model = _another_gateway(made, monkeypatch)
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            left = _folder(made)
            with pytest.raises(MemoryOwnerGone):
                await asyncio.to_thread(WRITERS[writer], memory)
            assert _folder(made) == left

    asyncio.run(body())


def test_the_removal_waits_for_a_write_that_was_let_in_before(copies, tmp_path, monkeypatch):
    """The write has its answer and the lock; the removal clears only after it, so nothing comes later."""

    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            memory, _model = _another_gateway(made, monkeypatch)
            ours, _ = _another_gateway(made, monkeypatch)
            shutil.rmtree(made.home / "users/ann")
            made.memory = ours
            writes, goes_on, commit = threading.Event(), threading.Event(), memory._storage._commit_changes_locked

            def slowly(*args, **options):
                writes.set()
                goes_on.wait(100)
                return commit(*args, **options)

            monkeypatch.setattr(memory._storage, "_commit_changes_locked", slowly)
            late = asyncio.create_task(asyncio.to_thread(memory.create_fact, "Likes tea.", user_id="ann"))
            assert await asyncio.to_thread(writes.wait, 20)
            await _delete(made)
            await made.space_is_reclaimed()
            removal_ = asyncio.create_task(made.look())
            await asyncio.sleep(3)
            assert not (removal_.done() or late.done())
            goes_on.set()
            await asyncio.gather(late, removal_)
            await made.finish()
            assert not (made.home / "users/ann").exists()

    asyncio.run(body())


def test_a_folder_of_a_chat_nobody_names_goes_from_where_it_ran_too(copies, tmp_path, monkeypatch):
    async def body():
        async with company(copies(), tmp_path / "home", monkeypatch) as made:
            for name in ("lost", "loose.txt"):
                (made.home / "chat-runtime/ann" / name).mkdir(parents=True)
            await _delete(made)
            await made.space_is_reclaimed()
            await made.finish()
            assert {path.name for path in (made.home / "chat-runtime/ann").iterdir()} == {"t-both"}
            assert (made.home / "chat-runtime/ben").exists()

    asyncio.run(body())
