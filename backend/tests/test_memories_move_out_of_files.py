"""People's memories move from the files into the database once, and what cannot be read stays where it is."""

import json
import logging
import sqlite3
import threading
from contextlib import closing, nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from langchain_core.messages import HumanMessage
from test_people_memory_in_rows import ANN, BEN, MAIN, add, clearing, release, texts
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template

from deerflow.agents.memory import memory_files
from deerflow.agents.memory.backends.deermem.deermem.config import DeerMemConfig
from deerflow.agents.memory.backends.deermem.deermem.core.paths import DEFAULT_AGENT_BUCKET, agent_facts_directory, agent_watermark_path, fact_file_path, memory_file_path
from deerflow.agents.memory.backends.deermem.deermem.core.retrieval import INDEX_FILENAME
from deerflow.agents.memory.backends.deermem.deermem.core.storage import FileMemoryStorage, MemoryCleared, MemoryLockTimeout, MemoryStorageCorruption, learning_from
from deerflow.agents.memory.database_pool import MemoryPool, MemoryUnavailable
from deerflow.persistence.memory_items import MemoryItemRow, PersonMemoryMarkRow
from deerflow.persistence.user.model import UserRow
from deerflow.utils.messages import ACCEPTED_AT_KEY

BAKER = "baker"
RYE, TRAM, PLUM = "Rye bread wants a warm oven", "Ann takes the tram", "The plum tree is Ben's"
LONG_AGO = "2024-03-01T08:00:00Z"


@pytest.fixture
def config(tmp_path):
    return DeerMemConfig(storage_path=str(tmp_path / "files"), retrieval_adapter="")


@pytest.fixture
def files(config):
    return FileMemoryStorage(config)


@pytest.fixture
def pool(db):
    made = MemoryPool(db.engine.url.render_as_string(hide_password=False))
    yield made
    made.close()


def keep(files, content, *, agent=DEFAULT_AGENT_BUCKET, user=ANN, **more):
    """One more fact in the files."""
    number = len(files.load(agent, user_id=user)["facts"])
    fact = {"id": f"fact_{agent}_{number}".replace("-", "_"), "content": content, "category": "context", "confidence": 0.8, "createdAt": LONG_AGO, "updatedAt": LONG_AGO, "source": "chat-1", **more}
    files.apply_changes({"upserts": [fact]}, agent_name=agent, user_id=user)
    return fact["id"]


def folder(config, user=ANN):
    return memory_file_path(config, user_id=user).parent


def left(config, user=ANN):
    """Every file of the person that is still there."""
    return sorted(str(path.relative_to(folder(config, user))) for path in folder(config, user).glob("**/*") if path.is_file())


def spoil(config, fact, agent=DEFAULT_AGENT_BUCKET, user=ANN):
    path = fact_file_path(memory_file_path(config, user_id=user), fact, agent_name=agent)
    path.write_text("Nobody may read this in a log", encoding="utf-8")
    return path


def marks(db, agent="", user=ANN):
    row = PersonMemoryMarkRow
    with db.sf() as session:
        return [(found.thread_id, found.mark) for found in session.scalars(sa.select(row).filter_by(user_id=user, agent_name=agent).order_by(row.handed_at))]


# --- what is moved ----------------------------------------------------------------------------


def test_every_memory_is_found_in_the_database_and_its_files_are_gone(config, files, pool, db, process):
    tram, rye = keep(files, TRAM), keep(files, RYE, agent=BAKER)
    keep(files, PLUM, user=BEN)
    (definition := folder(config) / "agents" / BAKER / "config.yaml").write_text("name: baker\n", encoding="utf-8")
    definition.with_name("SOUL.md").write_text("Bakes", encoding="utf-8")

    assert memory_files.move(pool, config) == (2, 0)

    memory = process()
    assert texts(memory) == [TRAM] and texts(memory, BAKER) == [RYE] and texts(memory, user_id=BEN) == [PLUM]
    [fact] = memory._storage.load(**MAIN)["facts"]
    assert fact["id"] == tram != rye and fact["createdAt"] == LONG_AGO and fact["updatedAt"] == LONG_AGO and fact["source"]["threadId"] == "chat-1"
    assert "byHand" not in fact
    assert [clearing(db, agent, user).files for agent, user in (("", ANN), (BAKER, ANN), ("", BEN))] == ["moved"] * 3
    assert left(config) == [f"agents/{BAKER}/SOUL.md", f"agents/{BAKER}/config.yaml"] and left(config, BEN) == []
    with db.sf() as session:
        assert {used.year for used in session.scalars(sa.select(MemoryItemRow.used_at))} == {2024}


def old_agent_memory(config):
    place = folder(config) / "agents" / BAKER
    place.mkdir(parents=True)
    old = {
        "version": "1.0",
        "user": {"workContext": {"summary": "The bakery moved", "updatedAt": LONG_AGO}},
        "facts": [{"id": "fact_old", "content": RYE, "category": "context", "confidence": 0.9, "createdAt": LONG_AGO, "source": "chat-1"}],
    }
    (place / "memory.json").write_text(json.dumps(old), encoding="utf-8")


def test_an_old_agent_memory_alone_leaves_no_shared_summary_on_the_first_start(config, pool, process):
    old_agent_memory(config)
    assert memory_files.move(pool, config) == (1, 0)
    assert texts(process(), BAKER) == [RYE] and texts(process()) == []
    assert left(config) == []
    assert memory_files.move(pool, config) == (0, 0)


def test_an_interrupted_agent_migration_keeps_its_summary_and_journal(config, pool, process, monkeypatch):
    old_agent_memory(config)
    journal = folder(config) / ".memory.journal.json"
    unlink = Path.unlink

    def interrupt(path, **kwargs):
        if path == journal:
            raise OSError
        return unlink(path, **kwargs)

    monkeypatch.setattr(Path, "unlink", interrupt)
    assert memory_files.move(pool, config) == (0, 1)
    assert texts(process(), BAKER) == []
    assert journal.is_file()
    assert "The bakery moved" in (folder(config) / "memory.json").read_text(encoding="utf-8")
    assert (folder(config) / "agents" / BAKER / "memory.json").is_file()


def test_a_memory_in_its_oldest_form_is_moved_too(config, pool, process):
    for place, content in ((folder(config), TRAM), (folder(config) / "agents" / BAKER, RYE)):
        place.mkdir(parents=True, exist_ok=True)
        old = {"version": "1.0", "facts": [{"id": "fact_old", "content": content, "category": "context", "confidence": 0.9, "createdAt": LONG_AGO, "source": "chat-1"}]}
        (place / "memory.json").write_text(json.dumps(old), encoding="utf-8")
    assert memory_files.move(pool, config) == (1, 0)
    assert texts(process()) == [TRAM] and texts(process(), BAKER) == [RYE] and left(config) == []


def test_the_main_chats_first_folder_is_moved_unless_an_agent_has_that_name(config, files, pool, process):
    keep(files, TRAM, agent="lead-agent")
    keep(files, PLUM, agent="lead-agent", user=BEN)
    metadata = folder(config) / "agents" / "lead-agent" / ".metadata"
    for path in metadata.glob("*") if metadata.is_dir() else ():
        path.unlink()
    metadata.rmdir() if metadata.is_dir() else None
    (folder(config, BEN) / "agents" / "lead-agent" / "config.yaml").write_text("name: lead-agent\n", encoding="utf-8")
    assert memory_files.move(pool, config) == (2, 0)
    assert texts(process()) == [TRAM] and left(config) == []
    assert texts(process(), user_id=BEN) == [] and texts(process(), "lead-agent", BEN) == [PLUM]
    assert left(config, BEN) == ["agents/lead-agent/config.yaml"]


def test_what_an_agent_of_that_name_could_not_give_up_is_not_the_main_chats_to_remove(config, files, pool, process):
    keep(files, TRAM)
    path = spoil(config, keep(files, RYE, agent="lead-agent"), agent="lead-agent")
    (folder(config) / "agents" / "lead-agent" / "config.yaml").write_text("name: lead-agent\n", encoding="utf-8")
    assert memory_files.move(pool, config) == (1, 1)
    memory = process()
    memory.clear_memory(user_id=ANN, agent_name=DEFAULT_AGENT_BUCKET)
    assert path.is_file() and texts(memory) == []


def test_an_unreadable_first_folder_of_the_main_chat_goes_when_the_person_clears_it(config, files, pool, process):
    keep(files, TRAM, agent="lead-agent")
    (folder(config) / "agents" / "lead-agent" / "extra.json").write_text("{}", encoding="utf-8")
    assert memory_files.move(pool, config) == (0, 1) and len(left(config)) > 1
    process().clear_memory(user_id=ANN)
    assert left(config) == ["agents/lead-agent/extra.json"]


def test_a_person_whose_id_cannot_name_a_folder_is_known_by_their_items(config, files, pool, db, process):
    person = "cleo@example.com"
    with db.sf.begin() as session:
        session.add(UserRow(id=person, email=person))
    keep(files, TRAM, user=person)
    index = folder(config).parent.parent / ".retrieval"
    index.mkdir(exist_ok=True)
    with closing(sqlite3.connect(index / INDEX_FILENAME)) as connection, connection:
        connection.execute("CREATE TABLE memory_fts (scope_user TEXT)")
        connection.executemany("INSERT INTO memory_fts VALUES (?)", [(json.dumps(person),), (json.dumps(BEN),)])
    assert memory_files.move(pool, config) == (1, 0)
    assert texts(process(), user_id=person) == [TRAM]
    with closing(sqlite3.connect(index / INDEX_FILENAME)) as connection:
        assert connection.execute("SELECT scope_user FROM memory_fts").fetchall() == [(json.dumps(BEN),)]


def test_a_copy_under_another_name_is_left_alone(config, files, pool):
    keep(files, TRAM)
    backup = folder(config).rename(folder(config).with_name("ann.backup"))
    [fact] = backup.glob("agents/*/facts/**/*.md")
    assert memory_files.move(pool, config) == (0, 0)
    assert fact.is_file()


@pytest.mark.parametrize("part", ["users", "users/ann", "users/ann/agents", "users/ann/agents/baker", "users/ann/agents/baker/facts", "users/ann/agents/lead-agent"])
@pytest.mark.parametrize("operation", ["move", "clear", "clear-all"])
def test_a_link_to_another_folder_never_gives_up_its_facts(tmp_path, config, files, pool, part, operation):
    agent = "lead-agent" if part.endswith("lead-agent") else BAKER
    keep(files, RYE, agent=agent)
    link = tmp_path / "files" / part
    elsewhere = link.rename(tmp_path / "elsewhere")
    link.symlink_to(elsewhere, target_is_directory=True)
    [fact] = elsewhere.glob("**/*.md")
    before = fact.read_bytes()
    if operation == "move":
        assert memory_files.move(pool, config) == (0, 0)
    else:
        memory_files.remove(config, ANN, agent if operation == "clear" else None)
    assert fact.read_bytes() == before


def test_a_link_does_not_keep_the_persons_own_files_on_clear(config, files):
    keep(files, TRAM)
    keep(files, PLUM, agent=BAKER, user=BEN)
    link = folder(config) / "agents" / BAKER
    link.symlink_to(folder(config, BEN) / "agents" / BAKER, target_is_directory=True)
    before = left(config, BEN)
    memory_files.remove(config, ANN)
    assert left(config) == [] and left(config, BEN) == before


@pytest.mark.parametrize("part", ["agents", "agents/__default__"])
def test_the_persons_own_manifest_is_cleared_even_with_a_linked_bucket(config, files, part):
    keep(files, PLUM, user=BEN)
    link = folder(config) / part
    link.parent.mkdir(parents=True)
    link.symlink_to(folder(config, BEN) / part, target_is_directory=True)
    manifest = memory_file_path(config, user_id=ANN)
    manifest.write_text("{}", encoding="utf-8")
    before = left(config, BEN)
    memory_files.remove(config, ANN)
    assert not manifest.exists() and left(config, BEN) == before


@pytest.mark.parametrize("part", ["manifest", "fact", "shard", "marks"])
def test_the_move_does_not_read_a_linked_file(tmp_path, config, files, pool, part):
    fact = keep(files, TRAM)
    files.set_extraction_watermark("chat-1", ["message", "1"], **MAIN)
    manifest = memory_file_path(config, user_id=ANN)
    path = fact_file_path(manifest, fact, agent_name=DEFAULT_AGENT_BUCKET)
    link = {"manifest": manifest, "fact": path, "shard": path.parent, "marks": agent_watermark_path(manifest, DEFAULT_AGENT_BUCKET)}[part]
    elsewhere = link.rename(tmp_path / "elsewhere")
    link.symlink_to(elsewhere, target_is_directory=elsewhere.is_dir())
    assert memory_files.move(pool, config) == (0, 0)
    assert link.is_symlink() and elsewhere.exists()


def test_nothing_that_is_no_persons_is_touched(config, pool, process):
    (nobodys := memory_file_path(config)).parent.mkdir(parents=True, exist_ok=True)
    nobodys.write_text("{}", encoding="utf-8")
    (other := folder(config) / "notes.txt").parent.mkdir(parents=True, exist_ok=True)
    other.write_text("mine", encoding="utf-8")
    assert memory_files.move(pool, config) == (0, 0)
    assert nobodys.exists() and left(config) == ["notes.txt"]


# --- what is there already --------------------------------------------------------------------


def test_what_the_database_holds_already_is_kept_and_no_text_is_there_twice(config, files, pool, db, process):
    memory = process()
    add(memory, "A pear a day")
    [there] = memory.get_memory(user_id=ANN)["facts"]
    keep(files, " a Pear a day ")
    keep(files, TRAM, id=there["id"])
    assert memory_files.move(pool, config) == (1, 0)
    found = {fact["content"]: fact["id"] for fact in process().get_memory(user_id=ANN)["facts"]}
    assert found["A pear a day"] == there["id"] and set(found) == {"A pear a day", TRAM} and found[TRAM] != there["id"]


def test_a_second_start_does_nothing_and_reads_nothing_again(config, files, pool, process, monkeypatch):
    keep(files, TRAM)
    memory_files.move(pool, config)
    keep(files, RYE)
    monkeypatch.setattr(memory_files, "_read_person", lambda _files, _manifest, agents, _user: pytest.fail("read") if agents else {})
    assert memory_files.move(pool, config) == (0, 0)
    assert texts(process()) == [TRAM] and left(config) == []
    monkeypatch.setattr(pool, "write", lambda *_, **__: pytest.fail("asked"))
    assert memory_files.move(pool, config) == (0, 0)


def test_a_start_that_ended_after_storing_is_finished_by_the_next(config, files, pool, process, monkeypatch):
    keep(files, TRAM)
    with monkeypatch.context() as patched:
        patched.setattr(memory_files, "_remove", lambda *_: (_ for _ in ()).throw(OSError("the disk is gone")))
        with pytest.raises(OSError, match="disk"):
            memory_files.move(pool, config)
    assert left(config) != []
    assert memory_files.move(pool, config) == (0, 0)
    assert texts(process()) == [TRAM] and left(config) == []


def test_a_start_that_ended_while_storing_leaves_the_files_and_no_row(config, files, pool, db, process, monkeypatch):
    keep(files, TRAM)
    keep(files, RYE, agent=BAKER)
    store, calls = memory_files._store, []

    def second_fails(*args, **more):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("ended")
        store(*args, **more)

    with monkeypatch.context() as patched:
        patched.setattr(memory_files, "_store", second_fails)
        with pytest.raises(RuntimeError, match="ended"):
            memory_files.move(pool, config)
    assert clearing(db) is None and texts(process()) == [] and files.load(DEFAULT_AGENT_BUCKET, user_id=ANN)["facts"]
    assert memory_files.move(pool, config) == (1, 0) and texts(process()) == [TRAM] and texts(process(), BAKER) == [RYE]


# --- what cannot be read ----------------------------------------------------------------------


def test_what_cannot_be_read_stays_and_the_log_names_the_file_without_a_word_of_it(config, files, pool, db, process, caplog):
    keep(files, TRAM)
    path = spoil(config, keep(files, RYE, agent=BAKER), agent=BAKER)
    before = path.read_bytes()
    with caplog.at_level(logging.INFO):
        assert memory_files.move(pool, config) == (1, 1)
    memory = process()
    assert texts(memory) == [TRAM] and texts(memory, BAKER) == [] and path.read_bytes() == before
    assert (clearing(db).files, clearing(db, BAKER).files) == ("moved", "kept")
    told = "\n".join(caplog.messages)
    assert ANN in told and str(path) in told and not any(word in told for word in ("Nobody may", RYE, TRAM))

    caplog.clear()
    assert memory_files.move(pool, config) == (0, 0) and not caplog.messages and path.read_bytes() == before
    add(memory, PLUM, agent_name=BAKER)
    assert texts(memory, BAKER) == [PLUM]


def test_an_error_that_quotes_the_file_is_not_logged(config, files, pool, caplog):
    path = spoil(config, keep(files, RYE, agent=BAKER), agent=BAKER)
    path.write_text("---\nid: [Nobody may\n---\nread this\n", encoding="utf-8")
    with pytest.raises(MemoryStorageCorruption, match="Nobody may"):
        files.load(BAKER, user_id=ANN)
    assert memory_files.move(pool, config) == (1, 1)
    assert str(path) in caplog.text and "Nobody may" not in caplog.text


def test_an_unreadable_manifest_keeps_everything_of_that_person_and_of_nobody_else(config, files, pool, process):
    keep(files, TRAM)
    keep(files, RYE, agent=BAKER)
    keep(files, PLUM, user=BEN)
    memory_file_path(config, user_id=ANN).write_text("{", encoding="utf-8")
    there = left(config)
    assert memory_files.move(pool, config) == (1, 2)
    assert left(config) == there and texts(process()) == [] and texts(process(), user_id=BEN) == [PLUM]


@pytest.mark.parametrize("whole", [False, True], ids=["this memory", "everything"])
def test_clearing_takes_the_files_that_could_not_be_moved(config, files, pool, process, whole):
    spoil(config, keep(files, TRAM))
    spoil(config, keep(files, RYE, agent=BAKER), agent=BAKER)
    assert memory_files.move(pool, config) == (0, 2)
    memory = process()
    if whole:
        memory._storage.clear_all(user_id=ANN)
        assert left(config) == []
    else:
        memory.clear_memory(user_id=ANN, agent_name=BAKER)
        assert not agent_facts_directory(memory_file_path(config, user_id=ANN), BAKER).exists() and left(config) != []


# --- how far conversations were learned -------------------------------------------------------


def test_how_far_each_conversation_was_learned_is_taken_along_in_that_order(config, files, pool, db):
    keep(files, TRAM)
    for number in (3, 1, 2):
        files.set_extraction_watermark(f"chat-{number}", ["message", str(number)], agent_name=DEFAULT_AGENT_BUCKET, user_id=ANN)
    before = datetime.now(UTC)
    memory_files.move(pool, config)
    assert marks(db) == [(f"chat-{number}", ["message", str(number)]) for number in (3, 1, 2)]
    assert clearing(db).main_cleared_at is None
    with db.sf() as session:
        assert all(abs(at - before) < timedelta(minutes=1) for at in session.scalars(sa.select(PersonMemoryMarkRow.handed_at)))


@pytest.mark.parametrize("content", ["{", "[]", '{"chat-1": "no list"}'])
def test_if_that_cannot_be_read_every_conversation_counts_as_learned_until_now(config, files, pool, db, process, content):
    keep(files, TRAM)
    path = agent_watermark_path(memory_file_path(config, user_id=ANN), DEFAULT_AGENT_BUCKET)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    earlier = HumanMessage("I sail", additional_kwargs={ACCEPTED_AT_KEY: (datetime.now(UTC) - timedelta(seconds=1)).isoformat()})
    assert memory_files.move(pool, config) == (1, 0)
    memory = process()
    assert texts(memory) == [TRAM] and marks(db) == []
    with learning_from([earlier], None), pytest.raises(MemoryCleared):
        memory._storage.apply_changes({"upserts": [{"content": "Ann sails", "category": "context", "confidence": 0.9}]}, **MAIN)


# --- deleted accounts -------------------------------------------------------------------------


def test_nothing_of_a_deleted_account_is_moved_and_its_files_go(config, files, pool, db):
    keep(files, TRAM)
    spoil(config, keep(files, RYE, agent=BAKER), agent=BAKER)
    release(db)
    assert memory_files.move(pool, config) == (0, 0)
    assert left(config) == [] and clearing(db) is None


def test_an_account_deleted_while_its_files_are_read_gets_no_row(config, files, pool, db, monkeypatch):
    keep(files, TRAM)
    read = memory_files._read_person

    def deleted_meanwhile(*args):
        found = read(*args)
        release(db)
        return found

    monkeypatch.setattr(memory_files, "_read_person", deleted_meanwhile)
    memory_files.move(pool, config)
    with db.sf() as session:
        assert session.scalar(sa.select(sa.func.count()).select_from(MemoryItemRow)) == 0
    assert left(config) == [] and clearing(db) is None


# --- two at once ------------------------------------------------------------------------------


def test_two_starts_at_once_move_each_memory_once(config, files, db, process):
    for user in (ANN, BEN):
        keep(files, TRAM, user=user)
        keep(files, RYE, user=user)
    pools = [MemoryPool(db.engine.url.render_as_string(hide_password=False)) for _ in range(2)]
    done, gate = [], threading.Barrier(2)

    def start(pool):
        gate.wait()
        done.append(memory_files.move(pool, config))

    threads = [threading.Thread(target=start, args=(pool,)) for pool in pools]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    for pool in pools:
        pool.close()
    assert sorted(done) == [(0, 0), (2, 0)]
    assert sorted(texts(process())) == sorted([TRAM, RYE]) == sorted(texts(process(), user_id=BEN))


def test_what_another_start_moved_and_the_person_cleared_since_does_not_come_back(config, files, pool, process, monkeypatch):
    """On PostgreSQL the lock is lost with its connection, while the start goes on."""
    keep(files, TRAM)
    monkeypatch.setattr(memory_files, "_alone", lambda *_: nullcontext())
    read = memory_files._read_person

    def overtaken(*args):
        found = read(*args)
        monkeypatch.setattr(memory_files, "_read_person", read)
        assert memory_files.move(pool, config) == (1, 0)
        process().clear_memory(user_id=ANN)
        return found

    monkeypatch.setattr(memory_files, "_read_person", overtaken)
    memory_files.move(pool, config)
    assert texts(process()) == []


@pytest.mark.parametrize("operation", ["everything", "main", "agent", "delete-agent"])
def test_a_clear_after_the_read_wins_even_when_there_were_no_rows(config, files, pool, db, process, monkeypatch, operation):
    from test_what_a_deletion_leaves_of_a_memory import with_record

    keep(files, TRAM)
    keep(files, RYE, agent=BAKER)
    read = memory_files._read_person

    async def deleted(clearings):
        await clearings.confirm(await clearings.begin(ANN, BAKER, renews=True))

    def cleared(*args):
        found = read(*args)
        if operation == "delete-agent":
            with_record(db, deleted)
        else:
            process().clear_memory(user_id=ANN, agent_name={"everything": None, "main": DEFAULT_AGENT_BUCKET, "agent": BAKER}[operation])
        return found

    monkeypatch.setattr(memory_files, "_read_person", cleared)
    assert memory_files.move(pool, config) == (int(operation != "everything"), 0)
    memory = process()
    assert texts(memory) == ([] if operation in ("everything", "main") else [TRAM])
    assert texts(memory, BAKER) == ([RYE] if operation == "main" else [])
    assert left(config) == []


@pytest.mark.parametrize("target", [None, DEFAULT_AGENT_BUCKET, BAKER])
def test_a_move_between_the_clear_and_file_cleanup_cannot_restore_items(config, files, pool, process, monkeypatch, target):
    keep(files, TRAM)
    keep(files, RYE, agent=BAKER)
    remove = memory_files.remove

    def before_cleanup(*args):
        memory_files.move(pool, config)
        remove(*args)

    monkeypatch.setattr(memory_files, "remove", before_cleanup)
    memory = process()
    memory.clear_memory(user_id=ANN, agent_name=target)
    assert texts(memory) == ([TRAM] if target == BAKER else [])
    assert texts(memory, BAKER) == ([RYE] if target == DEFAULT_AGENT_BUCKET else [])
    assert left(config) == []


@pytest.mark.parametrize("abort", [False, True])
def test_a_second_whole_clear_wins_even_if_the_first_gateways_clock_was_ahead(config, files, pool, db, process, monkeypatch, abort):
    memory = process()
    with db.sf.begin() as session:
        session.add(memory_files.MemoryClearingRow(user_id=ANN, agent_name="", number=1, cleared_at=datetime.now(UTC) + timedelta(minutes=1)))
    keep(files, RYE, agent=BAKER)
    read = memory_files._read_person

    def cleared(*args):
        found = read(*args)
        with pytest.raises(OSError, match="interrupted"):
            memory.clear_memory(user_id=ANN)
        return found

    with monkeypatch.context() as patched:
        patched.setattr(memory_files, "_read_person", cleared)
        patched.setattr(memory_files, "remove", lambda *_: (_ for _ in ()).throw(OSError("interrupted")))
        if abort:
            write = pool.write

            def interrupted(work, **kwargs):
                def rollback(session):
                    work(session)
                    raise RuntimeError("rollback")

                return write(rollback, **kwargs)

            patched.setattr(pool, "write", interrupted)
        with pytest.raises(RuntimeError, match="rollback") if abort else nullcontext():
            memory_files.move(pool, config)
    memory.clear_memory(user_id=ANN, agent_name=DEFAULT_AGENT_BUCKET)
    assert memory_files.move(pool, config) == (0, 0)
    assert memory_files.move(pool, config) == (0, 0)
    assert left(config) == []
    assert texts(memory, BAKER) == []


def test_a_start_does_not_wait_for_ever_for_another(config, files, pool, monkeypatch):
    keep(files, TRAM)
    monkeypatch.setattr(memory_files, "WAIT_SECONDS", 0.3)
    root = folder(config).parent.parent
    with memory_files._alone(pool, root), pytest.raises(MemoryLockTimeout):
        other = MemoryPool(pool.engine.url.render_as_string(hide_password=False))
        try:
            memory_files.move(other, config)
        finally:
            other.close()
    assert left(config) != [] and memory_files.move(pool, config) == (1, 0)


# --- the search index -------------------------------------------------------------------------


def test_the_search_index_forgets_who_was_moved(config, files, pool, monkeypatch):
    asked = []
    monkeypatch.setattr(memory_files, "forget_user", lambda index, user: asked.append((index, user)))
    keep(files, TRAM)
    memory_files.move(pool, config)
    assert [user for _, user in asked] == [ANN]


def test_a_database_that_is_away_moves_and_removes_nothing(config, files, monkeypatch):
    keep(files, TRAM)
    there = left(config)
    away = SimpleNamespace(engine=SimpleNamespace(dialect=SimpleNamespace(name="sqlite")), read=lambda _work: (_ for _ in ()).throw(MemoryUnavailable("away")))
    with pytest.raises(MemoryUnavailable):
        memory_files.move(away, config)
    assert left(config) == there
