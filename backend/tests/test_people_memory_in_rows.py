"""The memories of people in the database, through the default backend: who may write, who waits, and what is never lost.

Two ``DeerMem`` with a pool each stand for two processes. What a memory learns and what a
clearing leaves is also in ``test_cleared_memory_stays_cleared`` (kind ``database``).
"""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import sqlalchemy as sa
from _agent_e2e_helpers import FakeToolCallingModel
from _router_auth_helpers import make_authed_test_app
from fastapi.testclient import TestClient
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy.pool import NullPool
from test_memory_item_rows import MANY, _open, fact, statements

from app.gateway.routers import memory as memory_routes
from deerflow.agents.lead_agent.prompt import _get_memory_context
from deerflow.agents.memory import database_pool, database_storage, reset_memory_manager
from deerflow.agents.memory import manager as manager_module
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.core.paths import DEFAULT_AGENT_BUCKET
from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryCleared, MemoryOwnerGone, MemoryRevisionConflict, handed_over_at, learning_from
from deerflow.agents.memory.database_pool import MemoryPool, MemoryUnavailable, close_pool, pool_of
from deerflow.agents.memory.database_storage import DatabaseMemoryStorage, kept_in_database, storage_hook
from deerflow.agents.memory.manager import MemoryConflictError, MemoryManagerError, MemoryReadError
from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
from deerflow.config.database_config import DatabaseConfig
from deerflow.config.memory_config import MemoryConfig, get_memory_config, set_memory_config
from deerflow.persistence.memory_clearings import MemoryClearingPendingRow, MemoryClearingRow
from deerflow.persistence.memory_items import PersonMemoryMarkRow, lock, of_person
from deerflow.persistence.user.model import UserRow
from deerflow.utils.messages import ACCEPTED_AT_KEY

ANN, BEN = "ann", "ben"
SECRET = "The shop's back door sticks"
WAIT = 20
MAIN = {"agent_name": DEFAULT_AGENT_BUCKET, "user_id": ANN}
SOON = 0.4


@pytest.fixture(scope="module", params=["sqlite", "postgresql"])
def template(request, tmp_path_factory):
    with _open(request.param, tmp_path_factory.mktemp("template")) as made:
        with made.sf.begin() as session:
            session.add_all(UserRow(id=name, email=f"{name}@example.com") for name in (ANN, BEN))
        yield made


@pytest.fixture
def db(template, tmp_path):
    with _open(template.dialect, tmp_path, template) as made:
        yield made


@pytest.fixture
def process(db, tmp_path):
    """Makes the memory of one more process on this database."""
    opened = []

    def start(**config):
        url = db.engine.url.render_as_string(hide_password=False)
        memory = DeerMem.from_config(
            {"storage_path": str(tmp_path / "files"), "retrieval_adapter": "", "host_llm": object(), **config},
            make_storage=lambda config: DatabaseMemoryStorage(config, MemoryPool(url)),
        )
        opened.append(memory)
        return memory

    yield start
    for memory in opened:
        memory.close()


@pytest.fixture
def memory(process):
    return process()


def texts(memory, agent_name=None, user_id=ANN):
    return [fact["content"] for fact in memory.get_memory(user_id=user_id, agent_name=agent_name)["facts"]]


def add(memory, content=SECRET, agent_name=None, user_id=ANN):
    return memory.create_fact(content, agent_name=agent_name, user_id=user_id)[1]


def clearing(db, agent_name="", user_id=ANN):
    with db.sf() as session:
        return session.get(MemoryClearingRow, (user_id, agent_name))


def release(db, user_id=ANN):
    with db.sf.begin() as session:
        session.execute(sa.update(UserRow).where(UserRow.id == user_id).values(released_at=datetime.now(UTC)))


@contextmanager
def held(db, user_id=ANN):
    """Another process holds the person's memory."""
    with db.sf() as session:
        lock(session, of_person(user_id))
        yield session
        session.rollback()


def until(true):
    end = time.monotonic() + WAIT
    while not true():
        assert time.monotonic() < end
        time.sleep(0.01)


# --- where people's memories are -------------------------------------------------------------


def test_nobodys_memory_is_in_the_database_yet_and_no_setting_is_read():
    with patch("deerflow.config.app_config.get_app_config", side_effect=AssertionError("not asked")):
        assert storage_hook(MemoryConfig()) == {}
    assert not kept_in_database(MemoryConfig(), DatabaseConfig(backend="sqlite"))


@pytest.mark.parametrize(
    ("backend", "settings", "there"),
    [
        ("sqlite", {}, True),
        ("sqlite", {"storage_class": "markdown", "retrieval_adapter": ""}, True),
        ("memory", {}, False),
        ("sqlite", {"storage_class": "shop.OwnStorage"}, False),
        ("sqlite", {"retrieval_adapter": "shop.OwnSearch"}, False),
    ],
)
def test_once_moved_the_settings_alone_say_where_they_are(monkeypatch, tmp_path, backend, settings, there):
    monkeypatch.setattr(database_storage, "PEOPLE_MOVED", True)
    memory, database = MemoryConfig(backend_config=settings), DatabaseConfig(backend=backend, sqlite_dir=str(tmp_path))
    assert kept_in_database(memory, database) is there
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(database=database))
    hook = storage_hook(memory)
    assert set(hook) == ({"make_storage"} if there else set())
    if there:
        made = DeerMem.from_config({"storage_path": str(tmp_path)}, **hook)
        assert isinstance(made._storage, DatabaseMemoryStorage) and made.records_clearings
        assert made._storage._people.pool is pool_of(database.app_sync_sqlalchemy_url)
        made.close()


# --- the same as with files --------------------------------------------------------------------


def _without(facts, *names):
    """No ids, times or order, which goes by the random ids in files."""
    facts = [{key: value for key, value in fact.items() if key not in ("id", "createdAt", "updatedAt", "scope", *names)} for fact in facts]
    return sorted(facts, key=lambda fact: fact["content"])


def test_every_call_does_to_the_memory_what_it_does_with_files(process, tmp_path):
    def story(memory):
        found = []

        def after(answer, agent=DEFAULT_AGENT_BUCKET, *names):
            """What is kept now, and the answer, in which rows and files don't tell the same beside this."""
            kept = memory._storage.load(agent, user_id=ANN)["facts"]
            # In files a corrected item keeps the title of its first text.
            found.append((_without(kept, "title", *names), sorted((fact["content"], fact["category"], fact["confidence"]) for fact in answer["facts"])))

        first = add(memory, "The shop has two doors")
        second = memory.create_fact("It opens at nine", category="context", confidence=0.9, user_id=ANN)[1]
        after(memory.get_memory(user_id=ANN))
        after(memory.update_fact(first, content="The shop has three doors", user_id=ANN))
        with pytest.raises(KeyError):
            memory.delete_fact("nothing", user_id=ANN)
        after(memory.delete_fact(second, user_id=ANN))
        # In rows what a file brings comes from the file.
        after(memory.import_memory({"facts": [fact(1), fact(2)]}, user_id=ANN, agent_name="helper"), "helper", "source")
        # From rows a run also reads on which day an item was made.
        found += [re.sub(r" \| \d{4}-\d\d-\d\d]", "]", memory.get_context(ANN, agent_name=agent)) for agent in ("helper", None)]
        after(memory.clear_memory(user_id=ANN, agent_name="helper"), "helper")
        after(memory.get_memory(user_id=ANN))
        after(memory.clear_memory(user_id=ANN))
        after(memory.get_memory(user_id=ANN))
        return found

    files = DeerMem.from_config({"storage_path": str(tmp_path / "beside"), "retrieval_adapter": "", "host_llm": object()})
    try:
        assert story(process()) == story(files)
    finally:
        files.close()


def test_a_document_is_saved_whole_and_only_as_it_was_read(memory):
    storage = memory._storage
    add(memory, "Old")
    seen = storage.load(**MAIN)
    assert storage.save({**seen, "facts": [*seen["facts"], fact(1)]}, expected_revision=seen["revision"], **MAIN)
    assert texts(memory) == ["Old", "The shop has 1 doors"]
    with pytest.raises(MemoryRevisionConflict):
        storage.save({**seen, "facts": []}, expected_revision=seen["revision"], **MAIN)
    for damaged in ({}, {"facts": None}, {"facts": ["Old"]}, None):
        with pytest.raises(ValueError):
            storage.save(damaged, **MAIN)
    now = storage.load(**MAIN)
    assert len(now["facts"]) == 2 and storage.save({**now, "facts": now["facts"][1:]}, **MAIN) and texts(memory) == ["The shop has 1 doors"]


def test_what_names_no_person_stays_in_files(process, memory, db, tmp_path):
    memory.create_fact("From before", user_id=None)
    assert texts(memory, user_id=None) == ["From before"] and texts(memory) == []
    text, note = memory.context_with_note(None)
    assert "From before" in text and text == memory.get_context(None) and note is None
    by_relevance = process(retrieval_relevance_enabled=True)
    assert [fact["content"] for fact in by_relevance.search("before", user_id=None)] == ["From before"]
    assert (tmp_path / "files").exists() and db.rows() == {}
    memory.clear_memory(user_id=None)
    assert texts(memory, user_id=None) == [] and db.rows(MemoryClearingRow) == {}


def test_a_name_that_no_agent_can_have_is_refused(memory):
    with pytest.raises(ValueError):
        memory._storage.load("with.s1", user_id=ANN)


def test_facts_need_an_agent(memory):
    with pytest.raises(ValueError, match="agent_name is required"):
        memory._storage.apply_changes({"upserts": [fact(1)]}, user_id=ANN)
    assert memory._storage.load(user_id=ANN)["facts"] == []


# --- several at once -----------------------------------------------------------------------------


def _change(there, content):
    return {"upserts": [{**there, "content": content}], "upsertRevisions": {there["id"]: there["revision"]}}


def test_two_processes_change_different_items_and_both_stay_and_one_item_once(process):
    here, elsewhere = process()._storage, process()._storage
    here.apply_changes({"upserts": [fact(1), fact(2)]}, **MAIN)
    seen = here.load(**MAIN)
    asked = {"expected_manifest_revision": seen["revision"], "allow_manifest_rebase": True, **MAIN}
    here.apply_changes(_change(seen["facts"][0], "One"), **asked)
    elsewhere.apply_changes(_change(seen["facts"][1], "Two"), **asked)
    with pytest.raises(MemoryRevisionConflict):
        elsewhere.apply_changes(_change(seen["facts"][0], "Other"), **asked)
    with pytest.raises(MemoryRevisionConflict):
        elsewhere.apply_changes(_change(seen["facts"][1], "Other"), **{**asked, "allow_manifest_rebase": False})
    assert [item["content"] for item in here.load(**MAIN)["facts"]] == ["One", "Two"]
    # Without the revisions beside them, the items' own count.
    here.apply_changes({"upserts": [{**here.get_fact("fact_1", **MAIN), "content": "Three"}]}, **MAIN)
    with pytest.raises(MemoryRevisionConflict):
        here.apply_changes({"upserts": [{**seen["facts"][0], "content": "Four"}]}, **MAIN)


def test_starts_waiting_for_one_memory_take_a_fresh_read_together(memory, monkeypatch):
    add(memory)
    storage = memory._storage
    original = storage._stored
    taken, finish = threading.Event(), threading.Event()
    reads = []

    def pause(*args, **kwargs):
        found = original(*args, **kwargs)
        reads.append(found)
        if len(reads) == 1:
            taken.set()
            assert finish.wait(WAIT)
        return found

    monkeypatch.setattr(storage, "_stored", pause)
    with ThreadPoolExecutor(4) as calls:
        first = calls.submit(storage.to_choose, **MAIN)
        try:
            assert taken.wait(WAIT)
            memory.clear_memory(user_id=ANN)
            add(memory, "The door opens easily")
            waiting = [calls.submit(storage.to_choose, **MAIN) for _ in range(3)]
            until(lambda: len(reads) > 1 or any(batch.size == 3 for batch in storage._starts.pending.values()))
        finally:
            finish.set()
        assert first.result(WAIT).items[0].text == SECRET
        results = [future.result(WAIT) for future in waiting]
    assert len(reads) == 2
    assert [result.items[0].text for result in results] == ["The door opens easily"] * 3
    with pytest.raises(AttributeError):
        results[0].items[0].text = "Changed"
    assert len({id(result.earlier) for result in results}) == 3
    assert len({id(result.turn) for result in results}) == 1
    assert len({id(result.by_use) for result in results}) == 1
    assert results[0].by_use == results[0].items
    assert results[0].turn is not first.result().turn
    assert storage.to_choose(**MAIN).items and len(reads) == 3


def test_different_readers_need_not_wait_on_one_memory(memory, monkeypatch):
    add(memory)
    add(memory, "The other door", agent_name="other")
    add(memory, "A spare key", user_id=BEN)
    storage = memory._storage
    reader = manager_module.MemoryReader
    own = manager_module.PersonMemoryName(ANN)
    reads = (manager_module.Readable(manager_module.OWN, own), manager_module.Readable(manager_module.OTHERS, own))
    all_memories = storage.read_by(reader(reads=reads))
    original = storage._stored
    taken, finish = threading.Event(), threading.Event()

    def pause(*args, **kwargs):
        taken.set()
        assert finish.wait(WAIT)
        return original(*args, **kwargs)

    # A run on the same storage is still reading all of Ann's memories.
    monkeypatch.setattr(all_memories, "_stored", pause)
    with ThreadPoolExecutor(1) as calls:
        first = calls.submit(all_memories.to_choose, **MAIN)
        try:
            assert taken.wait(WAIT)
            assert [item.text for item in storage.to_choose(**MAIN).items] == [SECRET]
            assert [item.text for item in storage.to_choose(user_id=BEN).items] == ["A spare key"]
            assert [item.text for item in storage.to_choose(user_id=ANN, agent_name="other").items] == ["The other door"]
            assert len(storage.read_by(reader(reads=reads)).to_choose(**MAIN, earlier=True).items) == 2
            assert len(storage.read_by(reader(reads=reads, changes=False)).to_choose(**MAIN).items) == 2
            with database_storage.memory_items.as_of(datetime.now(UTC)):
                assert len(storage.read_by(reader(reads=reads)).to_choose(**MAIN).items) == 2
        finally:
            finish.set()
        assert len(first.result(WAIT).items) == 2


def test_waiting_starts_recheck_the_account_and_leave_no_result_on_failure(memory, db, monkeypatch):
    add(memory)
    storage = memory._storage
    original = storage._stored
    taken, finish = threading.Event(), threading.Event()

    def pause(*args, **kwargs):
        result = original(*args, **kwargs)
        taken.set()
        assert finish.wait(WAIT)
        return result

    monkeypatch.setattr(storage, "_stored", pause)
    with ThreadPoolExecutor(3) as calls:
        first = calls.submit(storage.to_choose, **MAIN)
        try:
            assert taken.wait(WAIT)
            release(db)
            waiting = [calls.submit(storage.to_choose, **MAIN) for _ in range(2)]
            until(lambda: any(batch.size == 2 for batch in storage._starts.pending.values()))
        finally:
            finish.set()
        assert first.result(WAIT).items
        for future in waiting:
            with pytest.raises(MemoryOwnerGone):
                future.result(WAIT)
    assert not storage._starts.pending
    with pytest.raises(MemoryOwnerGone):
        storage.to_choose(**MAIN)


def test_a_stalled_choice_can_only_delay_its_neighbours_for_so_long(monkeypatch):
    batch = database_storage._Batch()
    monkeypatch.setattr(database_pool, "READ_SECONDS", 0.05)
    with batch.turn():
        with batch.turn():
            pass


def test_queued_starts_have_the_original_deadline_and_never_wait_on_the_loop(monkeypatch):
    starts = database_storage._Starts()
    taken, finish = threading.Event(), threading.Event()

    def pause(seconds):
        taken.set()
        assert finish.wait(WAIT)

    async def on_loop():
        with pytest.raises(RuntimeError, match="off the event loop"):
            starts.read(("one",), pause)

    with ThreadPoolExecutor(1) as calls:
        first = calls.submit(starts.read, ("one",), pause)
        try:
            assert taken.wait(WAIT)
            monkeypatch.setattr(database_pool, "READ_SECONDS", 0.05)
            asyncio.run(on_loop())
            with pytest.raises(MemoryUnavailable):
                starts.read(("one",), lambda _: pytest.fail("Too late to begin"))
            assert starts.read(("other",), lambda _: "another") == "another"
        finally:
            finish.set()
        first.result(WAIT)
    assert not starts.pending


def test_what_many_threads_of_two_processes_add_at_once_is_all_there(process):
    processes = [process(), process()]

    def one(number):
        processes[number % 2]._storage.apply_changes({"upserts": [fact(number)]}, **MAIN)

    with ThreadPoolExecutor(8) as threads:
        list(threads.map(one, range(24)))
    assert sorted(texts(processes[0])) == sorted(fact(number)["content"] for number in range(24))


def test_one_change_in_a_large_memory_writes_two_rows(memory, db):
    memory._storage.apply_changes({"upserts": [fact(number) for number in range(MANY)]}, **MAIN)
    with statements(memory._storage._people.pool.engine) as found:
        memory.update_fact("fact_7", content="It moved", user_id=ANN)
    writes = [(text, values) for text, values in found if text.startswith(("INSERT", "UPDATE memory", "DELETE")) and "WHERE 0" not in text]
    assert [text.split()[1] for text, _values in writes] == ["memory_items", "memory_clearings"]
    assert not any(isinstance(values, list) and len(values) > 1 for _text, values in writes)


# --- the account ---------------------------------------------------------------------------------


def test_after_the_account_was_deleted_nothing_is_stored(memory, db):
    kept = add(memory)
    release(db)
    storage = memory._storage
    for call in (
        lambda: storage.apply_changes({"upserts": [fact(1)]}, **MAIN),
        lambda: storage.get_fact(kept, **MAIN),
        lambda: storage.set_extraction_watermark("desk", ["id", "q1"], **MAIN),
        lambda: storage.before_extraction(ANN),
        lambda: storage.still_to_learn([], user_id=ANN),
    ):
        with pytest.raises(MemoryOwnerGone):
            call()
    memory.clear_memory(user_id=ANN)
    assert db.rows() == db.rows(PersonMemoryMarkRow) == {}
    add(memory, user_id=BEN)
    add(memory, user_id="nobody-signs-in")
    assert texts(memory, user_id=BEN) == texts(memory, user_id="nobody-signs-in") == [SECRET]


def test_a_save_with_a_synth_that_is_not_there_stores_nothing(memory):
    with pytest.raises(MemoryOwnerGone):
        memory._storage._people.write(ANN, lambda session: pytest.fail("let in"), with_synth="s1")


def test_a_save_that_waits_while_the_account_is_deleted_leaves_no_row(process, db):
    saving, removing = process(), process()
    with ThreadPoolExecutor(1) as threads:
        with db.sf.begin() as session:
            session.execute(sa.update(UserRow).where(UserRow.id == ANN).values(released_at=datetime.now(UTC)))
            waits = threads.submit(add, saving)
            time.sleep(0.2)
            assert not waits.done()
        with pytest.raises(MemoryOwnerGone):
            waits.result(WAIT)
    removing.clear_memory(user_id=ANN)
    assert db.rows() == {}


def test_the_deletion_of_an_account_waits_for_a_save_that_has_begun_and_then_removes_it(process, db):
    saving, removing = process(), process()
    entered, go, apply = threading.Event(), threading.Event(), database_storage.memory_items.apply_changes

    def slow(*args, **options):
        entered.set()
        assert go.wait(WAIT)
        return apply(*args, **options)

    with ThreadPoolExecutor(2) as threads, patch.object(database_storage.memory_items, "apply_changes", slow):
        save = threads.submit(saving._storage.apply_changes, {"upserts": [fact(1)]}, **MAIN)
        assert entered.wait(WAIT)
        deleting = threads.submit(release, db)
        time.sleep(0.2)
        assert not deleting.done()
        go.set()
        save.result(WAIT)
        deleting.result(WAIT)
    assert len(db.rows()) == 1
    removing.clear_memory(user_id=ANN)
    assert db.rows() == {}
    with pytest.raises(MemoryOwnerGone):
        add(saving)


# --- clearing and importing ------------------------------------------------------------------------


def test_clearing_everything_and_clearing_one_memory_leave_their_times(memory, db):
    for agent in (None, "helper", "scout"):
        add(memory, agent_name=agent)
    memory.clear_memory(user_id=ANN, agent_name="Helper")
    main, helper, scout = (clearing(db, name) for name in ("", "helper", "scout"))
    assert helper.cleared_at and helper.number == 1
    assert main.one_cleared_at and (main.cleared_at, main.main_cleared_at, main.number) == (None, None, 0)
    assert (scout.cleared_at, scout.number) == (None, 0)
    assert texts(memory) == texts(memory, "scout") == [SECRET] and texts(memory, "helper") == []

    memory.clear_memory(user_id=ANN, agent_name=DEFAULT_AGENT_BUCKET)
    main = clearing(db)
    assert main.main_cleared_at and main.cleared_at is None and main.number == 1
    assert texts(memory) == [] and texts(memory, "scout") == [SECRET]

    memory.clear_memory(user_id=ANN)
    rows = [clearing(db, name) for name in ("", "helper", "scout")]
    assert all(row.cleared_at for row in rows) and [row.number for row in rows] == [2, 2, 1]
    assert db.rows() == {}


@pytest.mark.parametrize("agent", [None, "helper"], ids=["main-chat", "one-agent"])
def test_an_import_counts_as_a_clearing_of_that_memory_only(memory, db, agent):
    for name in (None, "helper"):
        add(memory, agent_name=name)
    memory.import_memory({"facts": [fact(1)]}, user_id=ANN, agent_name=agent)
    main, helper = clearing(db), clearing(db, "helper")
    assert main.cleared_at is None and main.one_cleared_at
    assert bool(main.main_cleared_at) is (agent is None) and bool(helper.cleared_at) is (agent is not None)
    assert texts(memory, agent) == [fact(1)["content"]] and texts(memory, None if agent else "helper") == [SECRET]


def test_only_an_import_says_what_a_person_typed(memory):
    typed = {**fact(1), "byHand": True}
    memory.import_memory({"facts": [typed]}, user_id=ANN)
    memory._storage.apply_changes({"upserts": [{**fact(2), "byHand": True}]}, **MAIN)
    assert [item.get("byHand") for item in memory._storage.load(**MAIN)["facts"]] == [True, None]


def test_a_clock_that_goes_back_does_not_take_a_clearing_back(memory, db):
    """What was said between the two times is older than the first clearing."""
    later = datetime.now(UTC) + timedelta(hours=1)
    memory.clear_memory(user_id=ANN)
    memory.clear_memory(user_id=ANN, agent_name=DEFAULT_AGENT_BUCKET)
    with db.sf.begin() as session:
        session.execute(sa.update(MemoryClearingRow).values(cleared_at=later, main_cleared_at=later, one_cleared_at=later))
    memory.clear_memory(user_id=ANN)
    memory.clear_memory(user_id=ANN, agent_name=DEFAULT_AGENT_BUCKET)
    row = clearing(db)
    assert (row.cleared_at, row.main_cleared_at, row.one_cleared_at) == (later,) * 3 and row.number == 4


def _older(text="Older"):
    return HumanMessage(content=text, id="q1", additional_kwargs={ACCEPTED_AT_KEY: (datetime.now(UTC) - timedelta(hours=1)).isoformat()})


def _newer():
    return HumanMessage(content="Newer", id="q2", additional_kwargs={ACCEPTED_AT_KEY: (datetime.now(UTC) + timedelta(hours=1)).isoformat()})


def _store(storage, messages):
    with learning_from(messages, None):
        storage.apply_changes({"upserts": [fact(9)]}, **MAIN)


def test_after_a_clearing_only_what_was_said_since_is_learned(memory):
    storage, old, new = memory._storage, _older(), _newer()
    memory.clear_memory(user_id=ANN)
    assert storage.still_to_learn([old, new], user_id=ANN) == [new]
    with pytest.raises(MemoryCleared):
        _store(storage, [old, new])
    assert texts(memory) == []
    _store(storage, [new])
    assert texts(memory) == [fact(9)["content"]]


def test_while_a_change_is_under_way_nothing_is_learned(memory, db):
    storage, new = memory._storage, _newer()
    with db.sf.begin() as session:
        session.add(MemoryClearingPendingRow(token="t", user_id=ANN, agent_name="", started_at=datetime.now(UTC)))
    assert storage.still_to_learn([new], user_id=ANN) == []
    with pytest.raises(MemoryCleared):
        _store(storage, [new])
    with db.sf.begin() as session:
        session.execute(sa.delete(MemoryClearingPendingRow))
    _store(storage, [new])
    assert texts(memory) == [fact(9)["content"]]


def test_clearing_the_main_chat_alone_holds_for_it_and_not_for_an_agent(memory):
    storage, old = memory._storage, [_older()]
    add(memory)
    memory.clear_memory(user_id=ANN, agent_name=DEFAULT_AGENT_BUCKET)
    assert storage.still_to_learn(old, user_id=ANN) == storage.still_to_learn(old, **MAIN) == []
    assert storage.still_to_learn(old, agent_name="helper", user_id=ANN) == old


@pytest.mark.parametrize("change", ["clear", "clear-one", "import"])
def test_a_change_that_fails_at_its_end_changed_nothing(memory, db, change):
    add(memory)
    before = db.rows(), db.rows(MemoryClearingRow)
    with patch.object(database_storage, "_now", side_effect=sa.exc.OperationalError("s", {}, Exception(SECRET))), pytest.raises(MemoryUnavailable):
        if change == "import":
            memory.import_memory({"facts": [fact(1)]}, user_id=ANN)
        else:
            memory.clear_memory(user_id=ANN, agent_name=None if change == "clear" else DEFAULT_AGENT_BUCKET)
    assert (db.rows(), db.rows(MemoryClearingRow)) == before


@pytest.mark.parametrize("change", ["clear", "clear-one", "import"])
def test_a_save_that_waited_for_the_change_stores_nothing(process, db, change):
    """The save asked before and may; when it is let in, the memory was cleared."""
    saving, changing = process(), process()
    storage, old = saving._storage, [_older()]
    add(saving)
    assert storage.still_to_learn(old, user_id=ANN) == old

    def save():
        with learning_from(old, None):
            storage.apply_changes({"upserts": [fact(9)]}, **MAIN)

    entered, go, mark = threading.Event(), threading.Event(), database_storage._now

    def slow(*args):
        mark(*args)
        entered.set()
        assert go.wait(WAIT)

    with ThreadPoolExecutor(2) as threads, patch.object(database_storage, "_now", slow):
        if change == "import":
            changes = threads.submit(changing.import_memory, {"facts": [fact(1)]}, user_id=ANN)
        else:
            changes = threads.submit(changing.clear_memory, user_id=ANN, agent_name=None if change == "clear" else DEFAULT_AGENT_BUCKET)
        assert entered.wait(WAIT)
        waits = threads.submit(save)
        time.sleep(0.2)
        assert not waits.done()
        go.set()
        changes.result(WAIT)
        with pytest.raises(MemoryCleared):
            waits.result(WAIT)
    assert texts(saving) == ([fact(1)["content"]] if change == "import" else [])


def test_what_was_cleared_is_on_the_disk_of_sqlite_and_somebody_in_the_way_is_only_noted(memory, db, caplog, tmp_path):
    if db.dialect != "sqlite":
        with statements(memory._storage._people.pool.engine) as found:
            memory.clear_memory(user_id=ANN)
        assert not any("checkpoint" in text for text, _values in found)
        return

    def in_the_file_alone():
        """What is left when the log beside the database, which a power cut can shorten, is lost."""
        shutil.copyfile(db.engine.url.database, tmp_path / "alone.db")
        with sa.create_engine(f"sqlite:///{tmp_path / 'alone.db'}", poolclass=NullPool).connect() as connection:
            return connection.exec_driver_sql("SELECT count(*) FROM memory_items").scalar()

    add(memory)
    memory._storage._people.pool.checkpoint()
    assert in_the_file_alone() == 1
    memory.clear_memory(user_id=ANN)
    assert in_the_file_alone() == 0 and not caplog.records
    add(memory)
    with db.engine.connect() as reader:
        reader.exec_driver_sql("BEGIN")
        reader.exec_driver_sql("SELECT count(*) FROM memory_items").all()
        started = time.monotonic()
        memory.clear_memory(user_id=ANN)
        assert time.monotonic() - started < 3
        reader.exec_driver_sql("ROLLBACK")
    assert [record.levelname for record in caplog.records] == ["WARNING"] and "power cut" in caplog.text
    assert texts(memory) == []


# --- the marks of conversations ----------------------------------------------------------------------


def test_the_mark_of_the_later_hand_over_stays_and_the_oldest_go(process, db):
    first, second = process(watermark_max_keys=2)._storage, process(watermark_max_keys=2)._storage
    now = datetime.now(UTC)

    def keep(storage, thread, mark, at):
        token = handed_over_at.set(at)
        try:
            storage.set_extraction_watermark(thread, mark, **MAIN)
        finally:
            handed_over_at.reset(token)

    keep(first, "desk", ["id", "q2"], now)
    keep(second, "desk", ["id", "q1"], now - timedelta(seconds=1))
    assert second.get_extraction_watermark("desk", **MAIN) == ["id", "q2"]
    keep(first, "lab", ["id", "q1"], now + timedelta(seconds=1))
    keep(first, "field", ["id", "q1"], now + timedelta(seconds=2))
    assert [first.get_extraction_watermark(thread, **MAIN) for thread in ("desk", "lab", "field")] == [None, ["id", "q1"], ["id", "q1"]]
    assert first.get_extraction_watermark("lab", agent_name="helper", user_id=ANN) is None
    first.set_extraction_watermark("lab", None, **MAIN)
    assert {key[2] for key in db.rows(PersonMemoryMarkRow)} == {"field"}


def test_a_mark_that_is_too_long_is_not_kept_and_nobody_fails(memory, db):
    memory._storage.set_extraction_watermark("desk", ["id", "x" * 1100], **MAIN)
    memory._storage.set_extraction_watermark("d" * 65, ["id", "q1"], **MAIN)
    assert db.rows(PersonMemoryMarkRow) == {}


def test_a_mark_of_what_was_cleared_meanwhile_is_not_kept(memory, db):
    old = [_older()]
    memory.clear_memory(user_id=ANN)
    with learning_from(old, None), pytest.raises(MemoryCleared):
        memory._storage.set_extraction_watermark("desk", ["id", "q1"], **MAIN)
    assert db.rows(PersonMemoryMarkRow) == {}


# --- uses --------------------------------------------------------------------------------------------


def test_a_use_is_noted_at_the_item_and_changes_no_revision(memory, db):
    kept = add(memory)
    revision, at = memory._storage.load(**MAIN)["revision"], datetime.now(UTC) + timedelta(days=2)
    with patch.object(database_storage, "_USE_SECONDS", WAIT):
        memory._storage.record_fact_accesses([kept, "nothing"], accessed_at=at, **MAIN)
        until(lambda: [row["used_at"] for row in db.rows().values()] == [at])
    assert memory._storage.load(**MAIN)["revision"] == revision


def test_a_use_is_noted_behind_the_reader_and_lost_only_where_the_one_writer_is_busy(memory, db, caplog):
    kept = add(memory)
    with held(db):
        memory._storage.record_fact_accesses([kept], accessed_at=datetime.now(UTC) + timedelta(days=2), **MAIN)
        if db.dialect == "sqlite":
            until(lambda: "A use of a memory was not noted (MemoryUnavailable)" in caplog.text)
        else:
            until(lambda: [row["used_at"] > datetime.now(UTC) for row in db.rows().values()] == [True])
    assert [row["used_at"] > datetime.now(UTC) for row in db.rows().values()] == [db.dialect == "postgresql"] and SECRET not in caplog.text


# --- waiting -----------------------------------------------------------------------------------------


@contextmanager
def limit(seconds):
    """This limit for what is to be refused. What is to succeed keeps its own, which a busy machine needs."""
    reads, all_writes, writes = patch.object(database_pool, "READ_SECONDS", seconds), MemoryPool.write.__kwdefaults__, database_storage.PeoplesMemories.write.__kwdefaults__
    with reads, patch.dict(all_writes, seconds=seconds), patch.dict(writes, seconds=seconds):
        yield


def _refused(call, seconds=SOON):
    started = time.monotonic()
    with limit(seconds), pytest.raises(MemoryUnavailable) as refused:
        call()
    assert time.monotonic() - started < seconds + 2
    return refused.value


def test_a_save_that_cannot_be_let_in_ends_in_time_and_stores_nothing_later(process, db):
    memory = process()
    add(memory, "Before")
    with held(db):
        assert _refused(lambda: add(memory, "During")).nothing_stored
        assert _refused(lambda: memory.clear_memory(user_id=ANN)).nothing_stored
        # Nobody who reads waits for whoever writes, also with both threads for writing taken.
        assert texts(memory) == ["Before"] and "Before" in memory.get_context(ANN)
    time.sleep(SOON)
    until(lambda: memory._storage._people.pool.engine.pool.checkedout() == 0)
    assert texts(memory) == ["Before"] and clearing(db).cleared_at is None
    add(memory, "After")
    assert texts(memory) == ["Before", "After"]


def test_with_every_thread_taken_a_call_ends_in_time_and_never_as_an_empty_memory(process, monkeypatch):
    memory, go = process(), threading.Event()
    add(memory)
    pool = memory._storage._people.pool
    try:
        for threads, count in ((pool._readers, database_pool.READERS), (pool._writers, database_pool.WRITERS)):
            for _ in range(count):
                threads.submit(go.wait, WAIT)
        _refused(lambda: memory.get_memory(user_id=ANN))
        _refused(lambda: add(memory, "Other"))
        # The run goes on; under a backend whose memory a run must have, it ends.
        monkeypatch.setattr("deerflow.agents.memory.reach.for_run_sync", lambda **_who: memory)
        monkeypatch.setattr("deerflow.config.memory_config.get_memory_config", lambda: MemoryConfig(enabled=True))
        with limit(SOON):
            assert _get_memory_context(user_id=ANN) == ""
        with patch.object(DeerMem, "get_context", side_effect=MemoryReadError("required")), pytest.raises(MemoryReadError):
            _get_memory_context(user_id=ANN)
    finally:
        go.set()
    until(lambda: pool._readers._work_queue.empty() and pool._writers._work_queue.empty())
    assert texts(memory) == [SECRET]


def test_a_run_starts_with_its_memory_while_many_saves_wait_for_each_other(process, db):
    memory = process()
    add(memory)
    with ThreadPoolExecutor(database_pool.CONNECTIONS) as threads, held(db):
        saves = [threads.submit(memory._storage.apply_changes, {"upserts": [fact(number)]}, **MAIN) for number in range(database_pool.CONNECTIONS)]
        time.sleep(0.1)
        assert SECRET in memory.get_context(ANN) and not any(save.done() for save in saves)
        assert all(isinstance(save.exception(WAIT), MemoryUnavailable) for save in saves)


def test_a_commit_without_an_answer_says_that_it_may_be_stored(process, monkeypatch):
    monkeypatch.setattr(database_pool, "_COMMIT_SECONDS", 0.1)
    memory, go, commit = process(), threading.Event(), database_pool.Session.commit

    def slow(self):
        assert go.wait(WAIT)
        commit(self)

    try:
        with patch.object(database_pool.Session, "commit", slow):
            # Time enough to come as far as the commit.
            assert _refused(lambda: memory._storage.apply_changes({"upserts": [fact(1)]}, **MAIN), seconds=2).nothing_stored is False
    finally:
        go.set()
    until(lambda: memory._storage._people.pool.engine.pool.checkedout() == 0)
    assert texts(memory) == [fact(1)["content"]]


def test_on_an_event_loop_it_is_refused_before_anything_is_asked(memory):
    async def body():
        with pytest.raises(RuntimeError, match="off the event loop"):
            memory._storage.load(**MAIN)

    asyncio.run(body())


def test_a_program_without_a_free_thread_for_files_still_gets_its_memory(memory):
    """The pool has threads of its own, so the host's one for files can be the caller."""

    async def body():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(1))
        await asyncio.wait_for(asyncio.to_thread(add, memory), WAIT)
        return await asyncio.wait_for(asyncio.gather(*(asyncio.to_thread(texts, memory) for _ in range(5))), WAIT)

    assert asyncio.run(body()) == [[SECRET]] * 5


def test_whoever_settles_the_writes_waits_for_the_one_that_has_begun(process, db):
    with ThreadPoolExecutor(1) as threads:
        with held(db):
            settling = threads.submit(process().settle_writes, user_id=ANN)
            time.sleep(0.2)
            assert not settling.done()
        settling.result(WAIT)


def test_a_read_ends_before_the_start_of_a_run_gives_up_its_memory_and_the_date():
    from deerflow.agents.middlewares.dynamic_context_middleware import _INJECT_TIMEOUT_SECONDS

    assert database_pool.READ_SECONDS <= _INJECT_TIMEOUT_SECONDS - 1


def test_a_closed_pool_says_so_and_the_next_one_is_new(db):
    url = db.engine.url.render_as_string(hide_password=False)
    pool = pool_of(url)
    assert pool_of(url) is pool and pool.engine.pool.checkedin() == 0
    close_pool(pool)
    with pytest.raises(MemoryUnavailable):
        pool.read(lambda session: None)
    # Also to whoever was still waiting for a thread.
    pool, go = pool_of(url), threading.Event()
    with ThreadPoolExecutor(1) as threads:
        for _ in range(database_pool.READERS):
            pool._readers.submit(go.wait, WAIT)
        waits = threads.submit(pool.read, lambda session: None)
        until(lambda: pool._readers._work_queue.qsize() == 1)
        close_pool(pool)
        with pytest.raises(MemoryUnavailable):
            waits.result(WAIT)
        go.set()
    again = pool_of(url)
    assert again is not pool and again.read(lambda session: session.scalar(sa.text("SELECT 1"))) == 1
    close_pool(again)


# --- a database that is away ---------------------------------------------------------------------------


@pytest.fixture(params=["not built", "not reachable", "too slow"])
def away(request, db, tmp_path, monkeypatch):
    """The installation's own backend, whose database for people does not answer; each gives the class that the log names."""
    pools, go = [], threading.Event()

    def make(config):
        if request.param == "not built":
            with patch.object(database_storage, "pool_of", side_effect=sa.exc.OperationalError(SECRET, {}, Exception(SECRET))):
                return database_storage._storage_at(DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path)), config)
        url = db.engine.url
        if request.param == "not reachable":
            url = url.set(database=str(tmp_path / "gone" / "m.db")) if db.dialect == "sqlite" else url.set(host="127.0.0.1", port=1, query={})
        pools.append(MemoryPool(url.render_as_string(hide_password=False)))
        if request.param == "too slow":
            for threads in (pools[0]._readers, pools[0]._writers):
                for _ in range(database_pool.CONNECTIONS):
                    threads.submit(go.wait, WAIT)
        return DatabaseMemoryStorage(config, pools[0])

    monkeypatch.setattr(database_storage, "storage_hook", lambda memory: {"make_storage": make})
    monkeypatch.setattr(manager_module, "_host_default_llm", lambda: object())
    before = get_memory_config()

    def configured(**backend):
        reset_memory_manager()
        set_memory_config(MemoryConfig(enabled=True, backend_config={"storage_path": str(tmp_path / "files"), "retrieval_adapter": "", **backend}))

    configured()
    with limit(SOON if request.param == "too slow" else WAIT):
        yield configured
    go.set()
    reset_memory_manager()
    set_memory_config(before)
    for pool in pools:
        pool.close()


def _logged_by_class_alone(caplog):
    said = [record for record in caplog.records if record.name.startswith("deerflow") and record.levelno >= logging.WARNING]
    assert said and all(record.exc_info is None for record in said), [record.getMessage() for record in said]
    assert SECRET not in caplog.text and "psycopg" not in caplog.text and "sqlite3" not in caplog.text


def test_a_run_gets_its_reply_while_the_database_is_away(away, caplog):
    model = FakeToolCallingModel(responses=[AIMessage(content="Noted.")])
    agent = create_agent(model=model, tools=[], middleware=[MemoryMiddleware()])
    assert _get_memory_context(user_id=ANN) == ""
    state = agent.invoke({"messages": [HumanMessage(content=SECRET)]}, context={"thread_id": "desk", "user_id": ANN})
    assert state["messages"][-1].content == "Noted."
    _logged_by_class_alone(caplog)


def test_a_run_that_must_have_its_memory_ends_while_the_database_is_away(away, caplog):
    away(failure_policy={"read": "fail_closed"})
    with pytest.raises(MemoryManagerError) as failed:
        _get_memory_context(user_id=ANN)
    assert SECRET not in "".join(traceback.format_exception(failed.value))


@pytest.mark.parametrize(("address", "said"), [("nosuchthing://ann:%s@host/db", "NoSuchModuleError"), (None, "ValueError")], ids=["driver", "address"])
def test_an_address_or_a_driver_that_cannot_be_used_is_said_without_the_address(caplog, monkeypatch, address, said):
    class Database:
        @property
        def app_sync_sqlalchemy_url(self):
            if address is None:
                raise ValueError(ANN * 5)
            return address % (ANN * 5)

    monkeypatch.setattr(database_storage, "PEOPLE_MOVED", True)
    monkeypatch.setattr(database_storage, "kept_in_database", lambda *_: True)
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(database=Database()))
    with pytest.raises(MemoryManagerError) as failed:
        storage_hook(MemoryConfig())["make_storage"](None)
    assert ANN * 5 not in caplog.text + "".join(traceback.format_exception(failed.value)) and said in caplog.text


def test_the_page_answers_503_while_the_database_is_away(away, caplog):
    app = make_authed_test_app()
    app.include_router(memory_routes.router)
    with TestClient(app) as client:
        answer = client.get("/api/memory")
    assert (answer.status_code, answer.json()) == (503, {"detail": "The memory could not be read. Try again later."})
    _logged_by_class_alone(caplog)


# --- nobody's words in an error ------------------------------------------------------------------------


@pytest.mark.parametrize("failing", ["save", "import", "read"])
def test_a_statement_that_fails_shows_nobodys_words(memory, db, caplog, failing):
    add(memory)
    with db.engine.begin() as connection:
        if failing == "read":
            connection.exec_driver_sql("ALTER TABLE memory_items RENAME TO elsewhere")
        elif db.dialect == "postgresql":
            # The server quotes the whole row in its answer.
            connection.exec_driver_sql("ALTER TABLE memory_items ADD CONSTRAINT short CHECK (length(text) < 40)")
        else:
            connection.exec_driver_sql("CREATE TRIGGER short BEFORE INSERT ON memory_items WHEN length(NEW.text) >= 40 BEGIN SELECT RAISE(ABORT, 'too long'); END")
    long = "Ben's password is a riddle about seven green lamps"
    calls = {
        "save": lambda: add(memory, long),
        "import": lambda: memory.import_memory({"facts": [fact(1, content=long)]}, user_id=ANN),
        "read": lambda: memory.get_memory(user_id=ANN),
    }
    with caplog.at_level(logging.DEBUG), pytest.raises(MemoryUnavailable) as failed:
        calls[failing]()
    logging.getLogger("test").error("failed", exc_info=failed.value)
    said = "".join(traceback.format_exception(failed.value)) + caplog.text + repr([record.args for record in caplog.records])
    assert "lamps" not in said and SECRET not in said
    assert failed.value.__cause__ is None and failed.value.__context__ is None


def test_the_connections_are_set_up(memory, db):
    pool = memory._storage._people.pool
    assert pool.engine.hide_parameters
    if db.dialect == "sqlite":
        wanted = {"foreign_keys": 1, "journal_mode": "wal", "synchronous": 1}
        assert {name: pool.read(lambda session, name=name: session.scalar(sa.text(f"PRAGMA {name}"))) for name in wanted} == wanted
    else:
        assert pool.read(lambda session: session.scalar(sa.text("SHOW statement_timeout"))) == "5s"


def test_the_place_of_the_tables_in_the_address_stays(db):
    if db.dialect != "postgresql":
        return
    url = db.engine.url.update_query_dict({"options": "-c search_path=shop"}).render_as_string(hide_password=False)
    pool = MemoryPool(url)
    try:
        assert pool.read(lambda session: session.execute(sa.text("SELECT current_setting('search_path'), current_setting('statement_timeout')")).one()) == ("shop", "5s")
    finally:
        pool.close()


def test_it_holds_no_more_connections_than_it_has_threads(memory):
    add(memory)
    pool, most = memory._storage._people.pool.engine.pool, []

    def one(number):
        memory._storage.apply_changes({"upserts": [fact(number)]}, **MAIN) if number % 3 == 0 else texts(memory)
        most.append(pool.checkedout())

    with ThreadPoolExecutor(30) as threads:
        list(threads.map(one, range(60)))
    assert max(most) <= database_pool.CONNECTIONS and pool.checkedin() <= database_pool.CONNECTIONS
    assert len(texts(memory)) == 21


def test_a_conflict_is_still_a_conflict_for_the_page(memory):
    kept = add(memory)
    with patch.object(database_storage.memory_items, "change_item", side_effect=MemoryRevisionConflict("changed")), pytest.raises(MemoryConflictError):
        memory.update_fact(kept, content="Other", user_id=ANN)
    assert texts(memory) == [SECRET]


def test_when_the_record_cannot_be_read_nothing_is_learned_and_the_memory_stays(memory, db):
    add(memory)
    with db.engine.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE memory_clearings_pending RENAME TO elsewhere")
    with learning_from([_older()], None), pytest.raises(MemoryUnavailable):
        memory._storage.apply_changes({"upserts": [fact(1)]}, **MAIN)
    assert texts(memory) == [SECRET]
