"""The items of memories as rows, on SQLite and PostgreSQL: what is written, who waits, and whose rows they are."""

from __future__ import annotations

import asyncio
import shutil
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from test_personal_data_register import _postgres

from app.gateway.account_data import selection
from app.gateway.account_data.register import Gone
from deerflow.agent_instances import ownership
from deerflow.agents.memory.backends.deermem.deermem.core import storage
from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryFactRevisionConflict, MemoryManifestRevisionConflict, create_empty_memory
from deerflow.agents.memory.backends.deermem.deermem.core.updater import _manual_fact_content_key
from deerflow.config.paths import make_safe_user_id
from deerflow.persistence import memory_items, models  # noqa: F401 -- register the application schema
from deerflow.persistence.agent_instances.memory_marks import forget_marks_of_thread
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.base import Base
from deerflow.persistence.json_compat import dumps_json_safe
from deerflow.persistence.memory_clearings import MemoryClearingRow
from deerflow.persistence.memory_items import MemoryItemRow, PersonMemoryMarkRow, Room, apply_changes, clear, clear_person, count_use, forget_synths, lock, make_room, of_bot, of_person, of_person_with, read_document, read_items, same_text

T1 = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
DAY = timedelta(days=1)
MANY = 4900
BOT, PERSON, AGENT, WITH = of_bot("s1"), of_person("ann"), of_person("ann", "Helper"), of_person_with("ann", "s1")
KINDS = pytest.mark.parametrize("memory", [BOT, PERSON, AGENT, WITH], ids=["synth", "person", "agent", "person with a synth"])


class Database:
    def __init__(self, dialect, url, async_url):
        self.dialect, self.async_url = dialect, async_url
        self.engine = sa.create_engine(url, poolclass=NullPool, json_serializer=dumps_json_safe)
        self.sf = sessionmaker(self.engine, expire_on_commit=False)

    def create(self):
        Base.metadata.create_all(self.engine)
        if self.dialect == "postgresql":
            # The synths here have no row of their own; SQLite enforces no foreign key here.
            with self.engine.begin() as connection:
                connection.execute(sa.text("ALTER TABLE agent_instance_memory DROP CONSTRAINT agent_instance_memory_instance_id_fkey"))
        else:
            with self.engine.begin() as connection:
                connection.exec_driver_sql("PRAGMA journal_mode=WAL")

    def admit(self, *synths):
        """What the admission of a synth's memory makes."""
        with self.sf.begin() as session:
            session.add_all(AgentMemoryRow(instance_id=synth, epoch=1) for synth in synths)

    def rows(self, model=MemoryItemRow):
        with self.sf() as session:
            columns = model.__table__.columns.keys()
            return {tuple(sa.inspect(row).identity): {name: getattr(row, name) for name in columns} for row in session.scalars(sa.select(model))}


@contextmanager
def _open(dialect, folder, template=None):
    """A database of its own, empty or a copy of *template*."""
    if dialect == "sqlite":
        path = folder / "items.db"
        if template:
            shutil.copyfile(template.engine.url.database, path)
        made = Database("sqlite", f"sqlite:///{path}", f"sqlite+aiosqlite:///{path}")
        if not template:
            made.create()
        yield made
        return
    with _postgres(template) as server:
        made = Database("postgresql", sa.engine.make_url(server.langgraph_url).set(drivername="postgresql+psycopg"), server.url)
        if not template:
            made.create()
        yield made


@pytest.fixture(scope="module", params=["sqlite", "postgresql"])
def with_synths(request, tmp_path_factory):
    with _open(request.param, tmp_path_factory.mktemp("template")) as made:
        made.admit("s1", "s2")
        yield made


@pytest.fixture
def db(with_synths, tmp_path):
    with _open(with_synths.dialect, tmp_path, with_synths) as made:
        yield made


def fact(number, **more):
    return {"id": f"fact_{number}", "content": f"The shop has {number} doors", "category": "context", "confidence": 0.8, **more}


def store(session, memory, *upserts, delete=(), rebase=False, seen=None, take_by_hand=False):
    """A change set, made from what the memory holds now unless *seen* says what its maker saw."""
    held = lock(session, memory)
    revision, revisions = seen or (held.row.revision, {item["id"]: item["revision"] for item in read_items(session, memory)})
    changes = {"upserts": list(upserts), "upsertRevisions": revisions, "deletes": list(delete), "deleteRevisions": revisions}
    return apply_changes(session, held, changes, scope={"of": "test"}, expected_revision=revision, rebase=rebase, take_by_hand=take_by_hand)


def seen(session, memory):
    document = read_document(session, memory)
    return document["revision"], {item["id"]: item["revision"] for item in document["facts"]}


def contents(session, memory):
    return [item["content"] for item in read_items(session, memory)]


def written(session):
    """The rows this transaction has written so far."""
    session.flush()
    if session.get_bind().dialect.name == "sqlite":
        return session.connection().connection.driver_connection.total_changes
    return int(session.scalar(sa.text("SELECT coalesce(sum(n_tup_ins + n_tup_upd + n_tup_del), 0) FROM pg_stat_xact_user_tables")))


@contextmanager
def statements(engine):
    found = []

    def note(_connection, _cursor, statement, parameters, _context, _many):
        found.append((" ".join(statement.split()), parameters))

    sa.event.listen(engine, "before_cursor_execute", note)
    try:
        yield found
    finally:
        sa.event.remove(engine, "before_cursor_execute", note)


# --- a large memory: only what differs is written --------------------------------------------


@pytest.fixture(scope="module", params=["sqlite", "postgresql"])
def large(request, tmp_path_factory):
    """Every kind of memory with many items. The cases take back what they do."""
    with _open(request.param, tmp_path_factory.mktemp("large")) as made:
        made.admit("s1")
        with made.sf.begin() as session:
            for memory in (BOT, PERSON, AGENT, WITH):
                store(session, memory, *(fact(number) for number in range(MANY)))
        yield made


@contextmanager
def taken_back(database):
    with database.sf() as session:
        yield session
        session.rollback()


@KINDS
@pytest.mark.parametrize("change", ["add", "change", "remove"])
def test_one_change_writes_that_item_and_the_memory_only(large, memory, change):
    with taken_back(large) as session:
        at = seen(session, memory)
        before = read_items(session, memory)
        start = written(session)
        if change == "add":
            store(session, memory, fact("new"), seen=at)
        elif change == "change":
            store(session, memory, {**before[2000], "content": "It moved"}, seen=at)
        else:
            store(session, memory, delete=["fact_2000"], seen=at)
        assert written(session) - start == 2
        after = read_items(session, memory)
        assert len(after) - MANY == {"add": 1, "change": 0, "remove": -1}[change]
        old = {item["id"]: item for item in before}
        assert len([item for item in after if item != old.get(item["id"])]) == (change != "remove")
        assert read_document(session, memory)["revision"] == at[0] + 1


@KINDS
def test_a_whole_changed_document_writes_only_the_rows_that_differ(large, memory):
    with taken_back(large) as session:
        at = seen(session, memory)
        document = read_items(session, memory)
        document[7]["confidence"] = 0.9
        document[4000]["note"] = {"new": True}
        kept = [item for item in document if item["id"] != "fact_11"]
        start = written(session)
        stored = store(session, memory, *kept, fact("new"), delete=["fact_11"], seen=at)
        # Two changed, one new, one gone, and the memory.
        assert written(session) - start == 5
        assert stored == read_items(session, memory)
        assert [item["id"] for item in stored] == [*(item["id"] for item in kept), "fact_new"], "the order stays"

        at = seen(session, memory)
        start = written(session)
        assert store(session, memory, *stored, seen=at) == stored
        assert (written(session), seen(session, memory)) == (start, at), "nothing differs, so nothing is written"


@KINDS
def test_one_change_asks_for_its_own_item_and_not_for_the_others(large, memory):
    with taken_back(large) as session:
        at = seen(session, memory)
        with statements(large.engine) as asked:
            store(session, memory, fact(3, content="Three doors"), seen=at)
        reads = [parameters for statement, parameters in asked if statement.startswith("SELECT") and "FROM memory_items" in statement]
        assert len(reads) == 1 and "fact_3" in str(reads[0])
        invalidations = [sql for sql, _ in asked if sql.startswith("DELETE FROM memory_item_vectors")]
        assert len(invalidations) == 1
        assert len(asked) - len(invalidations) <= 5


def test_only_what_differs_is_checked_anew(large, monkeypatch):
    checked, check = [], storage._normalize_fact
    monkeypatch.setattr(storage, "_normalize_fact", lambda item, **given: checked.append(item["id"]) or check(item, **given))
    with taken_back(large) as session:
        document = read_items(session, PERSON)
        document[7]["confidence"] = 0.9
        store(session, PERSON, *document, fact("new"))
    assert checked == ["fact_7", "fact_new"]


@pytest.mark.parametrize(
    ("first", "again"),
    [
        ({}, {}),
        ({"title": "x" * 159 + " and more"}, {}),
        ({"title": " "}, {}),
        ({"createdAt": ""}, {}),
        ({"updatedAt": ""}, {}),
        ({"confidence": 1}, {"confidence": True}),
        ({"confidence": 1}, {"confidence": 1}),
        ({"confirmationCount": 1}, {"confirmationCount": True}),
        ({"confirmationCount": 1}, {"confirmationCount": 1.0}),
        ({"schemaVersion": 7}, {"schemaVersion": True}),
        ({"consolidatedFrom": ["a"], "topics": ["b"]}, {}),
        ({"category": "", "source": "thread"}, {}),
        ({"category": "other", "categoryExtension": "more"}, {}),
        ({"nested": {"a": [1, {"b": None}]}}, {"nested": {"a": [1.0, {"b": None}]}}),
        ({"nested": {"a": [1]}}, {"nested": {"a": [1, 2]}}),
        ({}, {"scope": {"of": "another"}}),
        ({}, {"byHand": True}),
    ],
)
def test_an_item_that_comes_back_ends_as_it_would_with_every_check(db, monkeypatch, first, again):
    def outcome():
        with db.sf() as session:
            try:
                stored = store(session, PERSON, {**read_items(session, PERSON)[0], **again})
                return stored, read_items(session, PERSON), read_document(session, PERSON)["revision"]
            except ValueError as error:
                return str(error)
            finally:
                session.rollback()

    monkeypatch.setattr(storage, "utc_now_iso_z", lambda: "2026-05-01T12:00:00Z")
    with db.sf.begin() as session:
        store(session, PERSON, fact(1, **first))
    now = outcome()
    monkeypatch.setattr(memory_items, "_identical", lambda one, other: False)
    assert now == outcome()


# --- what is stored --------------------------------------------------------------------------


@KINDS
def test_the_whole_memory_reads_as_it_was_written(db, memory):
    unknown = {"schemaVersion": 2, "nested": {"a": [1, 2.5, None, {"b": "ü\n"}], "": False}, "text": "not the content", "n": 9, "user_id": "x", "same": 0, "before": [1], "data": {"data": 1}, "revisionNote": "é"}
    first = fact(1, content="  Zoë likes\r\n茶 ", category="préférence", confidence=1, createdAt="2025-02-03T04:05:06.000007Z", source="t-1", expectedValidDays=30, **unknown)
    with db.sf.begin() as session:
        stored = store(session, memory, first, fact(2, source={"type": "manual", "threadId": None}, topics=["a"]), {"content": "Without an id"})
    with db.sf() as session:
        document = read_document(session, memory)
    assert document["facts"] == stored
    found = document["facts"][0]
    assert {key: found[key] for key in unknown} == unknown
    assert (found["content"], found["category"], found["confidence"], found["createdAt"], found["expectedValidDays"]) == ("Zoë likes\r\n茶", "préférence", 1.0, first["createdAt"], 30)
    assert (found["revision"], found["scope"]) == (1, {"of": "test"})
    assert len(document["facts"][2]["id"]) == len("fact_") + 32
    empty = create_empty_memory()
    assert document["revision"] == 1 and document.keys() == empty.keys()
    assert (document["user"], document["history"], document["version"]) == (empty["user"], empty["history"], empty["version"])
    [row] = [row for row in db.rows().values() if row["id"] == "fact_1"]
    assert row["made_at"] == datetime(2025, 2, 3, 4, 5, 6, 7, tzinfo=UTC)
    assert (row["same"], row["words"], row["by_hand"], row["expires_at"]) == (same_text("zoë LIKES\n茶"), "zoe likes 茶", False, None)


def test_a_memory_that_was_never_written_is_empty(db):
    with db.sf() as session:
        for memory in (of_person("nobody"), of_bot("s9"), of_person_with("nobody", "s9")):
            assert {**read_document(session, memory), "lastUpdated": ""} == {**create_empty_memory(), "lastUpdated": ""}
    assert db.rows(MemoryClearingRow) == {}, "reading makes no row"


def test_the_time_of_the_last_change_goes_with_the_document(db, monkeypatch):
    monkeypatch.setattr(memory_items, "_now", lambda: T1 + timedelta(microseconds=5))
    with db.sf.begin() as session:
        store(session, PERSON, fact(1), fact(2))
    monkeypatch.setattr(memory_items, "_now", lambda: T1 + DAY)
    with db.sf.begin() as session:
        assert read_document(session, PERSON)["lastUpdated"] == "2026-05-01T12:00:00.000005Z"
        store(session, PERSON, delete=["fact_1"])
        assert read_document(session, PERSON)["lastUpdated"] == "2026-05-02T12:00:00Z"


def test_the_revision_is_read_before_the_items(db):
    """So a change in between is found out by whoever saves, instead of being undone."""
    with db.sf.begin() as session:
        store(session, PERSON, fact(1))
    between = []

    def change(_connection, _cursor, statement, *_rest):
        if statement.startswith("SELECT") and "FROM memory_items" in statement and not between:
            between.append(True)
            with db.sf.begin() as other:
                store(other, PERSON, fact(1, content="Changed meanwhile"))

    with db.sf() as session:
        reader = session.connection()
        sa.event.listen(reader, "before_cursor_execute", change)
        document = read_document(session, PERSON)
    assert (between, document["revision"]) == ([True], 1)
    with db.sf.begin() as session, pytest.raises(MemoryManifestRevisionConflict):
        apply_changes(session, lock(session, PERSON), {"upserts": [fact(2)]}, scope={}, expected_revision=document["revision"])


@pytest.mark.parametrize("left, right", [("Likes tea", " likes TEA\n"), ("a\r\nb", "A\nb"), ("Straße", "STRASSE"), ("a\u2028b", "a\nb")])
def test_texts_count_as_the_same_by_the_rule_of_the_default_backend(left, right):
    assert _manual_fact_content_key(left) == _manual_fact_content_key(right)
    assert same_text(left) == same_text(right)


@pytest.mark.parametrize("left, right", [("Likes tea", "Likes  tea"), ("é", "e"), ("a b", "a\nb")])
def test_texts_that_the_default_backend_tells_apart_are_not_the_same(left, right):
    assert _manual_fact_content_key(left) != _manual_fact_content_key(right)
    assert same_text(left) != same_text(right)


@pytest.mark.parametrize(
    "wrong",
    [
        fact(1, content="x" * (64 * 1024 + 1)),
        fact(1, content="é" * (32 * 1024 + 1)),
        fact("i" * 251),
        fact(1, note=float("nan")),
        fact(1, note="\ud800"),
        fact(1, content=" "),
        fact(1, content="\x00"),
        fact("a\x00b"),
        fact("\ud800"),
        fact("é"),
        fact(1, category="x" * 3_000_000),
        fact(1, note="x" * 5_000_000),
        fact(1, note="é" * (32 * 1024)),
        fact(1, notes=["x" * 60 * 1024] * 2),
    ],
    ids=(
        ["too long", "too long in bytes", "a long id", "no number", "half a sign", "no text", "only a NUL", "a NUL in the id", "half a sign in the id", "another letter in the id"]
        + ["a long category", "a long field", "a field too long in bytes", "long fields"]
    ),
)
def test_what_cannot_be_kept_is_refused_and_nothing_is_written(db, wrong):
    with db.sf() as session:
        with pytest.raises(ValueError):
            store(session, PERSON, fact(2), wrong)
        session.rollback()
    assert db.rows() == {}


def test_too_many_details_are_called_that(db):
    with db.sf() as session, pytest.raises(ValueError, match=r"^A fact's details besides its text are too large \(64 KiB at most\)$"):
        store(session, PERSON, fact(1, note="x" * 64 * 1024))


def test_the_longest_item_is_kept_and_a_nul_is_left_out(db):
    with db.sf.begin() as session:
        longest = store(session, PERSON, fact("i" * 250, content="x" * 64 * 1024, note="x" * 63 * 1024), fact(1, content="Likes\x00 tea", category="con\x00text", note="a\x00b"))
        assert read_items(session, PERSON) == longest
    assert (longest[1]["content"], longest[1]["category"], longest[1]["note"]) == ("Likes tea", "context", "a\x00b")


def test_two_changes_to_one_item_in_a_set_are_refused(db):
    with db.sf() as session:
        store(session, PERSON, fact(1))
        for upserts, deletes in (([fact(2), fact(2)], []), ([fact(1)], ["fact_1"]), ([], ["fact_1", "fact_1"])):
            with pytest.raises(ValueError, match="Two changes"):
                store(session, PERSON, *upserts, delete=deletes)


# --- revisions -------------------------------------------------------------------------------


@KINDS
def test_a_change_to_an_item_that_changed_since_is_refused(db, memory):
    with db.sf.begin() as session:
        store(session, memory, fact(1), fact(2))
        old = seen(session, memory)
        store(session, memory, fact(1, content="Changed first"))
        now = read_items(session, memory)
        for late in (dict(upserts=[fact(1, content="Late")]), dict(delete=["fact_1"])):
            with pytest.raises(MemoryFactRevisionConflict):
                store(session, memory, *late.get("upserts", ()), delete=late.get("delete", ()), rebase=True, seen=old)
        # One that is gone, one that is there already, and one without a revision.
        for revisions, upserts, deletes in (({"fact_3": 1}, [fact(3)], []), ({"fact_3": 1}, [], ["fact_3"]), ({}, [fact(2)], []), ({}, [], ["fact_2"])):
            with pytest.raises(MemoryFactRevisionConflict):
                store(session, memory, *upserts, delete=deletes, seen=(2, revisions))
        assert read_items(session, memory) == now


def test_a_change_beside_another_needs_leave_and_no_summary(db):
    with db.sf.begin() as session:
        store(session, PERSON, fact(1), fact(2))
        old = seen(session, PERSON)
        store(session, PERSON, fact(1, content="Changed first"))
        with pytest.raises(MemoryManifestRevisionConflict):
            store(session, PERSON, fact(2, content="Second"), seen=old)
        held = lock(session, PERSON)
        changes = {"upserts": [fact(2, content="Second")], "upsertRevisions": old[1]}
        for refused in ({**changes, "summaries": {}}, {}):
            with pytest.raises(MemoryManifestRevisionConflict):
                apply_changes(session, held, refused, scope={}, expected_revision=old[0], rebase=True)
        for no_revision in (None, True, "2"):
            with pytest.raises(ValueError):
                apply_changes(session, held, changes, scope={}, expected_revision=no_revision, rebase=True)
        apply_changes(session, held, changes, scope={}, expected_revision=old[0], rebase=True)
        assert contents(session, PERSON) == ["Changed first", "Second"]
        assert [item["revision"] for item in read_items(session, PERSON)] == [2, 2]


# --- two at the same moment --------------------------------------------------------------------


class Second:
    """Work of another connection that begins while the first still holds its rows."""

    def __init__(self, db, work):
        self.db, self.work, self.error = db, work, None
        self.began, self.pid = threading.Event(), None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        try:
            with self.db.sf.begin() as session:
                if self.db.dialect == "postgresql":
                    self.pid = session.scalar(sa.text("SELECT pg_backend_pid()"))
                self.began.set()
                self.work(session)
        except Exception as error:  # noqa: BLE001 -- the test looks at it
            self.error = error

    def waits(self):
        assert self.began.wait(10)
        if self.db.dialect == "sqlite":
            # Nothing tells who waits for the file: it has begun and does not end.
            self.thread.join(0.3)
            assert self.thread.is_alive()
            return
        until = time.monotonic() + 10
        while time.monotonic() < until:
            with self.db.sf() as session:
                if session.scalar(sa.text("SELECT wait_event_type FROM pg_stat_activity WHERE pid = :pid"), {"pid": self.pid}) == "Lock":
                    return
            assert self.thread.is_alive()
            time.sleep(0.01)
        raise AssertionError("It did not wait")

    def ends(self):
        self.thread.join(10)
        assert not self.thread.is_alive()
        return self.error


@KINDS
@pytest.mark.parametrize("same", [False, True], ids=["different items", "the same item"])
def test_of_two_changes_at_once_both_are_kept_or_the_second_is_refused(db, memory, same):
    with db.sf.begin() as session:
        store(session, memory, fact(1), fact(2))
        at = seen(session, memory)
    with db.sf() as first:
        with first.begin():
            store(first, memory, fact(1, content="First"), seen=at)
            second = Second(db, lambda session: store(session, memory, fact(1 if same else 2, content="Second"), rebase=True, seen=at))
            second.waits()
    error = second.ends()
    with db.sf() as session:
        document = read_document(session, memory)
    if same:
        assert isinstance(error, MemoryFactRevisionConflict)
        assert [item["content"] for item in document["facts"]] == ["First", "The shop has 2 doors"]
        assert document["revision"] == at[0] + 1
    else:
        assert error is None
        assert [item["content"] for item in document["facts"]] == ["First", "Second"]
        assert document["revision"] == at[0] + 2


@pytest.mark.parametrize("memory, waits", [(PERSON, True), (AGENT, True), (WITH, False), (BOT, False)], ids=["main chat", "agent", "person with a synth", "synth"])
def test_the_memories_of_one_person_take_turns_and_others_do_not(db, memory, waits):
    if db.dialect == "sqlite":
        pytest.skip("SQLite lets one connection write at a time")
    with db.sf.begin() as session:
        for each in (PERSON, AGENT, WITH):
            lock(session, each)
    with db.sf() as first:
        with first.begin():
            lock(first, of_person("ann", "other"))
            second = Second(db, lambda session: store(session, memory, fact(1)))
            if waits:
                second.waits()
            else:
                assert second.ends() is None
    assert second.ends() is None
    assert len(db.rows()) == 1


@pytest.mark.parametrize("known", [False, True], ids=["a new person", "a known one"])
@pytest.mark.parametrize("memory", [AGENT, WITH], ids=["agent", "person with a synth"])
def test_nobody_adds_a_memory_while_everything_of_the_person_is_cleared(db, memory, known):
    if known:
        with db.sf.begin() as session:
            lock(session, PERSON)
    with db.sf() as first:
        with first.begin():
            # Where the row is there already, holding it has to be enough: nothing is written to it yet.
            clear_person(first, "ann") if not known else lock(first, PERSON)
            second = Second(db, lambda session: store(session, memory, fact(1)))
            second.waits()
            assert [row.agent_name for row in clear_person(first, "ann")] == [""]
    assert second.ends() is None
    assert len(db.rows()) == 1


def _forget(database, *synths):
    async def body():
        engine = create_async_engine(database.async_url, poolclass=NullPool)
        async with async_sessionmaker(engine)() as session, session.begin():
            await ownership.forget(session, synths)
        await engine.dispose()

    asyncio.run(body())


@pytest.mark.parametrize("many", [lambda session: clear_person(session, "ann"), lambda session: forget_synths(session, ["s1"])], ids=["everything of a person", "a synth"])
@pytest.mark.parametrize("holds_the_memory", [False, True])
def test_a_deletion_of_many_and_another_writer_both_finish(db, many, holds_the_memory):
    """Who holds no memory takes the items by their number; who holds one, as it likes."""
    if db.dialect == "sqlite":
        pytest.skip("SQLite lets one connection write at a time")
    with db.sf.begin() as session:
        store(session, WITH, fact(1), fact(2))
    with db.sf.begin() as session:
        # From now on the first is stored after the second.
        session.execute(sa.text("UPDATE memory_items SET words = 'doors' WHERE id = 'fact_1'"))
    item = sa.text("SELECT n FROM memory_items WHERE id = :id FOR UPDATE")
    with db.sf() as first:
        with first.begin():
            if holds_the_memory:
                lock(first, WITH)
            for step, key in enumerate(("fact_2", "fact_1") if holds_the_memory else ("fact_1", "fact_2")):
                first.execute(item, {"id": key})
                if step == 0:
                    second = Second(db, many)
                    second.waits()
    assert second.ends() is None
    assert db.rows() == {}


def test_two_that_add_the_same_memory_both_get_it(db):
    with db.sf() as first:
        with first.begin():
            store(first, AGENT, fact(1))
            second = Second(db, lambda session: store(session, AGENT, fact(2), rebase=True, seen=(0, {})))
            second.waits()
    assert second.ends() is None
    assert {row["id"] for row in db.rows().values()} == {"fact_1", "fact_2"}
    assert sorted(db.rows(MemoryClearingRow)) == [("ann", ""), ("ann", "helper")]


def test_the_main_chats_row_is_locked_first_and_the_items_last(db):
    with db.sf.begin() as session:
        store(session, AGENT, fact(1), fact(2), fact(3))
        store(session, of_person("ann", "aa"), fact(1))
    with db.sf.begin() as session, statements(db.engine) as asked:
        held = lock(session, AGENT)
        apply_changes(session, held, {"upserts": [fact(3, content="c"), fact(1, content="a")], "upsertRevisions": {"fact_1": 1, "fact_3": 1}}, scope={}, expected_revision=1)
        clear_person(session, "ann")
    of_rows = [index for index, (statement, _parameters) in enumerate(asked) if statement.startswith("SELECT") and "FROM memory_clearings" in statement]
    writes = [index for index, (statement, _parameters) in enumerate(asked) if statement.startswith(("UPDATE memory_items", "DELETE FROM memory_items")) and "WHERE 0" not in statement]
    assert "ORDER BY memory_clearings.agent_name" in asked[of_rows[0]][0] and of_rows[0] < writes[0]
    if db.dialect == "postgresql":
        assert all(statement.endswith("FOR UPDATE") for statement, _parameters in (asked[index] for index in of_rows))
        with db.sf() as session:
            assert session.scalars(sa.text("SELECT agent_name FROM memory_clearings ORDER BY agent_name")).all()[0] == ""
    # The items in the order they were added, whatever the order of the change set.
    numbers = [parameters[-1] if isinstance(parameters, tuple) else next(value for key, value in parameters.items() if key.endswith("_n")) for parameters in asked[writes[0]][1]]
    assert numbers == sorted(numbers) and len(numbers) == 2


def test_the_lock_is_the_right_to_write_on_sqlite(db):
    if db.dialect != "sqlite":
        pytest.skip("PostgreSQL locks rows")
    impatient = sa.create_engine(db.engine.url, connect_args={"timeout": 0}, poolclass=NullPool)
    with db.sf.begin() as session:
        store(session, PERSON, fact(1))
    with db.sf() as first, first.begin():
        lock(first, PERSON)
        with impatient.connect() as second:
            assert second.scalar(sa.text("SELECT count(*) FROM memory_items")) == 1, "a reader does not wait"
            with pytest.raises(sa.exc.OperationalError, match="locked"):
                second.execute(sa.text("UPDATE memory_items SET revision = 9"))


@KINDS
def test_the_lock_reads_the_row_as_it_is_now(db, memory):
    with db.sf.begin() as session:
        store(session, memory, fact(1))
    with db.sf() as session:
        # As an admission may have done before.
        early = session.scalars(sa.select(AgentMemoryRow if memory == BOT else MemoryClearingRow)).all()
        assert early
        with db.sf.begin() as other:
            store(other, memory, fact(2))
        held = lock(session, memory)
        assert (held.row.revision, held.row in early) == (2, True)


def test_a_synth_without_a_memory_is_not_given_one(db):
    with db.sf() as session, pytest.raises(LookupError):
        lock(session, of_bot("s9"))


# --- whose they are ----------------------------------------------------------------------------

EVERYBODYS = (BOT, of_bot("s2"), PERSON, AGENT, WITH, of_person("ben"), of_person_with("ben", "s1"), of_person_with("ann", "s2"))


@pytest.fixture
def everybodys(db):
    """The same two ids in every memory."""
    with db.sf.begin() as session:
        for index, memory in enumerate(EVERYBODYS):
            store(session, memory, fact(1, content=f"First of {index}"), fact(2, content=f"Second of {index}"))
    return db


def _left(session):
    return {index: contents(session, memory) for index, memory in enumerate(EVERYBODYS)}


@pytest.mark.parametrize("mine", range(len(EVERYBODYS)))
def test_nothing_reaches_an_item_of_another_memory(everybodys, mine):
    memory = EVERYBODYS[mine]
    others = {index: [f"First of {index}", f"Second of {index}"] for index in range(len(EVERYBODYS)) if index != mine}

    def of_others(session):
        left = _left(session)
        del left[mine]
        return left

    with everybodys.sf() as session:
        assert contents(session, memory) == [f"First of {mine}", f"Second of {mine}"]
        assert [item["content"] for item in read_items(session, memory, ["fact_2", "fact_9"])] == [f"Second of {mine}"]
        store(session, memory, fact(1, content="Mine"), fact(3), delete=["fact_2"])
        assert (contents(session, memory), of_others(session)) == (["Mine", "The shop has 3 doors"], others)
        times = dict(session.execute(sa.select(MemoryItemRow.n, MemoryItemRow.used_at)).all())
        assert count_use(session, memory, ["fact_1", "fact_2"], at=T1 + 9999 * DAY) == 1
        assert sum(times[n] != at for n, at in session.execute(sa.select(MemoryItemRow.n, MemoryItemRow.used_at))) == 1
        assert make_room(session, lock(session, memory), 1) == Room(("fact_3",), 0)
        assert of_others(session) == others
        assert clear(session, lock(session, memory)) == 1
        assert (contents(session, memory), of_others(session)) == ([], others)


def test_a_synths_memory_and_a_persons_with_it_never_show_each_other(everybodys):
    with everybodys.sf() as session:
        synth, with_it, person = (session.scalars(sa.select(MemoryItemRow).where(memory_items.where(memory))).all() for memory in (BOT, WITH, PERSON))
    assert {(row.instance_id, row.user_id, row.agent_name) for row in synth} == {("s1", "", "")}
    assert {(row.instance_id, row.user_id, row.agent_name) for row in with_it} == {("s1", "ann", "")}
    assert {(row.instance_id, row.user_id, row.agent_name) for row in person} == {("", "ann", "")}
    for nobody in (lambda: of_bot(""), lambda: of_person(""), lambda: of_person_with("", "s1"), lambda: of_person_with("ann", "")):
        with pytest.raises(ValueError):
            nobody()


def test_a_persons_memory_goes_by_the_name_of_their_folder():
    assert of_person("a@b.example", "__DEFAULT__") == ("", make_safe_user_id("a@b.example"), "")
    assert of_person("ann", "Helper") == of_person("ann", "helper") == ("", "ann", "helper")
    assert of_person_with("a@b.example", "s1").user_id == make_safe_user_id("a@b.example")


# --- clearing ------------------------------------------------------------------------------------


@KINDS
def test_clearing_one_memory_empties_it_and_raises_its_revision(everybodys, memory):
    with everybodys.sf.begin() as session:
        held = lock(session, memory)
        held.row.dropped = [{"ids": ["fact_0"]}]
        assert clear(session, held) == 2
        document = read_document(session, memory)
        assert (document["facts"], document["revision"], held.row.dropped) == ([], 2, None)
        with pytest.raises(MemoryManifestRevisionConflict):
            store(session, memory, fact(1), seen=(1, {}))


def test_forgetting_everything_of_a_person_takes_every_memory_of_theirs_and_no_other(everybodys):
    with everybodys.sf.begin() as session:
        for memory in (PERSON, AGENT):
            lock(session, memory).row.dropped = [{"ids": ["fact_0"]}]
        rows = clear_person(session, "ann")
        assert [row.dropped for row in rows] == [None] * 4
        assert [(row.agent_name, row.revision) for row in rows] == [("", 2), ("helper", 2), ("with.s1", 2), ("with.s2", 2)]
        left = _left(session)
        assert [index for index, found in left.items() if found] == [0, 1, 5, 6]


def _ways_to_items(connection, statement):
    """How the database looks for rows of ``memory_items`` in this statement, and whether each way is an index's own."""
    sql = str(statement.compile(connection.engine, compile_kwargs={"literal_binds": True}))
    if connection.dialect.name == "sqlite":
        lines = [row[-1] for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql)]
        return [(line, line.startswith("SEARCH") and "=?" in line and "ANY(" not in line) for line in lines if " memory_items" in line]

    def nodes(node):
        yield node
        for child in node.get("Plans", ()):
            yield from nodes(child)

    # The tables here are small. Without a scan PostgreSQL shows whether it has another way.
    connection.exec_driver_sql("SET LOCAL enable_seqscan = off")
    [[[plan]]] = connection.exec_driver_sql("EXPLAIN (FORMAT JSON) " + sql.replace("%", "%%")).all()
    return [(node, "Index Cond" in node or "Recheck Cond" in node or "TID Cond" in node) for node in nodes(plan["Plan"]) if node.get("Relation Name") == "memory_items" and node["Node Type"] != "ModifyTable"]


@pytest.mark.parametrize("what", ["a person", "synths", "an account"])
def test_whatever_goes_with_somebody_is_found_by_an_index(db, what):
    items = MemoryItemRow.__table__
    if what == "an account":
        only = selection.rows(selection._ENTRIES["memory_items"], Gone("ann", synth_ids=["s1"]))
    else:
        only = MemoryItemRow.user_id == "ann" if what == "a person" else MemoryItemRow.instance_id.in_(["s1", "s2"])
    with db.engine.connect() as connection:
        for statement in (sa.delete(items).where(only), *([memory_items.in_order(only)] if db.dialect == "postgresql" else [])):
            ways = _ways_to_items(connection, statement)
            assert ways and all(own for _way, own in ways), ways


def test_deleting_a_synth_takes_its_items_and_what_people_had_with_it(everybodys):
    _forget(everybodys, "s1")
    assert list(everybodys.rows(AgentMemoryRow)) == [("s2",)]
    with everybodys.sf() as session:
        assert [index for index, found in _left(session).items() if found] == [1, 2, 3, 5, 7]


def test_a_persons_marks_go_with_the_conversation(db):
    with db.sf.begin() as session:
        session.add_all(PersonMemoryMarkRow(user_id=user, agent_name=agent, thread_id=thread, mark=["id", "m"], handed_at=T1) for user, agent, thread in (("ann", "", "t1"), ("ann", "helper", "t1"), ("ann", "", "t2")))

    async def body():
        engine = create_async_engine(db.async_url, poolclass=NullPool)
        async with async_sessionmaker(engine)() as session, session.begin():
            await forget_marks_of_thread(session, "t1")
        await engine.dispose()

    asyncio.run(body())
    assert list(db.rows(PersonMemoryMarkRow)) == [("ann", "", "t2")]


# --- use -----------------------------------------------------------------------------------------


@pytest.fixture
def used(db, monkeypatch):
    """Three items, last used at T1."""
    monkeypatch.setattr(memory_items, "_now", lambda: T1)
    with db.sf.begin() as session:
        for memory in (BOT, PERSON):
            store(session, memory, fact(1), fact(2), fact(3))
    return db


@pytest.mark.parametrize("memory", [BOT, PERSON], ids=["synth", "person"])
def test_a_use_is_noted_on_the_item_and_nowhere_else(used, memory):
    items, people, synths = used.rows(), used.rows(MemoryClearingRow), used.rows(AgentMemoryRow)
    at = T1 + 2 * DAY
    with used.sf.begin() as session, statements(used.engine) as asked:
        start = written(session)
        asked.clear()
        assert count_use(session, memory, ["fact_1", "fact_3", "fact_3", "gone"], at=at) == 2
        assert len(asked) == 1
        assert written(session) - start == 2
    meant = {key for key, row in items.items() if (row["instance_id"], row["user_id"]) == memory[:2] and row["id"] in ("fact_1", "fact_3")}
    assert used.rows() == {key: {**row, "used_at": at} if key in meant else row for key, row in items.items()}
    assert (used.rows(MemoryClearingRow), used.rows(AgentMemoryRow)) == (people, synths)


@pytest.mark.parametrize(
    "later, always, noted",
    [(DAY, False, 0), (DAY + timedelta(seconds=1), False, 1), (timedelta(seconds=1), True, 1), (timedelta(0), True, 0), (-DAY, True, 0)],
    ids=["a day", "more than a day", "a lookup", "the same moment", "an earlier one that arrives late"],
)
def test_a_use_is_noted_once_a_day_and_never_goes_back(used, later, always, noted):
    with used.sf.begin() as session:
        assert count_use(session, PERSON, ["fact_1"], at=T1 + later, always=always) == noted
        assert count_use(session, PERSON, [], at=T1 + 9 * DAY, always=True) == 0
    [row] = [row for row in used.rows().values() if row["user_id"] and row["id"] == "fact_1"]
    assert row["used_at"] == (T1 + later if noted else T1)


def test_a_use_does_not_wait_for_a_writer(used):
    """PostgreSQL passes over the row that is being written. SQLite has one writer: there the use gives up as soon as its connection allows."""
    at = T1 + 2 * DAY
    impatient = sa.create_engine(used.engine.url, connect_args={"timeout": 0} if used.dialect == "sqlite" else {"options": "-c lock_timeout=1"}, poolclass=NullPool)
    with used.sf() as writer:
        with writer.begin():
            store(writer, PERSON, fact(1, content="Being written"))
            with sessionmaker(impatient)() as session:
                if used.dialect == "sqlite":
                    with pytest.raises(sa.exc.OperationalError, match="locked"):
                        count_use(session, PERSON, ["fact_1", "fact_2"], at=at)
                else:
                    with session.begin():
                        assert count_use(session, PERSON, ["fact_1", "fact_2"], at=at) == 1
    found = {row["id"]: (row["text"], row["used_at"]) for row in used.rows().values() if row["user_id"]}
    assert found["fact_1"] == ("Being written", T1)
    assert found["fact_2"][1] == (T1 if used.dialect == "sqlite" else at)


def test_a_writer_that_meets_a_use_keeps_both(used):
    if used.dialect == "sqlite":
        pytest.skip("SQLite lets one connection write at a time")
    with used.sf() as reader:
        with reader.begin():
            assert count_use(reader, PERSON, ["fact_1", "fact_2"], at=T1 + 2 * DAY) == 2
            second = Second(used, lambda session: store(session, PERSON, fact(1, content="Changed")))
            second.waits()
    assert second.ends() is None
    found = {row["id"]: (row["text"], row["used_at"]) for row in used.rows().values() if row["user_id"]}
    assert (found["fact_1"], found["fact_2"][1]) == (("Changed", T1), T1 + 2 * DAY)


def test_what_is_stored_or_changed_counts_as_used(used, monkeypatch):
    later = T1 + timedelta(minutes=1)
    monkeypatch.setattr(memory_items, "_now", lambda: later)
    with used.sf.begin() as session:
        document = read_items(session, PERSON)
        document[1]["confidence"] = 0.1
        store(session, PERSON, *document, fact(4))
    assert {row["id"]: row["used_at"] for row in used.rows().values() if row["user_id"]} == {"fact_1": T1, "fact_2": later, "fact_3": T1, "fact_4": later}


# --- room ----------------------------------------------------------------------------------------


@pytest.fixture
def full(db, monkeypatch):
    """Six items, each used a day later than the next: fact_5 the longest ago."""
    monkeypatch.setattr(memory_items, "_now", lambda: T1)
    with db.sf.begin() as session:
        for memory in (BOT, PERSON):
            store(session, memory, *(fact(number, confidence=1 - number / 10) for number in range(6)))
        for number in range(6):
            session.execute(sa.update(MemoryItemRow).where(MemoryItemRow.id == f"fact_{number}").values(used_at=T1 - number * DAY))
    return db


def mark(session, *ids, **values):
    session.execute(sa.update(MemoryItemRow).where(MemoryItemRow.id.in_(ids)).values(**values))


def room(session, memory, limit, new=()):
    found = make_room(session, lock(session, memory), limit, new=new)
    return found, sorted(int(item["id"][5:]) for item in read_items(session, memory))


@pytest.mark.parametrize("memory", [BOT, PERSON], ids=["synth", "person"])
def test_what_was_not_used_for_the_longest_time_goes_first(full, memory):
    with full.sf() as session:
        assert room(session, memory, 6) == (Room((), 0), [0, 1, 2, 3, 4, 5])
        assert room(session, memory, 4) == (Room(("fact_5", "fact_4"), 0), [0, 1, 2, 3])
        # What was used just now stays, whatever it was before.
        mark(session, "fact_3", used_at=T1)
        assert room(session, memory, 3) == (Room(("fact_2",), 0), [0, 1, 3])
        assert read_document(session, memory)["revision"] == 1, "the change it belongs to has raised it"


def test_of_equal_times_the_one_added_first_goes(full):
    with full.sf() as session:
        mark(session, *(f"fact_{number}" for number in range(6)), used_at=T1)
        assert room(session, PERSON, 4) == (Room(("fact_0", "fact_1"), 0), [2, 3, 4, 5])


def test_what_a_person_wrote_and_what_is_new_stays_and_the_rest_is_said(full):
    with full.sf() as session:
        mark(session, "fact_5", "fact_4", "fact_3", by_hand=True)
        assert room(session, PERSON, 5, new=["fact_2"]) == (Room(("fact_1",), 0), [0, 2, 3, 4, 5])
        # Still over the limit, but something could go for the new one, so it is kept.
        assert room(session, PERSON, 3, new=["fact_2"]) == (Room(("fact_0",), 0), [2, 3, 4, 5])
        assert room(session, PERSON, 3, new=["fact_2"]) == (Room((), 1), [2, 3, 4, 5])
        assert room(session, PERSON, 3) == (Room(("fact_2",), 0), [3, 4, 5])
        assert room(session, PERSON, 1) == (Room((), 0), [3, 4, 5]), "nothing was added, so nothing is refused"


@pytest.mark.parametrize("limit, by_hand, new, without", [(5, 6, 1, 1), (4, 6, 1, 1), (5, 5, 1, 1), (4, 4, 2, 2), (4, 3, 2, 1), (5, 4, 2, 1), (4, 3, 1, 0)])
def test_only_new_items_for_which_nothing_can_go_are_without_room(full, limit, by_hand, new, without):
    with full.sf() as session:
        ids = [f"fact_{number}" for number in range(6)]
        mark(session, *ids[:by_hand], by_hand=True)
        added = ids[6 - new :]
        found = make_room(session, lock(session, PERSON), limit, new=added)
        assert (found.without, set(found.dropped) & {*added, *ids[:by_hand]}) == (without, set())


@pytest.mark.parametrize("new, first", [(0, 10), (1, 11), (3, 13)])
def test_a_lowered_limit_is_reached_ten_items_at_a_time(large, new, first):
    with taken_back(large) as session:
        store(session, BOT, *(fact(number) for number in range(MANY, 5000)))
        added = [f"added{number}" for number in range(new)]
        if added:
            store(session, BOT, *(fact(1, id=key) for key in added))
        found = make_room(session, lock(session, BOT), 100, new=added)
        # All were stored in one save, so the ones added first go first.
        assert found == Room(tuple(f"fact_{number}" for number in range(first)), 0)
        assert make_room(session, lock(session, BOT), 100) == Room(tuple(f"fact_{number}" for number in range(first, first + 10)), 0)


def test_a_lowered_limit_is_reached_in_the_end(large):
    with taken_back(large) as session:
        store(session, BOT, *(fact(number) for number in range(MANY, 5000)))
        held, saves = lock(session, BOT), 0
        while make_room(session, held, 100).dropped:
            saves += 1
            assert saves <= 490
        assert (saves, len(read_items(session, BOT))) == (490, 100)
        assert read_items(session, BOT)[0]["id"] == "fact_4900"


# --- typed by hand -------------------------------------------------------------------------------


def _typed(session, memory):
    items = read_items(session, memory)
    assert all(item.get("byHand", True) is True for item in items) and not any("byHand" in data for data in session.scalars(sa.select(MemoryItemRow.data)))
    return [item["id"] for item in items if "byHand" in item]


@KINDS
def test_an_import_says_which_items_were_typed_by_hand(db, memory):
    with db.sf.begin() as session:
        given = [fact(1, byHand=True), fact(2), fact(3, byHand=False), fact(4, byHand="true"), fact(5, byHand=1)]
        stored = store(session, memory, *given, take_by_hand=True)
        assert _typed(session, memory) == ["fact_1"]
        assert stored == read_items(session, memory)
        # What was downloaded and imported again is as it was, also in place of other items.
        downloaded = read_document(session, memory)["facts"]
        clear(session, lock(session, memory))
        store(session, memory, *downloaded, take_by_hand=True)
        assert read_items(session, memory) == downloaded
        store(session, memory, {**downloaded[0], "byHand": False}, {**downloaded[1], "byHand": True}, take_by_hand=True)
        assert _typed(session, memory) == ["fact_2"]


@KINDS
def test_nobody_else_can_set_or_take_away_that_an_item_was_typed_by_hand(db, memory):
    with db.sf.begin() as session:
        store(session, memory, fact(1, byHand=True), fact(2), take_by_hand=True)
        first, second = read_items(session, memory)
        store(session, memory, {**first, "content": "Said later", "byHand": False}, {**second, "byHand": True}, fact(3, byHand=True))
        assert _typed(session, memory) == ["fact_1"]
        without = {key: value for key, value in read_items(session, memory)[0].items() if key != "byHand"}
        before = seen(session, memory)
        store(session, memory, without, {**read_items(session, memory)[1], "byHand": True})
        assert (_typed(session, memory), seen(session, memory)) == (["fact_1"], before), "nothing differs"
        store(session, memory, {**without, "content": "Said by somebody again"})
        assert _typed(session, memory) == ["fact_1"]
        # Only its removal ends it.
        store(session, memory, delete=["fact_1"])
        store(session, memory, fact(1))
        assert _typed(session, memory) == []


def test_short_lived_items_neither_count_nor_go(full):
    with full.sf() as session:
        mark(session, "fact_5", "fact_0", expires_at=T1 + DAY)
        assert room(session, PERSON, 4) == (Room((), 0), [0, 1, 2, 3, 4, 5])
        assert room(session, PERSON, 3) == (Room(("fact_4",), 0), [0, 1, 2, 3, 5])


def test_what_was_dropped_is_noted_by_id_and_only_the_latest_notes_are_kept(full, monkeypatch):
    monkeypatch.setattr(memory_items, "NOTES_OF_DROPPED", 2)
    for limit in (5, 4, 2):
        with full.sf.begin() as session:
            room(session, PERSON, limit)
    [row] = full.rows(MemoryClearingRow).values()
    assert row["dropped"] == [{"at": T1.isoformat(), "limit": 4, "ids": ["fact_4"]}, {"at": T1.isoformat(), "limit": 2, "ids": ["fact_3", "fact_2"]}]
    # It is no deletion: the same item can be stored again.
    with full.sf.begin() as session:
        store(session, PERSON, fact(4))
    assert row["deleted_at"] is None


# --- through the drivers of the Gateway ------------------------------------------------------------


@KINDS
def test_the_functions_work_in_a_session_of_the_gateway(db, memory):
    async def body():
        engine = create_async_engine(db.async_url, poolclass=NullPool, json_serializer=dumps_json_safe)
        sf = async_sessionmaker(engine)
        try:
            for change in (lambda session: store(session, memory, fact(1), fact(2), fact(3)), lambda session: store(session, memory, fact(1, content="Changed"), delete=["fact_2"])):
                async with sf() as session, session.begin():
                    await session.run_sync(change)
            async with sf() as session, session.begin():
                assert await session.run_sync(lambda session: count_use(session, memory, ["fact_1"], at=datetime.now(UTC) + DAY, always=True)) == 1
            async with sf() as session, session.begin():
                assert (await session.run_sync(lambda session: make_room(session, lock(session, memory), 1))).dropped == ("fact_3",)
                document = await session.run_sync(lambda session: read_document(session, memory))
                assert ([item["content"] for item in document["facts"]], document["revision"]) == (["Changed"], 2)
                assert await session.run_sync(lambda session: clear(session, lock(session, memory))) == 1
        finally:
            await engine.dispose()

    asyncio.run(body())
    assert db.rows() == {}
