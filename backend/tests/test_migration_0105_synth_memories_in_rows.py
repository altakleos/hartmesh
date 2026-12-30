"""Each synth's document becomes rows: every fact as it was, no summary, and what cannot be read is left out."""

import json
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy.orm import Session, load_only
from test_migration_0059_synths import EARLIER, Seed, operator_lines
from test_migration_0059_synths import template as template

from deerflow.persistence import memory_items
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.bootstrap import _get_head_revision

PREVIOUS = "0104_memory_items"
REVISION = "0105_synth_memories_in_rows"
MEMORY, ITEMS = "agent_instance_memory", "memory_items"
SUMMARY = {"summary": "Counts the lemons on Mondays", "updatedAt": "2026-02-01T08:00:00Z"}


def fact(synth, id_, content, **more):
    """One fact as the release before stored it."""
    return {
        "id": id_,
        "schemaVersion": 2,
        "content": content,
        "category": "context",
        "confidence": 0.75,
        "status": "active",
        "scope": {"instanceId": synth},
        "topics": ["stock"],
        "consolidatedFrom": [],
        "source": {"type": "conversation", "threadId": "t-1"},
        "revision": 1,
        "createdAt": "2026-02-01T08:00:00Z",
        **more,
    }


FACTS = [
    fact("helper", "fact_b", "Lemons come on Tuesdays", revision=4, updatedAt="2026-02-03T08:00:00.250000Z", confidence=1.0),
    fact("helper", "fact_a", "Лимоны лежат в подвале\nна полке 3", category="préférence", durability="durable", authority="descriptive"),
    fact("helper", "fact_c", "The crates go back empty", source={"type": "import", "threadId": None}, confirmationCount=3, lastConfirmedAt="2026-02-04T08:00:00Z", odd={"kept": [1, None]}),
]
DOCUMENT = {
    "version": "1.0",
    "revision": 9,
    "lastUpdated": "2026-02-05T08:00:00.500000Z",
    "user": {"workContext": SUMMARY},
    "history": {"recentMonths": SUMMARY},
    "facts": FACTS,
    "_meta": {"usage": {"fact_a": {"accessCount": 7, "accessHeat": 2.5, "lastAccessedAt": "2026-02-10T08:00:00+00:00"}}, "evictions": [{"reason": "capacity"}]},
}


@pytest.fixture(scope="module")
def previous(template):
    database = template.copy()
    seed = Seed(database)
    seed.person("ann")
    seed.add("agent_definition_revisions", revision="brief", owner_id="ann", config={"name": "brief"}, soul="Text")
    for name in ("helper", "keeper", "third"):
        seed.synth(name)
    seed.flush()
    database.upgrade(PREVIOUS)
    seed.add(MEMORY, instance_id="helper", epoch=3, document=DOCUMENT, cleared_at=EARLIER)
    seed.add(MEMORY, instance_id="keeper", epoch=1, document={**DOCUMENT, "revision": 2, "facts": [fact("keeper", "fact_b", "Keys hang by the door")], "_meta": {}})
    seed.flush()
    return database


@pytest.fixture
def before(template, previous):
    return template.copy(previous)


def read(database, synth):
    return database.run(lambda connection: memory_items.read_document(Session(connection), memory_items.of_bot(synth)))


def save(database, connection, synth, document):
    """As a process of the release before does; *document* is an object, or the stored text itself."""
    stored = document if isinstance(document, str) else json.dumps(document)
    value = "CAST(:document AS JSON)" if database.backend == "postgres" else ":document"
    connection.execute(sa.text(f"UPDATE {MEMORY} SET document = {value} WHERE instance_id = :synth"), {"document": stored, "synth": synth})


def put(database, synth, document):
    database.run(lambda connection: save(database, connection, synth, document))


@contextmanager
def until_it_waits(database, worker):
    """Gives a function that returns once *worker* waits in the database for somebody else."""
    begun = {}

    def note(_connection, _cursor, _statement, _parameters, context, _many):
        if threading.current_thread() is worker:
            begun[id(context)] = time.monotonic()

    def forget(_connection, _cursor, _statement, _parameters, context, _many):
        begun.pop(id(context), None)

    # Waiting in line shows in pg_locks; asking again and again leaves nothing there but is said once.
    in_line = sa.text("SELECT count(*) FROM pg_locks AS held JOIN pg_stat_activity USING (pid) WHERE NOT granted AND datname = current_database()")

    def waits():
        if database.backend == "postgres":
            return any(line.endswith("waiting for other database sessions to finish") for line in lines) or database.run(lambda connection: connection.scalar(in_line)) > 0
        return any(time.monotonic() - since > 0.5 for since in list(begun.values()))

    def wait():
        end = time.monotonic() + 20
        while not waits():
            assert time.monotonic() < end and worker.is_alive(), "it did not wait"
            time.sleep(0.02)

    listeners = [("before_cursor_execute", note), ("after_cursor_execute", forget)]
    for listener in listeners:
        sa.event.listen(sa.Engine, *listener)
    try:
        with operator_lines() as lines:
            yield wait
    finally:
        for listener in listeners:
            sa.event.remove(sa.Engine, *listener)


def moment(text):
    return datetime.fromisoformat(text).astimezone(UTC)


def aware(value):
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def test_every_fact_reads_as_it_did_and_the_summaries_are_gone(before):
    others = before.contents()
    with operator_lines() as lines:
        before.upgrade(REVISION)
    assert read(before, "helper")["facts"] == FACTS, "each one word for word, in its order"
    assert [item["content"] for item in read(before, "keeper")["facts"]] == ["Keys hang by the door"]
    shown = read(before, "helper")
    assert (shown["revision"], shown["lastUpdated"]) == (9, DOCUMENT["lastUpdated"])
    after = before.contents()
    assert "Counts the lemons" not in repr(after)
    [kept] = [row for row in before.rows(MEMORY) if row["instance_id"] == "helper"]
    assert "document" not in kept and kept["epoch"] == 3 and aware(kept["cleared_at"]) == EARLIER
    assert {table: rows for table, rows in after.items() if table not in (MEMORY, ITEMS, "alembic_version")} == {table: rows for table, rows in others.items() if table not in (MEMORY, ITEMS, "alembic_version")}
    assert [line for line in lines if "facts" in line] == ["Moved 4 facts of 2 synths into rows"]


def test_the_times_and_the_words_for_equal_texts_are_what_the_storage_would_write(before):
    ahead = (datetime.now(UTC) + timedelta(days=400)).isoformat()
    late = fact("third", "late", "Straße  A", createdAt=ahead)
    unknown = fact("third", "unknown", "No time at all", createdAt="yesterday", byHand=True)
    before.write(f"INSERT INTO {MEMORY} (instance_id, epoch, document) VALUES ('third', 1, '{{}}')")
    put(before, "third", {**DOCUMENT, "revision": 2**40, "facts": [late, unknown], "_meta": {"usage": {"late": {"lastAccessedAt": 5}, "unknown": "x"}}})
    start = datetime.now(UTC)
    before.upgrade(REVISION)
    rows = {(row["instance_id"], row["id"]): row for row in before.rows(ITEMS)}
    of = {id_: rows["helper", id_] for id_ in ("fact_a", "fact_b", "fact_c")}
    assert {id_: aware(row["made_at"]) for id_, row in of.items()} == dict.fromkeys(of, moment("2026-02-01T08:00:00+00:00"))
    assert {id_: aware(row["used_at"]) for id_, row in of.items()} == {
        "fact_a": moment("2026-02-10T08:00:00+00:00"),  # a search found it
        "fact_b": moment("2026-02-03T08:00:00.250000+00:00"),  # its last change
        "fact_c": moment("2026-02-01T08:00:00+00:00"),
    }
    assert start <= aware(rows["third", "late"]["made_at"]) <= datetime.now(UTC), "none lies ahead"
    assert aware(rows["third", "unknown"]["made_at"]) == moment(DOCUMENT["lastUpdated"].replace("Z", "+00:00"))
    assert {key: row["same"] for key, row in rows.items()} == {key: memory_items.same_text(row["text"]) for key, row in rows.items()}
    assert (read(before, "third")["revision"], read(before, "helper")["revision"]) == (0, DOCUMENT["revision"])
    # A field of that name meant nothing, so it marks nothing.
    assert not any(row["by_hand"] for row in rows.values()) and "byHand" not in json.dumps(read(before, "third"))


def test_a_fact_does_not_say_itself_where_it_comes_from(before):
    """The release before kept such fields of an imported fact, and they meant nothing."""
    said = {"origin": {"kind": "person", "at": "2026-02-01T08:00:00Z"}, "origins": [7], "earlier": "Odd", "heldSince": {"a": 1}, "byHand": True}
    put(before, "helper", {**DOCUMENT, "facts": [fact("helper", "told", "Lemons are round", shelf="top", **said)]})
    before.upgrade(REVISION)
    [row] = [row for row in before.rows(ITEMS) if row["instance_id"] == "helper"]
    assert not said.keys() & row["data"].keys() and not row["by_hand"] and row["data"]["shelf"] == "top"
    assert read(before, "helper")["facts"] == [fact("helper", "told", "Lemons are round", shelf="top")]


UNREADABLE = ["[]", "7", "null", "{}", '{"facts": {"fact_b": 1}}', '{"facts": null}']


@pytest.mark.parametrize("stored", [*UNREADABLE, "{broken", "\x01\x02", '{"facts": ' + "[" * 100_000])
def test_a_document_that_cannot_be_read_is_left_out_and_the_start_goes_on(before, stored):
    if before.backend == "postgres" and stored not in UNREADABLE:
        pytest.skip("PostgreSQL stores nothing that is no JSON")
    put(before, "helper", stored)
    with operator_lines() as lines:
        before.upgrade(REVISION)
    assert before.version() == [(REVISION,)]
    assert (read(before, "helper")["facts"], read(before, "helper")["revision"]) == ([], 0)
    assert len(read(before, "keeper")["facts"]) == 1
    assert [line for line in lines if "helper" in line] == ["The memory of synth helper could not be read and was left out"]


def test_a_fact_that_cannot_be_read_is_left_out_and_the_others_stay(before):
    secret = "Lemon price list"
    bad = [
        "no object",
        {"id": "x"},
        fact("helper", "no/id", secret),
        fact("helper", "", secret),
        fact("helper", "i" * 256, secret),
        fact("helper", 7, secret),
        fact("another", "of_another", secret),
        fact("helper", "empty", " \n"),
        fact("helper", "no_text", None),
        fact("helper", "long", secret + "x" * 65536),
        fact("helper", "no_number", secret, revision=0),
        fact("helper", "big_number", secret, revision=2**31),
        fact("helper", "true", secret, revision=True),
        fact("helper", "sure", secret, confidence="very"),
        fact("helper", "as_text", secret, confidence="0.5"),
        fact("helper", "as_a_word", secret, confidence=True),
        fact("helper", "no_category", secret, category=None),
        fact("helper", "half", secret + "\ud800"),
        fact("helper", "half_category", secret, category="\ud800"),
        fact("helper", "fact_a", "A second one of the same id"),
    ]
    put(before, "helper", {**DOCUMENT, "facts": [*FACTS, *bad, fact("helper", "with_nul", "Lemons\0 are round")]})
    with operator_lines() as lines:
        before.upgrade(REVISION)
    assert [item["content"] for item in read(before, "helper")["facts"]] == [*(item["content"] for item in FACTS), "Lemons are round"]
    assert [line for line in lines if "helper" in line] == [f"{len(bad)} of the {len(FACTS) + len(bad) + 1} facts of synth helper could not be read and were left out"]
    assert secret not in repr(lines) and secret not in repr(before.rows(ITEMS))


def test_a_second_run_changes_nothing(before):
    before.upgrade(REVISION)
    after = before.contents()
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert before.contents() == after


def test_two_starts_at_once_move_each_fact_once(before):
    source = """
import asyncio, sys
from sqlalchemy.ext.asyncio import create_async_engine
from deerflow.persistence.bootstrap import bootstrap_schema
asyncio.run(bootstrap_schema(create_async_engine(sys.argv[1]), backend=sys.argv[2]))
"""
    url = before.url if isinstance(before.url, str) else before.url.render_as_string(hide_password=False)
    starts = [subprocess.Popen([sys.executable, "-c", source, url, before.backend], stderr=subprocess.PIPE, text=True) for _ in range(2)]
    try:
        for start in starts:
            _out, said = start.communicate(timeout=90)
            assert start.returncode == 0, said
    finally:
        for start in starts:
            start.kill()
    assert before.version() == [(_get_head_revision(),)]
    assert read(before, "helper")["facts"] == FACTS and len(before.rows(ITEMS)) == 4


def test_a_save_of_the_release_before_is_moved_or_fails_and_is_never_lost_unseen(before):
    """It is under way when the upgrade begins, and another comes after it."""
    changed = {**DOCUMENT, "revision": 10, "facts": [*FACTS, fact("helper", "fact_d", "Saved at the last moment")]}
    saving, go_on = threading.Event(), threading.Event()

    def work(connection):
        if before.backend == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        save(before, connection, "helper", changed)
        saving.set()
        assert go_on.wait(20)

    other = threading.Thread(target=before.run, args=(work,))
    upgrade = threading.Thread(target=before.upgrade, args=(REVISION,))
    other.start()
    try:
        assert saving.wait(20)
        with until_it_waits(before, upgrade) as waiting:
            upgrade.start()
            waiting()
    finally:
        go_on.set()
        other.join(20)
        upgrade.join(20)
    assert [item["id"] for item in read(before, "helper")["facts"]] == ["fact_b", "fact_a", "fact_c", "fact_d"]
    with pytest.raises(sa.exc.DBAPIError, match="document"):
        put(before, "helper", DOCUMENT)
    assert len(read(before, "helper")["facts"]) == 4


def test_going_back_is_refused_while_a_synths_fact_is_stored(before):
    before.upgrade(REVISION)
    contents = before.contents()
    with pytest.raises(RuntimeError, match="restore the copy made before the upgrade"):
        before.downgrade(PREVIOUS)
    assert (before.version(), before.contents()) == ([(REVISION,)], contents)


def test_going_back_waits_for_a_fact_that_is_being_stored_and_is_refused(before):
    before.upgrade(REVISION)
    before.write(f"DELETE FROM {ITEMS}")
    storing, go_on, refused = threading.Event(), threading.Event(), []

    def store(connection):
        with Session(connection) as session:
            # Take the same locks as a synth writer, reading only columns present at 0105.
            memory_items._hold_writer(session)
            row = session.scalars(sa.select(AgentMemoryRow).where(AgentMemoryRow.instance_id == "helper").options(load_only(AgentMemoryRow.revision, AgentMemoryRow.changed_at)).with_for_update()).one()
            held = memory_items.Held(memory_items.of_bot("helper"), row)
            memory_items.apply_changes(session, held, {"upserts": [{"id": "late", "content": "Saved at the last moment"}]}, scope={"instanceId": "helper"}, expected_revision=9)
            storing.set()
            assert go_on.wait(20)
            session.commit()

    def go_back():
        try:
            before.downgrade(PREVIOUS)
        except RuntimeError as error:
            refused.append(error)

    other, back = threading.Thread(target=before.run, args=(store,)), threading.Thread(target=go_back)
    other.start()
    try:
        assert storing.wait(20)
        with until_it_waits(before, back) as waiting:
            back.start()
            waiting()
    finally:
        go_on.set()
        other.join(20)
        back.join(20)
    assert len(refused) == 1 and before.version() == [(REVISION,)]
    assert [item["id"] for item in read(before, "helper")["facts"]] == ["late"]


def test_going_back_with_empty_memories_gives_the_release_before_what_it_reads(before):
    from deerflow.agents.memory.backends.deermem.deermem.core.storage import create_empty_memory

    columns = "SELECT * FROM " + MEMORY
    names = before.run(lambda connection: sorted(connection.execute(sa.text(columns)).keys()))
    before.upgrade(REVISION)
    # What a person has, and what one has with a synth, is no synth's memory.
    before.write(f"UPDATE {ITEMS} SET user_id = 'ann'")
    before.write(f"UPDATE {ITEMS} SET instance_id = '' WHERE instance_id = 'keeper'")
    items = before.rows(ITEMS)
    before.downgrade(PREVIOUS)
    assert before.version() == [(PREVIOUS,)] and before.rows(ITEMS) == items
    rows = before.rows(MEMORY, key="instance_id")
    assert before.run(lambda connection: sorted(connection.execute(sa.text(columns)).keys())) == names
    assert rows["helper"]["document"] == {**create_empty_memory(), "revision": 9, "lastUpdated": DOCUMENT["lastUpdated"]}
    assert (rows["helper"]["epoch"], rows["helper"]["revision"], rows["helper"]["changed_at"]) == (3, 0, None)
    contents = before.contents()
    command.stamp(before.config, REVISION)
    before.downgrade(PREVIOUS)
    assert before.contents() == contents, "a second time changes nothing"
    before.write(f"DELETE FROM {ITEMS}")
    before.upgrade(REVISION)
    assert (read(before, "helper")["facts"], read(before, "helper")["revision"]) == ([], 9)
