"""One conversation is deleted completely, again after a failure, and never while somebody else is in it.

The database is the really migrated one of ``support.account_data``, with a row in
every table; the files are written where the product writes them.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from _conversation_people_test_support import BOB, CAROL, people_case
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from support.account_data import Company
from test_agent_instances import instances as instances
from test_personal_data_register import Database, _company, _postgres
from test_synth_conversation_folders import folder
from test_synth_conversation_folders import surface as surface

from app.gateway.account_data import chats
from app.gateway.account_data.chats import ChatRemains, Outcome, delete_chat
from app.gateway.account_data.register import CHAT, GOES, TABLES
from deerflow.agent_instances import conversation_folders
from deerflow.config import paths as config_paths
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow
from deerflow.persistence.base import Base
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.subagent_batches.model import SubagentBatchItemRow, SubagentBatchRow
from deerflow.persistence.subagent_batches.sql import SubagentBatchRepository
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.runtime import MemoryStreamBridge, RunManager
from deerflow.runtime.checkpointer.async_provider import _async_checkpointer
from deerflow.runtime.events.store.db import DbRunEventStore
from deerflow.runtime.store.async_provider import _async_store
from deerflow.sandbox.local.local_sandbox_provider import LocalSandboxProvider
from deerflow.spaces.chat_paths import ChatStoragePaths

# An account is deleted in the background, with nobody signed in.
pytestmark = pytest.mark.no_auto_user

# t-ann is an ordinary chat; t-own and t-last are conversations with a synth that only Ann is in, and Ben began t-last.
HERS = ("t-ann", "t-own", "t-last")
# These name a conversation and are not part of it: the account's other rows, and the proof that its id was used.
STAY = {
    "agent_configuration_proposals",
    "agent_conversations",
    "agent_work_attempts",
    "channel_conversations",
    "scheduled_tasks",
    "scheduled_task_runs",
    "telegram_inbound_marks",
}
PARENTS = ("run_id", "batch_id", "item_id", "prerequisite_id", "share_id")


# --- a Gateway over that database, with files ------------------------------------------


@pytest.fixture(scope="module")
def lived_in_sqlite(tmp_path_factory):
    path = tmp_path_factory.mktemp("chats") / "all.db"
    made = Database("sqlite", f"sqlite+aiosqlite:///{path}", str(path))
    made.fill()
    made.run(lambda connection: _company(connection) and None)
    asyncio.run(made.engine.dispose())
    return path


@pytest.fixture(scope="module")
def lived_in_postgres():
    with _postgres() as made:
        made.fill()
        made.run(lambda connection: _company(connection) and None)
        yield made


@pytest.fixture(params=["sqlite", "postgresql"])
def copies(request, tmp_path):
    """Makes one more copy of the filled database whenever it is asked."""
    open_, made = [], []
    if request.param == "postgresql":
        template = request.getfixturevalue("lived_in_postgres")

        def copy():
            open_.append(_postgres(template=template))
            return open_[-1].__enter__()
    else:
        source = request.getfixturevalue("lived_in_sqlite")

        def copy():
            path = tmp_path / f"{len(made)}.db"
            made.append(shutil.copy(source, path))
            return Database("sqlite", f"sqlite+aiosqlite:///{path}", str(path))

    with ThreadPoolExecutor(1) as beside:  # The cases ask from a running loop, and making a copy starts one.
        yield lambda: beside.submit(copy).result()
    for database in reversed(open_):
        database.__exit__(None, None, None)


def _plant(home):
    """What each conversation leaves in the data folder, and what lies beside it."""
    markers = home / "queued-inputs"
    markers.mkdir(parents=True)
    entries = {}
    for number, (chat, person) in enumerate({"t-ann": "ann", "t-own": "ann", "t-last": "ben", "t-both": "ann", "t-ben": "ben"}.items()):
        for place in (home / "users" / person / "threads" / chat, home / "threads" / chat, home / "chat-runtime" / person / chat):
            (place / "user-data").mkdir(parents=True)
            (place / "user-data" / "report.txt").write_text(f"words of {chat}")
        stage = f"{number:032x}"
        waiting = home / "users" / person / "threads" / chat / ".queued-uploads"
        waiting.mkdir(mode=0o700)
        (waiting / f"queued-input-{stage}").write_text("a file that waits")
        (markers / f"{stage}.json").write_text(json.dumps({"run_id": "r", "user_id": person, "thread_id": chat, "scope": [], "backing": None}))
        entries[f"slack:C{number}"] = {"thread_id": chat, "user_id": "U1", "created_at": 1.0, "updated_at": 1.0}
    (home / "channels").mkdir()
    for name in ("store.json", "store.json.migrated"):
        (home / "channels" / name).write_text(json.dumps(entries, indent=2))
    (home / "users" / "ann" / "files").mkdir()
    (home / "users" / "ann" / "files" / "own.txt").write_text("not part of a conversation")


def _files(home) -> dict[str, bytes]:
    return {str(path.relative_to(home)): path.read_bytes() for path in home.rglob("*") if path.is_file()}


class Gateway:
    tables = {}

    def __init__(self, app, sf, home, asked):
        self.app, self.sf, self.home, self.asked = app, sf, home, asked

    def _read(self, connection):
        company = Company(connection, tables=self.tables.get(connection.dialect.name))
        self.tables[connection.dialect.name] = company.tables
        return company.read()

    async def delete(self, chat, person="ann"):
        return await delete_chat(self.app, person, chat)

    async def rows(self):
        async with self.sf() as session:
            found = await (await session.connection()).run_sync(self._read)
        # The clock of the runs moves on with every reservation; it says nothing about anybody.
        return {key: row for key, row in found.items() if key[0] != "run_change_clock"}

    async def seen(self):
        return await self.rows(), _files(self.home)

    async def stream(self, chat):
        """What the replies of a conversation still have waiting for a browser."""
        async with self.sf() as session:
            runs = (await session.scalars(sa.text("SELECT run_id FROM runs WHERE thread_id = :chat"), {"chat": chat})).all()
        assert runs
        for run_id in runs:
            await self.app.state.stream_bridge.publish(run_id, "values", {"text": "an answer"})

    async def write(self, statement, **values):
        async with self.sf() as session, session.begin():
            await session.execute(sa.text(statement), values)


@asynccontextmanager
async def gateway(database, home, monkeypatch):
    _plant(home)
    monkeypatch.setenv("DEER_FLOW_HOME", str(home))
    monkeypatch.setattr(config_paths, "_paths", None)
    engine = create_async_engine(database.url)
    if database.dialect == "sqlite":

        @sa.event.listens_for(engine.sync_engine, "connect")
        def rules(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA synchronous=OFF")
            cursor.close()

    sf, asked = async_sessionmaker(engine, expire_on_commit=False), []

    async def asked_for(name, *args, **kwargs):
        asked.append((name, *args, *kwargs.values()))
        return True

    monkeypatch.setattr(chats, "get_session_factory", lambda: sf)
    browsers = SimpleNamespace(close_session=lambda thread_id: asked_for("browser", thread_id))
    tools = SimpleNamespace(close_thread_scope=lambda **scope: asked_for("tools", *scope.values()))
    monkeypatch.setattr("deerflow.community.browser_automation.get_browser_session_manager", lambda: browsers)
    monkeypatch.setattr("deerflow.mcp.session_pool.get_session_pool", lambda: tools)

    monkeypatch.setattr("deerflow.sandbox.sandbox_provider.get_sandbox_provider", lambda: _Sandboxes(asked))

    async def synth_folder(_agents, thread_id, *, reserved_by_caller):
        assert reserved_by_caller
        return await asked_for("folder", thread_id)

    monkeypatch.setattr(conversation_folders, "remove_for_thread", synth_folder)
    config = SimpleNamespace(type=database.dialect.removesuffix("ql"), connection_string=database.langgraph_url, postgres_schema=None)
    async with _async_checkpointer(config) as saver, _async_store(config) as store:
        run_store = RunRepository(sf)
        state = SimpleNamespace(
            run_store=run_store,
            run_manager=RunManager(store=run_store),
            run_event_store=DbRunEventStore(sf),
            checkpointer=saver,
            store=store,
            stream_bridge=MemoryStreamBridge(),
            subagent_batch_repo=SubagentBatchRepository(sf),
            agent_instances=object(),
        )
        try:
            yield Gateway(SimpleNamespace(state=state), sf, home, asked)
        finally:
            await engine.dispose()


class _Sandboxes:
    """The part of a sandbox provider that ends what runs for one conversation."""

    def __init__(self, asked):
        self.asked = asked

    @asynccontextmanager
    async def conversation_cleanup_scope(self, paths, thread_id, *, user_id, helpers):
        assert paths is None and helpers
        self.asked.append(("sandbox", thread_id, user_id))
        yield


def _names(key, row, chat) -> bool:
    return json.dumps(chat) in (row.get("thread_id"), row.get("key") if key[0] == "store" else None)


def _all_gone(before, after, chat):
    """Nothing of the conversation is left, and nothing else is touched."""
    (rows, files), (rows_after, files_after) = before, after
    left = {key[0] for key, row in rows_after.items() if _names(key, row, chat)}
    keeps = STAY | ({"agent_conversation_participants"} if chat == "t-last" else set())
    assert left <= keeps, f"Left behind: {left - keeps}"
    assert ("agent_conversation_participants", chat, "ann") not in rows_after
    decided = {table.name for table in TABLES if table.decision is GOES and CHAT in table.found.values()}
    assert {key[0] for key, row in rows.items() if _names(key, row, chat)} >= {name for name in decided if name in {key[0] for key in rows}}, "The company has no row to look at."
    gone = {key: rows[key] for key in rows if key not in rows_after}
    keys = {part for key in gone for part in key[1:]}
    others = [key for key, row in gone.items() if not _names(key, row, chat) and not any(json.loads(row[column]) in keys for column in PARENTS if row.get(column, "null") != "null")]
    assert others == [], "Taken from somebody else."
    assert {key for key in rows_after if rows.get(key) != rows_after[key]} == set(), "Something else was changed."
    assert not any(row.get("run_id") in {json.dumps(key[1]) for key in gone if key[0] == "runs"} for key, row in rows_after.items() if key[0] in ("completed_run_snapshots", "run_model_answers"))

    of_it = {path for path, content in files.items() if f"/{chat}/" in path or (path.startswith("queued-inputs/") and json.loads(content)["thread_id"] == chat)}
    stores = {path for path in files if path.startswith("channels/")}
    assert of_it and set(files) - set(files_after) == of_it
    assert {path for path in files_after if files[path] != files_after[path]} == stores
    for path in stores:
        assert json.loads(files_after[path]) == {key: entry for key, entry in json.loads(files[path]).items() if entry["thread_id"] != chat}


# --- it goes ---------------------------------------------------------------------------


@pytest.mark.parametrize("chat", HERS)
def test_a_chat_goes_completely_and_nothing_else_does(copies, tmp_path, monkeypatch, chat):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            before = await made.seen()
            assert await made.delete(chat) is Outcome.GONE
            after = await made.seen()
            _all_gone(before, after, chat)
            wanted = {("browser", chat), ("tools", None, chat)} | ({("folder", chat)} if chat != "t-ann" else set())
            wanted |= {("sandbox", chat, person) for person in (("ann", "ben") if chat == "t-last" else ("ann",))}
            assert set(made.asked) == wanted
            # Asked for once more, as after an answer that was lost.
            assert await made.delete(chat) is Outcome.GONE
            assert await made.seen() == after

    asyncio.run(body())


def test_a_chat_of_an_account_that_was_released_before_goes_too(copies, tmp_path, monkeypatch):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            await made.write("UPDATE users SET released_at = '2030-01-01 00:00:00+00' WHERE id = 'ann'")
            for chat in HERS:
                before = await made.seen()
                assert await made.delete(chat) is Outcome.GONE
                left = {key[0] for key, row in (await made.rows()).items() if _names(key, row, chat)}
                assert left <= STAY | {"agent_conversation_participants"} and before != await made.seen()

    asyncio.run(body())


# --- a step fails, and the same call finishes it ------------------------------------------

PLACES = {
    "follow-up work": lambda made: (made.app.state.subagent_batch_repo, "suppress_thread_continuations"),
    "streams": lambda made: (made.app.state.stream_bridge, "cleanup"),
    "browser": lambda made: ("deerflow.community.browser_automation", "get_browser_session_manager"),
    "tool sessions": lambda made: ("deerflow.mcp.session_pool", "get_session_pool"),
    "waiting files": lambda made: ("app.gateway.run_input_files", "discard_input_files"),
    "sandbox": lambda made: ("deerflow.sandbox.sandbox_provider", "get_sandbox_provider"),
    "waiting memory": lambda made: ("deerflow.agents.memory.manager", "forget_waiting_updates"),
    "files": lambda made: (config_paths.Paths, "delete_thread_dir"),
    "synth's files": lambda made: (conversation_folders, "remove_for_thread"),
    "chat app files": lambda made: ("app.channels.store", "forget_thread"),
    "checkpoints": lambda made: ("app.gateway.account_data.chats", "delete_thread_checkpoints"),
    "store": lambda made: (type(made.app.state.store), "adelete"),
    "history": lambda made: (DbRunEventStore, "delete_by_thread"),
    "runs in memory": lambda made: (made.app.state.run_manager, "discard_thread_runs"),
}


def _fails_once(monkeypatch, owner, name):
    if isinstance(owner, str):
        import importlib

        owner = importlib.import_module(owner)
    right, failed = getattr(owner, name), []

    def once(*args, **kwargs):
        if not failed:
            failed.append(name)
            raise OSError("The disk is full")
        return right(*args, **kwargs)

    monkeypatch.setattr(owner, name, once)
    return failed


def _table_fails_once(made, table):
    failed = []

    def once(_connection, _cursor, statement, *_rest):
        if not failed and " ".join(statement.replace('"', "").split()).startswith(f"DELETE FROM {table} "):
            failed.append(table)
            raise OSError("The connection was lost")

    sa.event.listen(made.sf.kw["bind"].sync_engine, "before_cursor_execute", once)
    return failed


def _tables_of(chat) -> list[str]:
    tables = [table.name for table in TABLES if table.decision is GOES and (CHAT in table.found.values() or table.name in PARTS_OF_A_CHAT)]
    return tables if chat == "t-ann" else [*tables, "agent_conversation_participants"]


PARTS_OF_A_CHAT = {"completed_run_snapshots", "run_model_answers", "share_artifacts", "subagent_batch_items", "subagent_batch_dependencies"}


async def _interrupted(copies, tmp_path, monkeypatch, chat, places):
    for number, place in enumerate(places):
        with monkeypatch.context() as patched:
            async with gateway(copies(), tmp_path / f"home-{number}", patched) as made:
                if place not in PLACES and not await _there(made, place):
                    continue
                before = await made.seen()
                await made.stream(chat)
                failed = _fails_once(patched, *PLACES[place](made)) if place in PLACES else _table_fails_once(made, place)
                try:
                    outcome = await made.delete(chat)
                except ChatRemains as remains:
                    assert remains.failures and all(isinstance(error, Exception) for error in remains.failures.values()), place
                    if place in PLACES:
                        assert place in remains.failures, (place, remains.failures)
                    else:
                        assert place in remains.failures or "history" in remains.failures, (place, remains.failures)
                except OSError:
                    # Before anything went.
                    assert place == "threads_meta" and await made.seen() == before
                else:
                    raise AssertionError(f"{place} failed, and the caller was told {outcome}")
                assert failed
                rows = await made.rows()
                # What says that the conversation is not finished goes last.
                assert (("threads_meta", chat) if chat == "t-ann" else ("agent_conversation_participants", chat, "ann")) in rows, place
                assert await made.delete(chat) is Outcome.GONE, place
                _all_gone(before, await made.seen(), chat)
                assert not made.app.state.stream_bridge._streams, place


async def _there(made, table):
    async with made.sf() as session:
        return await (await session.connection()).run_sync(lambda connection: sa.inspect(connection).has_table(table))


@pytest.mark.parametrize(("chat", "part"), [(chat, part) for chat in ("t-ann", "t-own") for part in range(4)])
def test_each_table_fails_once_and_the_same_call_finishes(copies, tmp_path, monkeypatch, chat, part):
    asyncio.run(_interrupted(copies, tmp_path, monkeypatch, chat, _tables_of(chat)[part::4]))


@pytest.mark.parametrize("chat", ["t-ann", "t-own"])
def test_each_place_outside_the_tables_fails_once_and_the_same_call_finishes(copies, tmp_path, monkeypatch, chat):
    places = [place for place in PLACES if place != "synth's files" or chat == "t-own"]
    asyncio.run(_interrupted(copies, tmp_path, monkeypatch, chat, places))


def test_every_failure_is_told_and_not_only_the_first(copies, tmp_path, monkeypatch):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            for place in ("browser", "files", "checkpoints"):
                _fails_once(monkeypatch, *PLACES[place](made))
            _table_fails_once(made, "feedback")
            with pytest.raises(ChatRemains) as told:
                await made.delete("t-ann")
            assert set(told.value.failures) == {"browser", "files", "checkpoints", "feedback"}
            assert all(name in str(told.value) for name in told.value.failures)

    asyncio.run(body())


def test_a_broken_file_that_names_the_chat_is_told_and_one_that_does_not_is_left_alone(copies, tmp_path, monkeypatch):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            store, marker = made.home / "channels" / "store.json", made.home / "queued-inputs" / f"{9:032x}.json"
            store.write_text('{"slack:C1": {"thread_id": "t-ann", ')
            marker.write_text('{"user_id": "ann", "thread_id": "t-ann')
            with pytest.raises(ChatRemains) as told:
                await made.delete("t-ann")
            assert set(told.value.failures) == {"chat app files", "waiting files"}
            store.write_text('{"slack:C1": {"thread_id": "t-ben", ')
            marker.write_text('{"user_id": "ben", "thread_id": "t-ben')
            assert await made.delete("t-ann") is Outcome.GONE
            assert "t-ben" in store.read_text() and "t-ben" in marker.read_text()

    asyncio.run(body())


def test_a_synth_s_folder_that_stays_is_a_failure(copies, tmp_path, monkeypatch):
    """The product's own removal answers that a folder stays for now; that is not gone."""

    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:

            async def stays(*_args, **_options):
                return False

            monkeypatch.setattr(conversation_folders, "remove_for_thread", stays)
            with pytest.raises(ChatRemains) as told:
                await made.delete("t-own")
            assert set(told.value.failures) == {"synth's files"}
            # The files of a synth that was deleted go with its Space.
            await made.write("UPDATE agent_instances SET status = 'deleted' WHERE id = 's-team'")
            assert await made.delete("t-own") is Outcome.GONE

    asyncio.run(body())


async def _all_tables(sf):
    """The other modules' cases make only the tables they need."""

    @sa.event.listens_for(sf.kw["bind"].sync_engine, "checkout")
    def fast(connection, *_rest):
        if sf.kw["bind"].dialect.name == "sqlite":
            cursor = connection.cursor()
            cursor.execute("PRAGMA synchronous=OFF")
            cursor.close()

    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all)


# --- what is not of this process's making ------------------------------------------------


@pytest.mark.parametrize("known", ["switched on", "filled earlier"])
def test_where_contents_are_shared_by_hash_nothing_is_begun(copies, tmp_path, monkeypatch, known):
    """Nothing says which conversations share one, so not all of the chat could go, and nobody would hear of it."""

    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            if known == "switched on":
                monkeypatch.setattr("deerflow.config.app_config.peek_loaded_app_config", lambda: SimpleNamespace(blob_storage=SimpleNamespace(enabled=True, backend_config={})))
            else:
                (made.home / "blobs" / "tool-output" / "ab").mkdir(parents=True)
                (made.home / "blobs" / "tool-output" / "ab" / "abcd").write_text("a long answer")
            before = await made.seen()
            for chat in ("t-ann", "t-own"):
                with pytest.raises(ChatRemains) as told:
                    await made.delete(chat)
                assert set(told.value.failures) == {"stored contents"}
            assert await made.delete("t-both") is Outcome.KEPT
            assert await made.seen() == before and made.asked == []

    asyncio.run(body())


@pytest.mark.parametrize("known", ["switched off", "taken out of the configuration"])
def test_contents_in_a_folder_of_its_own_are_known_after_it_is_no_longer_used(copies, tmp_path, monkeypatch, known):
    from deerflow.config.blob_storage_config import BlobStorageConfig, set_blob_storage_config
    from deerflow.storage import get_blob_store, reset_blob_store

    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            own = {"root": str(tmp_path / "own")}
            try:
                set_blob_storage_config(BlobStorageConfig(enabled=True, backend_config=own))
                get_blob_store().put_bytes(b"a long answer", kind="tool-output")
            finally:
                set_blob_storage_config(BlobStorageConfig())
                reset_blob_store()
            now = SimpleNamespace(blob_storage=BlobStorageConfig(backend_config=own if known == "switched off" else {}))
            monkeypatch.setattr("deerflow.config.app_config.peek_loaded_app_config", lambda: now)
            before = await made.seen()
            with pytest.raises(ChatRemains) as told:
                await made.delete("t-ann")
            assert set(told.value.failures) == {"stored contents"}
            assert await made.seen() == before and made.asked == []

    asyncio.run(body())


@pytest.mark.parametrize("place", ["blobs", "blobs/tool-output", "own"])
def test_contents_that_cannot_be_read_are_not_taken_for_none(copies, tmp_path, monkeypatch, place):
    from deerflow.config.blob_storage_config import BlobStorageConfig

    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            folder = made.home / place
            if place == "own":  # A share that is not mounted at the moment.
                now = SimpleNamespace(blob_storage=BlobStorageConfig(backend_config={"root": str(folder)}))
                monkeypatch.setattr("deerflow.config.app_config.peek_loaded_app_config", lambda: now)
            else:
                (folder / "ab").mkdir(parents=True)
                folder.chmod(0)
                if os.access(folder, os.R_OK):
                    pytest.skip("Whoever runs this can read everything")
            try:
                with pytest.raises(ChatRemains) as told:
                    await made.delete("t-ann")
                assert set(told.value.failures) == {"stored contents"} and made.asked == []
            finally:
                if folder.exists():
                    folder.chmod(0o700)
            if place != "own":  # Folders alone are no contents.
                assert await made.delete("t-ann") is Outcome.GONE

    asyncio.run(body())


@pytest.mark.parametrize("kind", ["local", "without a way to end one"])
def test_a_sandbox_that_cannot_be_ended_is_told(copies, tmp_path, monkeypatch, kind):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            provider = LocalSandboxProvider.__new__(LocalSandboxProvider) if kind == "local" else object()
            monkeypatch.setattr("deerflow.sandbox.sandbox_provider.get_sandbox_provider", lambda: provider)
            if kind == "local":
                assert await made.delete("t-ann") is Outcome.GONE
            else:
                with pytest.raises(ChatRemains) as told:
                    await made.delete("t-ann")
                assert set(told.value.failures) == {"sandbox"}

    asyncio.run(body())


def test_a_memory_that_is_being_written_from_the_chat_is_waited_for(copies, tmp_path, monkeypatch):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            asked, answers = [], [False, True]
            manager = SimpleNamespace(forget_thread=lambda thread_id: asked.append(thread_id) or answers.pop(0))
            monkeypatch.setattr("deerflow.agents.memory.manager._memory_manager", manager)
            with pytest.raises(ChatRemains) as told:
                await made.delete("t-ann")
            assert set(told.value.failures) == {"waiting memory"}
            assert await made.delete("t-ann") is Outcome.GONE and asked == ["t-ann", "t-ann"]

    asyncio.run(body())


# --- "gone" is only said after a look at every place ------------------------------------------


@pytest.mark.parametrize("person", ["ann", "ben"])
def test_a_synth_s_chat_whose_people_were_all_released_or_left_goes_for_whoever_asks(copies, tmp_path, monkeypatch, person):
    """Ben began t-last and left it; Ann, who was still in it, is released."""

    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            await made.write("UPDATE users SET released_at = '2030-01-01 00:00:00+00' WHERE id = 'ann'")
            _fails_once(monkeypatch, *PLACES["checkpoints"](made))
            with pytest.raises(ChatRemains) as told:
                await made.delete("t-last", person)
            assert set(told.value.failures) == {"checkpoints"}
            assert await made.delete("t-last", person) is Outcome.GONE
            rows, files = await made.seen()
            assert {key[0] for key, row in rows.items() if _names(key, row, "t-last")} <= STAY | {"agent_conversation_participants"}
            assert not [path for path in files if "/t-last/" in path]

    asyncio.run(body())


@pytest.mark.parametrize("known_by", ["began it", "was in it"])
def test_a_repetition_still_finds_the_folder_of_whoever_left(copies, tmp_path, monkeypatch, known_by):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            if known_by == "began it":
                await made.write("DELETE FROM agent_conversation_participants WHERE thread_id = 't-last' AND user_id = 'ben'")
            else:
                await made.write("UPDATE agent_conversations SET requester_id = 'ann' WHERE thread_id = 't-last'")
            _fails_once(monkeypatch, *PLACES["files"](made))
            with pytest.raises(ChatRemains):
                await made.delete("t-last")
            assert await made.delete("t-last") is Outcome.GONE
            assert not [path for path in _files(made.home) if "/t-last/" in path]

    asyncio.run(body())


def test_a_chat_without_its_row_is_not_called_gone_while_something_is_left(copies, tmp_path, monkeypatch):
    """As an earlier deletion leaves it that only logged what it could not do. Nothing says any more whose it is."""

    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            await made.write("DELETE FROM threads_meta WHERE thread_id = 't-ann'")
            before = await made.seen()
            with pytest.raises(ChatRemains) as told:
                await made.delete("t-ann")
            assert {"runs", "run_events", "checkpoints", "store", "files", "chat app files", "waiting files"} <= set(told.value.failures)
            assert await made.seen() == before and made.asked == []

    asyncio.run(body())


@pytest.mark.parametrize("place", ["users/ann/threads/lost", "users/ben/threads/lost", "threads/lost", "chat-runtime/ben/lost"])
def test_a_folder_alone_is_enough_not_to_say_gone(copies, tmp_path, monkeypatch, place):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            (made.home / place).mkdir(parents=True)
            (made.home / place / "report.txt").write_text("words")
            with pytest.raises(ChatRemains) as told:
                await made.delete("lost")
            assert set(told.value.failures) == {"files"} and (made.home / place / "report.txt").exists()

    asyncio.run(body())


@pytest.mark.parametrize("place", ["users/ann/threads", "users/ben/threads", "threads", "chat-runtime/ben"])
@pytest.mark.parametrize("chat", ["lost", "t-ann"])
def test_an_empty_folder_goes_wherever_it_is_and_one_that_was_filled_meanwhile_stays(copies, tmp_path, monkeypatch, chat, place):
    """Its name is the id of the chat, so it may not stay when the chat is called gone."""
    remove_empty, filled = chats._remove_empty, tmp_path / "home" / place / chat / "report.txt"

    def meanwhile(folder):
        if folder == filled.parent and not filled.exists():
            filled.write_text("words")
        remove_empty(folder)

    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:

            def empty():
                shutil.rmtree(filled.parent, ignore_errors=True)
                (filled.parent / "user-data/uploads").mkdir(parents=True)

            # What lies in her own folders and in the one of nobody goes with her chat, whatever it is.
            if chat == "lost" or "ben" in place:
                empty()
                with monkeypatch.context() as patch:
                    patch.setattr(chats, "_remove_empty", meanwhile)
                    with pytest.raises(ChatRemains) as told:
                        await made.delete(chat)
                assert set(told.value.failures) == {"files"} and filled.exists()
            empty()
            assert await made.delete(chat) is Outcome.GONE
            assert not [path for path in made.home.rglob(chat)]

    asyncio.run(body())


@pytest.mark.parametrize("whose", ["ann", "ben", None, "runtime"])
def test_the_folder_of_an_id_with_capital_letters_is_found_too(copies, tmp_path, monkeypatch, whose):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            paths = config_paths.get_paths()
            if whose == "runtime":
                left = ChatStoragePaths(paths, user_id="ben").operational_thread_dir("Lost-Chat", user_id="ben")
            else:
                left = paths.thread_dir("Lost-Chat", user_id=whose)
            left.mkdir(parents=True)
            (left / "report.txt").write_text("words")
            with pytest.raises(ChatRemains) as told:
                await made.delete("Lost-Chat")
            assert set(told.value.failures) == {"files"} and (left / "report.txt").exists()
            (left / "report.txt").unlink()
            assert await made.delete("Lost-Chat") is Outcome.GONE and not left.exists()

    asyncio.run(body())


@pytest.mark.parametrize("place", ["users", "users/ben/threads", "chat-runtime", "queued-inputs"])
def test_a_folder_that_cannot_be_looked_into_is_not_taken_for_empty(copies, tmp_path, monkeypatch, place):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            (made.home / place).chmod(0)
            if os.access(made.home / place, os.R_OK):
                pytest.skip("Whoever runs this can read everything")
            try:
                with pytest.raises(ChatRemains) as told:
                    await made.delete("lost")
                assert set(told.value.failures) == {"waiting files" if place == "queued-inputs" else "files"}
            finally:
                (made.home / place).chmod(0o700)
            assert await made.delete("lost") is Outcome.GONE

    asyncio.run(body())


HER_SPACE = "UPDATE hm_storage_feature_links SET namespace = 'hm.user-space', key = 'human:ann' WHERE space_id = 'u-ann'"


@pytest.mark.parametrize("chat", ["t-ann", "lost"])
def test_a_space_that_is_there_while_spaces_are_switched_off_is_told(copies, tmp_path, monkeypatch, chat):
    """Nothing can look into it then, and the chat's files may lie in it."""

    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            await made.write(HER_SPACE)
            await made.write("UPDATE storage_spaces SET status = 'active' WHERE id = 'u-ann'")
            with pytest.raises(ChatRemains) as told:
                await made.delete(chat)
            assert set(told.value.failures) == {"files in the Space"}
            await made.write("UPDATE storage_spaces SET status = 'deleted' WHERE id = 'u-ann'")
            assert await made.delete(chat) is Outcome.GONE

    asyncio.run(body())


def test_a_chat_without_its_row_is_looked_for_in_the_person_s_space(copies, tmp_path, monkeypatch):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            made.app.state.storage_spaces_enabled = True
            await made.write(HER_SPACE)
            await made.write("UPDATE storage_spaces SET status = 'active' WHERE id = 'u-ann'")
            answers = [True, False]

            async def of_owner(_app, owner, thread_id):
                assert (owner, thread_id) == ("ann", "lost")

                async def holds_files():
                    return answers.pop(0)

                return SimpleNamespace(holds_files=holds_files)

            monkeypatch.setattr("app.gateway.chat_cleanup.conversation_cleanup_of", of_owner)
            with pytest.raises(ChatRemains) as told:
                await made.delete("lost")
            assert set(told.value.failures) == {"files in the Space"}
            assert await made.delete("lost") is Outcome.GONE and answers == []

    asyncio.run(body())


def test_a_step_that_says_nothing_and_does_nothing_is_noticed(copies, tmp_path, monkeypatch):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            with monkeypatch.context() as patched:
                patched.setattr(config_paths.Paths, "delete_thread_dir", lambda *_args, **_options: None)
                with pytest.raises(ChatRemains) as told:
                    await made.delete("t-ann")
            assert set(told.value.failures) == {"files"}
            assert await made.delete("t-ann") is Outcome.GONE

    asyncio.run(body())


@pytest.mark.parametrize("reclaimed", [True, False])
def test_a_waiting_file_in_a_space_that_was_reclaimed_is_gone(copies, tmp_path, monkeypatch, reclaimed):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            marker = made.home / "queued-inputs" / f"{9:032x}.json"
            marker.write_text(json.dumps({"run_id": "r", "user_id": "ann", "thread_id": "t-ann", "scope": [], "backing": {"slot": "s", "filesystem": "f", "handle": "h-u-ann"}}))
            await made.write("UPDATE storage_spaces SET status = 'deleted' WHERE id = 'u-ann'")
            if reclaimed:
                assert await made.delete("t-ann") is Outcome.GONE
                assert not marker.exists()
            else:
                await made.write("INSERT INTO storage_space_backings (backing_handle, space_id, slot_id, filesystem_uuid, max_bytes, max_inodes, root_inode, control_inode) VALUES ('h-u-ann', 'u-ann', 'slot', 'uuid', 1, 1, 1, 1)")
                with pytest.raises(ChatRemains) as told:
                    await made.delete("t-ann")
                assert set(told.value.failures) == {"waiting files"} and marker.exists()

    asyncio.run(body())


# --- somebody else ---------------------------------------------------------------------


@pytest.mark.parametrize(("chat", "person"), [("t-both", "ann"), ("t-both", "ben"), ("t-job", "ann"), ("t-ben", "ann"), ("t-ann", "ben"), ("t-own", "ben"), ("t-last", "ben")])
def test_a_chat_with_somebody_else_stays_byte_for_byte_whoever_asks(copies, tmp_path, monkeypatch, chat, person):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            before = await made.seen()
            assert await made.delete(chat, person) is Outcome.KEPT
            assert await made.seen() == before and made.asked == []

    asyncio.run(body())


def test_a_chat_from_before_accounts_and_one_that_never_was_are_left_alone(copies, tmp_path, monkeypatch):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            await made.write("UPDATE threads_meta SET user_id = NULL WHERE thread_id = 't-ann'")
            before = await made.seen()
            assert await made.delete("t-ann") is Outcome.KEPT
            assert await made.delete("never-was") is Outcome.GONE
            assert await made.seen() == before

    asyncio.run(body())


@pytest.mark.parametrize("place", ["browser", "runs in memory"])
def test_a_chat_that_becomes_somebody_else_s_on_the_way_keeps_the_rest_and_is_not_called_gone(copies, tmp_path, monkeypatch, place):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            taken, step = [], chats._OUTSIDE[place]

            async def then_it_is_bens(chat):
                await step(chat)
                await made.write("UPDATE threads_meta SET user_id = 'ben' WHERE thread_id = 't-ann'")
                taken.append(await made.seen())

            monkeypatch.setitem(chats._OUTSIDE, place, then_it_is_bens)
            with pytest.raises(ChatRemains) as told:
                await made.delete("t-ann")
            assert set(told.value.failures) == {"the decision"}
            rows, files = await made.seen()
            assert files == taken[0][1]
            assert {key[0] for key in taken[0][0] if key not in rows} == {"runs"}, "Only the reservation itself ends."

    asyncio.run(body())


@pytest.mark.parametrize("chat", ["t-ann", "t-own"])
def test_a_repetition_asks_again_who_else_is_in_it(copies, tmp_path, monkeypatch, chat):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            _fails_once(monkeypatch, *PLACES["browser"](made))
            _fails_once(monkeypatch, *PLACES["files"](made))
            for name in ("checkpoints", "history", "waiting files"):
                monkeypatch.setitem(chats._OUTSIDE, name, _nothing)
            with pytest.raises(ChatRemains):
                await made.delete(chat)
            await made.write(JOIN if chat == "t-own" else "UPDATE threads_meta SET user_id = 'ben' WHERE thread_id = 't-ann'")
            made.asked.clear()
            before = await made.seen()
            assert [path for path in before[1] if f"/{chat}/" in path]
            assert await made.delete(chat) is Outcome.KEPT
            assert await made.seen() == before and made.asked == []

    asyncio.run(body())


async def _nothing(_chat):
    pass


JOIN = "INSERT INTO agent_conversation_participants (thread_id, user_id, added_by, added_at, pinned, archived) VALUES ('t-own', 'ben', 'ann', '2030-01-01 00:00:00+00', false, false)"


def test_somebody_who_joins_after_the_reservation_keeps_everything(copies, tmp_path, monkeypatch):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            manager, seen = made.app.state.run_manager, []
            reserve = manager.reserve_thread_operation

            @asynccontextmanager
            async def then_somebody_joins(*args, **options):
                async with reserve(*args, **options) as record:
                    await made.write(JOIN)
                    seen.append(await made.seen())
                    yield record

            monkeypatch.setattr(manager, "reserve_thread_operation", then_somebody_joins)
            assert await made.delete("t-own") is Outcome.KEPT
            rows, files = await made.seen()
            assert files == seen[0][1] and rows == {key: row for key, row in seen[0][0].items() if key in rows}
            assert {key[0] for key in seen[0][0] if key not in rows} == {"runs"}, "Only the reservation itself ends."

    asyncio.run(body())


def test_somebody_who_is_joining_is_waited_for_and_keeps_everything(copies, tmp_path, monkeypatch):
    """Two connections at once, so PostgreSQL; SQLite has one writer at a time."""

    async def body():
        database = copies()
        if database.dialect == "sqlite":
            pytest.skip("SQLite has one writer at a time")
        async with gateway(database, tmp_path / "home", monkeypatch) as made:
            engine = made.sf.kw["bind"]
            async with engine.connect() as colleague, engine.connect() as watch:
                await colleague.execute(sa.text("SELECT thread_id FROM threads_meta WHERE thread_id = 't-own' FOR UPDATE"))
                await colleague.execute(sa.text(JOIN))
                task = asyncio.create_task(made.delete("t-own"))
                async with asyncio.timeout(30):
                    while not task.done() and not await watch.scalar(sa.text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")):
                        await watch.rollback()
                        await asyncio.sleep(0.02)
                assert not task.done(), "It did not wait."
                before = await made.seen()
                await colleague.commit()
            assert await task is Outcome.KEPT
            rows, files = await made.seen()
            joined = ("agent_conversation_participants", "t-own", "ben")
            assert files == before[1] and rows.pop(joined)
            assert rows == {key: row for key, row in before[0].items() if key in rows}
            assert {key[0] for key in before[0] if key not in rows} == {"runs"}

    asyncio.run(body())


@pytest.mark.asyncio
async def test_adding_a_colleague_and_deleting_at_the_same_moment_leave_all_or_nothing(instances, monkeypatch, tmp_path):
    """Through the product's own way of adding somebody."""
    case = await people_case(instances, monkeypatch)
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(config_paths, "_paths", None)
    monkeypatch.setattr(chats, "get_session_factory", lambda: case.sf)
    monkeypatch.setattr("deerflow.sandbox.sandbox_provider.get_sandbox_provider", lambda: _Sandboxes([]))
    await _all_tables(case.sf)
    outcomes = set()
    for round_ in range(12):
        chat = await case.conversation(BOB)

        async def add(chat=chat, wait=round_ % 4):
            await asyncio.sleep(wait * 0.004)
            return await case.add(BOB, chat, CAROL)

        outcome, added = await asyncio.gather(delete_chat(case.app, "bob", chat), add())
        async with case.sf() as session:
            thread = await session.get(ThreadMetaRow, chat)
            people = set(await session.scalars(sa.select(AgentConversationParticipantRow.user_id).where(AgentConversationParticipantRow.thread_id == chat)))
        outcomes.add(outcome)
        if added.status_code == 201:
            assert (outcome, thread is not None, people) == (Outcome.KEPT, True, {"bob", "carol"})
        else:
            assert (outcome, thread, people) == (Outcome.GONE, None, set()), added.text
    assert outcomes <= {Outcome.GONE, Outcome.KEPT}


# --- work in it --------------------------------------------------------------------------


@pytest.mark.parametrize("chat", ["t-ann", "t-own"])
def test_a_large_job_that_was_cancelled_is_waited_for_until_its_workers_have_ended(copies, tmp_path, monkeypatch, chat):
    """Cancelling ends the job in the table at once; whoever works on a part of it may still write."""

    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            now = datetime.now(UTC)
            in_chat = "batch_id IN (SELECT id FROM subagent_batches WHERE thread_id = :chat)"
            await made.write("UPDATE subagent_batches SET status = 'running' WHERE thread_id = :chat", chat=chat)
            async with made.sf() as session, session.begin():
                batches = (await session.scalars(sa.select(SubagentBatchRow).where(SubagentBatchRow.thread_id == chat))).all()
                for item in await session.scalars(sa.select(SubagentBatchItemRow).where(SubagentBatchItemRow.batch_id.in_([batch.id for batch in batches]))):
                    item.status, item.started_at, item.cancel_requested_at = "running", now, None
                    item.lease_owner, item.lease_expires_at = "worker", now + timedelta(seconds=120)
            assert await made.delete(chat) is Outcome.LATER
            for batch in batches:
                ended = await made.app.state.subagent_batch_repo.cancel_batch(batch.id, user_id=batch.user_id, teardown=True)
                assert ended["status"] == "cancelled"
            before = await made.seen()
            assert await made.delete(chat) is Outcome.LATER
            assert await made.seen() == before and made.asked == []
            # A part can be held for an hour, and its worker gets a minute to notice.
            await made.write(f"UPDATE subagent_batch_items SET cancel_requested_at = :then WHERE {in_chat}", then=_stored(made, now - timedelta(minutes=60)), chat=chat)
            assert await made.delete(chat) is Outcome.LATER
            await made.write(f"UPDATE subagent_batch_items SET cancel_requested_at = :then WHERE {in_chat}", then=_stored(made, now - timedelta(minutes=62)), chat=chat)
            assert await made.delete(chat) is Outcome.GONE

    asyncio.run(body())


@pytest.mark.parametrize("chat", ["t-ann", "t-own"])
def test_a_part_that_said_it_has_ended_is_not_waited_for(copies, tmp_path, monkeypatch, chat):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            now = datetime.now(UTC)
            async with made.sf() as session, session.begin():
                parts = (await session.scalars(sa.select(SubagentBatchItemRow).where(SubagentBatchItemRow.batch_id.in_(sa.select(SubagentBatchRow.id).where(SubagentBatchRow.thread_id == chat))))).all()
                for part in parts:
                    part.status, part.started_at, part.cancel_requested_at = "cancelled", now, now
                    part.stop_owner, part.stop_started_at, part.stop_due_at = "worker", now, now + timedelta(seconds=180)
            assert parts and await made.delete(chat) is Outcome.LATER
            for part in parts:
                await made.app.state.subagent_batch_repo.confirm_item_stopped(part.id, stop_owner="worker", now=now)
            assert await made.delete(chat) is Outcome.GONE

    asyncio.run(body())


def _stored(made, moment):
    return moment.replace(tzinfo=None).isoformat(sep=" ") if made.sf.kw["bind"].dialect.name == "sqlite" else moment


@pytest.mark.parametrize("work", ["reply", "large job", "part of a large job", "long task"])
@pytest.mark.parametrize("chat", ["t-ann", "t-own"])
def test_a_chat_something_still_works_in_is_left_for_later(copies, tmp_path, monkeypatch, chat, work):
    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            reply = None
            if work == "reply":
                reply = await made.app.state.run_manager.create(chat, user_id="ann")
            elif work == "large job":
                await made.write("UPDATE subagent_batches SET status = 'paused' WHERE thread_id = :chat", chat=chat)
            elif work == "part of a large job":
                await made.write("UPDATE subagent_batch_items SET status = 'running' WHERE batch_id IN (SELECT id FROM subagent_batches WHERE thread_id = :chat)", chat=chat)
            else:
                await made.write("UPDATE mcp_tasks SET status = 'working' WHERE thread_id = :chat", chat=chat)
            before = await made.seen()
            assert await made.delete(chat) is Outcome.LATER
            assert await made.seen() == before and made.asked == []
            if reply is not None:
                from deerflow.runtime.runs.schemas import RunStatus

                await made.app.state.run_manager.set_status(reply.run_id, RunStatus.success)
                assert await made.delete(chat) is Outcome.GONE
                assert await made.app.state.run_manager.get(reply.run_id) is None

    asyncio.run(body())


# --- files that are not in the data folder -----------------------------------------------


@pytest.mark.asyncio
async def test_the_folder_of_a_synth_s_conversation_goes_and_the_others_stay(surface, monkeypatch, tmp_path):
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(config_paths, "_paths", None)
    monkeypatch.setattr(chats, "get_session_factory", lambda: surface.sf)
    monkeypatch.setattr("deerflow.sandbox.sandbox_provider.get_sandbox_provider", lambda: _Sandboxes([]))
    await _all_tables(surface.sf)
    alone, together = await surface.chat(BOB), await surface.chat(BOB, CAROL)
    gone, kept = await folder(surface, alone), await folder(surface, together)
    assert await delete_chat(surface.app, "bob", together) is Outcome.KEPT
    assert await delete_chat(surface.app, "bob", alone) is Outcome.GONE
    assert not gone.exists() and (kept / "outputs/report.txt").read_bytes() == b"report"


@pytest.mark.parametrize("space", ["active", "deleted", None])
def test_files_in_the_person_s_own_space_go_with_the_chat_or_with_the_space(copies, tmp_path, monkeypatch, space):
    """A Space that is already deleted is emptied as a whole; its owner can open nothing in it any more."""
    held, done = [], []

    async def body():
        async with gateway(copies(), tmp_path / "home", monkeypatch) as made:
            made.app.state.storage_spaces_enabled = True
            if space:
                await made.write("UPDATE hm_storage_feature_links SET namespace = 'hm.user-space', key = 'human:ann' WHERE space_id = 'u-ann'")
                await made.write("UPDATE storage_spaces SET status = :status WHERE id = 'u-ann'", status=space)

            async def remove():
                assert held == ["t-ann"]
                done.append("files")
                if len(done) == 1:
                    raise OSError("Interrupted")
                return True

            async def of_owner(_app, owner, thread_id):
                assert (owner, thread_id) == ("ann", "t-ann")
                return SimpleNamespace(paths=None, remove_files=remove)

            @asynccontextmanager
            async def fence(_paths, thread_id, *, user_id, helpers=False):
                held[:] = [thread_id]
                yield
                held.clear()

            monkeypatch.setattr("app.gateway.chat_cleanup.conversation_cleanup_of", of_owner)
            monkeypatch.setattr("deerflow.sandbox.sandbox_provider.get_sandbox_provider", lambda: SimpleNamespace(conversation_cleanup_scope=fence))
            if space == "active":
                with pytest.raises(ChatRemains) as told:
                    await made.delete("t-ann")
                assert set(told.value.failures) == {"files in the Space"}
                held.clear()
            assert await made.delete("t-ann") is Outcome.GONE
            assert len(done) == (2 if space == "active" else 0)

    asyncio.run(body())


def test_the_people_of_the_company_are_as_this_file_says(copies):
    """If the company changes, the cases above have to be looked at."""
    here = "SELECT thread_id, user_id FROM agent_conversation_participants WHERE left_at IS NULL"
    found = copies().run(lambda connection: {(chat, person) for chat, person in connection.execute(sa.text(here))})
    assert {("t-own", "ann"), ("t-last", "ann"), ("t-both", "ann"), ("t-both", "ben"), ("t-ben", "ben")} <= found
    assert not {("t-own", "ben"), ("t-last", "ben"), ("t-ann", "ann")} & found
