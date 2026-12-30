"""A synth's memory as rows: what a change writes, what an import may say, and the notes of uses."""

import asyncio
import json
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from _storage_spaces_test_support import ALICE
from sqlalchemy import event, insert, select, update
from test_agent_instance_memory import backend, setup_memory, stored_memory
from test_agent_instances import create
from test_agent_instances import instances as instances

from app.gateway.routers import agent_instances as routes
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.memory import MAX_EPOCH
from deerflow.agents.memory.manager import MemoryConflictError
from deerflow.persistence import memory_items
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.memory_items import MemoryItemRow, same_text
from deerflow.persistence.memory_uses import UseNotes

MANY = 4900
SCOPE = {"agent_name": "analyst", "user_id": "alice"}
LONG_AGO = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)


class Memory:
    """One synth's memory, and its rows as they are stored."""

    def __init__(self, service, sf, agent, tmp_path):
        self.service, self.sf, self.agent, self.tmp_path = service, sf, agent, tmp_path

    async def storage(self, *, write=True):
        storage = await self.service.bind(actor=ALICE, instance_id=self.agent.id, management_write=write)
        storage.configure(backend(self.tmp_path)._config)
        return storage

    async def manager(self):
        return backend(self.tmp_path).with_storage(await self.storage())

    async def call(self, name, *args, **options):
        return await asyncio.to_thread(getattr(await self.manager(), name), *args, **options, **SCOPE)

    async def row(self):
        async with self.sf() as session:
            return await session.get(AgentMemoryRow, self.agent.id)

    async def items(self):
        async with self.sf() as session:
            rows = await session.scalars(select(MemoryItemRow).where(MemoryItemRow.instance_id == self.agent.id).order_by(MemoryItemRow.n))
            return {row.id: {name: getattr(row, name) for name in MemoryItemRow.__table__.columns.keys()} for row in rows}

    async def set(self, **values):
        async with self.sf() as session, session.begin():
            await session.execute(update(AgentMemoryRow).where(AgentMemoryRow.instance_id == self.agent.id).values(**values))


@pytest.fixture
def memory(instances, tmp_path):
    async def make():
        agents, _authority, _threads, sf, service = await setup_memory(instances)
        agents.memory_service = service
        made = Memory(service, sf, await create(agents), tmp_path)
        await made.storage()
        return made

    return make


async def fill(memory, count):
    text = [f"Shelf {number} holds jar {number}" for number in range(count)]
    rows = [
        {
            "instance_id": memory.agent.id,
            "user_id": "",
            "agent_name": "",
            "id": f"f{number}",
            "text": content,
            "same": same_text(content),
            "category": "context",
            "confidence": 0.5,
            "revision": 1,
            "made_at": LONG_AGO,
            "used_at": LONG_AGO,
            "data": {"createdAt": "2026-01-05T08:00:00Z"},
        }
        for number, content in enumerate(text)
    ]
    async with memory.sf() as session, session.begin():
        await session.execute(insert(MemoryItemRow), rows)


@pytest.mark.asyncio
async def test_a_change_of_one_item_writes_that_row_and_the_memorys_and_no_other(memory):
    memory = await memory()
    await fill(memory, MANY)
    storage, written = await memory.storage(), []

    def noted(_connection, cursor, statement, *_rest):
        verb = statement.split(None, 1)[0].upper()
        if verb in ("INSERT", "UPDATE", "DELETE") and "WHERE 0" not in statement:
            written.append((verb, next(name for name in ("memory_item_vectors", "memory_items", "agent_instance_memory") if name in statement), cursor.rowcount))

    engine = memory.sf.kw["bind"].sync_engine
    before = await memory.items()
    changes = {
        "INSERT": {"upserts": [{"id": "new", "content": "The scales are new"}]},
        "UPDATE": {"upserts": [{**before["f7"]["data"], "id": "f7", "content": "Shelf 7 is empty", "confidence": 0.9}], "upsertRevisions": {"f7": 1}},
        "DELETE": {"deletes": ["f9"], "deleteRevisions": {"f9": 1}},
    }
    for revision, (verb, change) in enumerate(changes.items()):
        written.clear()
        event.listen(engine, "after_cursor_execute", noted)
        try:
            answer = await asyncio.to_thread(storage.apply_changes, change, expected_manifest_revision=revision, **SCOPE)
        finally:
            event.remove(engine, "after_cursor_execute", noted)
        invalidation = [("DELETE", "memory_item_vectors", 0)] if verb == "UPDATE" else []
        assert written == [(verb, "memory_items", 1), *invalidation, ("UPDATE", "agent_instance_memory", 1)]
        # As the storage in files answers: what was applied, and never the whole memory.
        assert (answer["complete"], answer["revision"], len(answer["upsertedFacts"]), answer["deletedFactIds"]) == (False, revision + 1, verb != "DELETE", change.get("deletes", []))
    after = await memory.items()
    assert after.keys() == before.keys() - {"f9"} | {"new"} and after["f7"]["text"] == "Shelf 7 is empty" and after["f7"]["revision"] == 2
    assert all(after[key] == before[key] for key in before.keys() - {"f7", "f9"})


@pytest.mark.asyncio
async def test_two_changes_of_different_items_at_once_are_both_kept(memory):
    memory = await memory()
    await fill(memory, 3)
    first, second = await memory.storage(), await memory.storage()
    changes = [{"upserts": [{"id": f"f{number}", "content": f"Changed {number}"}], "upsertRevisions": {f"f{number}": 1}} for number in (0, 1)]
    # Both have read revision 0.
    await asyncio.gather(*(asyncio.to_thread(storage.apply_changes, change, expected_manifest_revision=0, allow_manifest_rebase=True, **SCOPE) for storage, change in zip((first, second), changes, strict=True)))
    assert [item["text"] for item in (await memory.items()).values()] == ["Changed 0", "Changed 1", "Shelf 2 holds jar 2"]
    assert (await memory.row()).revision == 2


@pytest.mark.asyncio
async def test_only_an_import_says_which_items_a_person_typed(memory):
    memory = await memory()
    await memory.call("import_memory", {"facts": [{"id": "typed", "content": "Closed on Sundays", "byHand": True}, {"id": "learned", "content": "Open on Mondays"}]})

    async def typed():
        return {key for key, item in (await memory.items()).items() if item["by_hand"]}

    assert await typed() == {"typed"}
    storage = await memory.storage()
    document = await asyncio.to_thread(storage.load, "analyst")
    # A whole save that leaves the mark out, or puts it where it was not, changes neither; nor does another text.
    facts = [{**{key: value for key, value in fact.items() if key != "byHand"}, "content": fact["content"] + "!", **({"byHand": True} if fact["id"] == "learned" else {})} for fact in document["facts"]]
    await asyncio.to_thread(storage.save, {"facts": [*facts, {"id": "new", "content": "Lunch is at one", "byHand": True}]}, "analyst")
    items = await memory.items()
    assert await typed() == {"typed"} and items["typed"]["text"] == "Closed on Sundays!" and "new" in items
    assert "byHand" not in str([item["data"] for item in items.values()])
    # What is exported can be imported again as it was.
    exported = await memory.call("get_memory")
    await memory.call("import_memory", exported)
    assert await typed() == {"typed"}
    await memory.call("import_memory", {"facts": [{"id": "typed", "content": "Closed on Sundays!"}]})
    assert await typed() == set()


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["changed meanwhile", "one fact is wrong", "no epoch left", "no change allowed"])
async def test_an_import_or_a_clearing_that_is_refused_changes_nothing(memory, why):
    memory = await memory()
    await fill(memory, 3)
    if why == "no epoch left":
        await memory.set(epoch=MAX_EPOCH)
    before = (await memory.items(), vars(await memory.row()).copy())
    storage = await memory.storage(write=why != "no change allowed")
    manager, facts = backend(memory.tmp_path).with_storage(storage), [{"id": "a", "content": "Another memory"}]
    refusals = {"changed meanwhile": MemoryConflictError, "one fact is wrong": ValueError}
    if why == "one fact is wrong":
        facts.append({"id": "b", "content": "x" * 65537})
    elif why == "changed meanwhile":
        read = storage._rows

        def read_before(*args, **scope):
            document, rows = read(*args, **scope)
            return {**document, "revision": document["revision"] + 1}, rows

        storage._rows = read_before
    with pytest.raises(refusals.get(why, AgentDenied)):
        await asyncio.to_thread(manager.import_memory, {"facts": facts}, **SCOPE)
    if why == "no epoch left":
        with pytest.raises(AgentDenied):
            await asyncio.to_thread(manager.clear_memory, **SCOPE)
    after = (await memory.items(), vars(await memory.row()).copy())
    for _items, row in (before, after):
        row.pop("_sa_instance_state")
    assert after == before


@pytest.mark.asyncio
async def test_without_the_agents_name_no_item_is_read_or_changed(memory):
    memory = await memory()
    await fill(memory, 2)
    storage = await memory.storage()
    assert (await asyncio.to_thread(storage.load))["facts"] == []
    for change in ({"upserts": [{"id": "x", "content": "Text"}]}, {"deletes": ["f0"], "deleteRevisions": {"f0": 1}}):
        with pytest.raises(ValueError):
            await asyncio.to_thread(storage.apply_changes, change, expected_manifest_revision=0)
    assert len(await memory.items()) == 2


@pytest.mark.asyncio
async def test_what_was_dropped_is_noted_by_id_and_only_the_last_notes_stay(memory):
    memory = await memory()
    storage = await memory.storage()

    async def drop(*ids, most):
        storage.configure(backend(memory.tmp_path)._config.model_copy(update={"eviction_audit_max_entries": most}))
        decision = SimpleNamespace(evicted=[SimpleNamespace(fact_id=key, category="context", score=1, components={}) for key in ids])
        await asyncio.to_thread(storage.record_capacity_eviction, decision, max_facts=3, **SCOPE)
        return (await memory.row()).dropped

    assert await drop("a", most=0) is None and await drop(most=2) is None
    for key in ("a", "b", "c"):
        kept = await drop(key, most=2)
    assert [(note["limit"], note["ids"]) for note in kept] == [(3, ["b"]), (3, ["c"])]
    assert all(datetime.fromisoformat(note["at"]).tzinfo for note in kept)
    # They speak of the memory that was: an import and a clearing take them along.
    await memory.call("import_memory", {"facts": [{"id": "x", "content": "Another memory"}]})
    assert (await memory.row()).dropped is None
    storage = await memory.storage()
    assert len(await drop("d", most=2)) == 1
    await memory.call("clear_memory")
    assert (await memory.row()).dropped is None


# --- a large memory and the event loop ----------------------------------------------------


@pytest.mark.asyncio
async def test_a_large_change_is_one_change_though_the_loop_gets_it_in_parts(memory, monkeypatch):
    memory = await memory()
    await fill(memory, 450)
    storage, parts, apply = await memory.storage(), [], memory_items.apply_changes

    def noted(session, held, changes, **options):
        parts.append(len(changes["upserts"]) + len(changes["deletes"]))
        return apply(session, held, changes, **options)

    monkeypatch.setattr(memory_items, "apply_changes", noted)
    there = (await asyncio.to_thread(storage.load, "analyst"))["facts"]
    kept = [{**fact, "content": fact["content"] + "!"} for fact in there[:-250]]
    new = [{"id": f"new{number}", "content": f"Hook {number}"} for number in range(210)]
    await asyncio.to_thread(storage.save, {"facts": [*kept, *new]}, "analyst")
    assert parts == [200, 50, 200, 200, 10] and (await memory.row()).revision == 1
    assert [item["text"] for item in (await memory.items()).values()] == [fact["content"] for fact in [*kept, *new]]
    # A part that is refused takes the ones before it back, and one fact cannot be in two.
    before, (row, item) = await memory.items(), ((await memory.row()).revision, {"id": "late", "content": "Text"})
    for wrong in ({"id": "bad", "content": "x" * 65537}, item):
        with pytest.raises(ValueError):
            await asyncio.to_thread(storage.apply_changes, {"upserts": [item, *({"id": f"more{number}", "content": f"Nail {number}"} for number in range(250)), wrong]}, expected_manifest_revision=row, **SCOPE)
        assert await memory.items() == before and (await memory.row()).revision == row


@pytest.mark.asyncio
async def test_items_are_made_and_written_out_beside_the_loop(memory, monkeypatch):
    memory, seen, loop = await memory(), {}, threading.get_ident()
    await fill(memory, 3)
    await memory.set(revision=1)
    for module, name in ((memory_items, "items_of"), (routes, "written_json")):
        monkeypatch.setattr(module, name, lambda *args, name=name, original=getattr(module, name), **options: (seen.setdefault(name, set()).add(threading.get_ident() == loop), original(*args, **options))[1])
    document = await memory.call("get_memory")
    answer = await routes._written_out(document, 201)
    assert (answer.status_code, json.loads(answer.body)) == (201, document) and len(document["facts"]) == 3
    assert seen["items_of"] == seen["written_json"] == {False}


# --- uses ---------------------------------------------------------------------------------


async def used(memory, id_, after, limit=10):
    async with asyncio.timeout(limit):
        while (at := (await memory.items())[id_]["used_at"]) <= after:
            await asyncio.sleep(0.02)
    return at


@pytest.mark.asyncio
async def test_a_use_is_noted_behind_the_reader_and_moves_nothing_else(memory):
    memory = await memory()
    await fill(memory, 3)
    before, storage = await memory.items(), await memory.storage()
    row, at = await memory.row(), datetime.now(UTC)
    await asyncio.to_thread(storage.record_fact_accesses, ["f1", "gone"], accessed_at=at, **SCOPE)
    assert await used(memory, "f1", LONG_AGO) == at
    assert await memory.items() == {**before, "f1": {**before["f1"], "used_at": at}}
    assert ((await memory.row()).revision, (await memory.row()).changed_at) == (row.revision, row.changed_at)
    usage = await asyncio.to_thread(storage.get_fact_usage, **SCOPE)
    assert usage["f1"]["lastAccessedAt"] == at.isoformat() and usage["f0"]["lastAccessedAt"] == LONG_AGO.isoformat()
    later = at + timedelta(minutes=1)
    await asyncio.to_thread(storage.record_fact_accesses, ["f1"], accessed_at=later, **SCOPE)
    assert await used(memory, "f1", at) == later, "a search counts each time"


@pytest.mark.asyncio
async def test_the_reader_does_not_wait_for_a_change_that_holds_the_memory(memory):
    """The change stays open for as long as the reader needs, and the note is written behind it or left out."""
    memory = await memory()
    await fill(memory, 2)
    storage = await memory.storage()
    async with memory.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.id == "f0").values(category="held"))
        await asyncio.wait_for(asyncio.to_thread(storage.record_fact_accesses, ["f1"], **SCOPE), 2)
    assert await used(memory, "f1", LONG_AGO) > LONG_AGO


@pytest.mark.asyncio
async def test_a_use_of_a_memory_that_was_cleared_or_deleted_or_whose_service_ended_is_nothing(memory):
    memory = await memory()
    await fill(memory, 2)
    storage = await memory.storage()
    memory.service._closed = True
    await asyncio.to_thread(memory.service.note_use, storage.scope, {"f0"}, datetime.now(UTC))
    assert (await memory.items())["f0"]["used_at"] == LONG_AGO
    memory.service._closed = False
    ended = asyncio.new_event_loop()
    ended.close()
    start = time.monotonic()
    memory.service.note_use(replace(storage.scope, owner_loop=ended), {"f0"}, datetime.now(UTC))
    assert time.monotonic() - start < 5
    await memory.call("clear_memory")
    await asyncio.to_thread(memory.service.note_use, storage.scope, {"f0"}, datetime.now(UTC))
    async with memory.sf() as session, session.begin():
        await session.delete(await session.get(AgentMemoryRow, memory.agent.id))
    await asyncio.to_thread(memory.service.note_use, storage.scope, {"f0"}, datetime.now(UTC))
    assert await memory.items() == {} and await memory.row() is None
    assert (await stored_memory(memory.sf, memory.agent.id))["facts"] == []


def test_notes_are_written_one_by_one_and_a_failure_loses_only_its_own(caplog):
    notes, written, done = UseNotes(), [], threading.Event()

    def failing():
        raise RuntimeError("Shelf 7 holds jar 7")

    notes.put(lambda: written.append(threading.current_thread()))
    notes.put(failing)
    notes.put(lambda: (written.append(threading.current_thread()), done.set()))
    assert done.wait(5) and len(written) == 2 and all(thread.daemon and thread is not threading.current_thread() for thread in written)
    assert [record.getMessage() for record in caplog.records] == ["A use of a memory was not noted (RuntimeError)"]
    # Its thread has ended or will; a later note is written all the same.
    done.clear()
    notes.put(done.set)
    assert done.wait(5)


def test_a_writer_that_hangs_holds_up_nobody_and_the_oldest_notes_go(caplog):
    notes, begun, release, written = UseNotes(most=3), threading.Event(), threading.Event(), []
    notes.put(lambda: (begun.set(), release.wait(10)))
    assert begun.wait(5)
    start = time.monotonic()
    for number in range(1000):
        notes.put(lambda number=number: written.append(number))
    assert time.monotonic() - start < 2
    last = threading.Event()
    notes.put(last.set)
    release.set()
    assert last.wait(5) and written == [998, 999]
