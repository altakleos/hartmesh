"""What the start of a conversation reads of a memory: all of it as one value, and of a synth's large one before the locks of the admission."""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB
from sqlalchemy import delete, insert, select, update
from test_agent_instances import instances as instances
from test_memory_item_rows import statements
from test_people_memory_in_rows import ANN
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template
from test_person_memory_names import DEFAULT
from test_synth_memory_names import inactive_humans
from test_synth_memory_names import pottery as pottery

from deerflow.agent_instances import memory as instance_memory
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.agents.memory.backends.deermem.deermem.core.relevance import cutter, stored_words
from deerflow.persistence import memory_items
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.memory_items import MemoryItemRow, of_person, same_text
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.spaces.contract import SpaceDenied
from deerflow.utils.file_io import await_drained

# --- one value ---------------------------------------------------------------------------------

NOON = datetime(2026, 5, 4, 12, tzinfo=UTC)
TEXTS = ('He said "no", twice', "One line\nand\tanother", "C:\\kiln\\new", "Müller & Söhne 🏺", "窑在星期一点火", "'); --", "[1, null]", "a\u2028b", "ПЕЧЬ")


def row(number, text, **more):
    kept = {"category": "context", "confidence": 0.5, "revision": 1, "made_at": NOON, "used_at": NOON - timedelta(minutes=number), "data": {}}
    return {**of_person(ANN)._asdict(), "id": f"f{number}", "text": text, "same": same_text(text), "words": stored_words(text), "cutter": cutter(), **kept, **more}


def store(db, *rows):
    with db.sf.begin() as session:
        session.execute(insert(MemoryItemRow), list(rows))


def test_every_field_arrives_as_it_was_stored(process, db):
    used = [NOON, NOON + timedelta(microseconds=1), NOON + timedelta(milliseconds=120), datetime(2026, 1, 31, 23, 30, tzinfo=UTC)]
    sure = [0.1 + 0.2, 0.0, 1.0, 1 / 3]
    rows = [row(number, text, used_at=used[number % 4], made_at=used[-number % 4], confidence=sure[number % 4], by_hand=number % 2 == 0) for number, text in enumerate(TEXTS)]
    was = {"text": 'It "was"\nold', "at": "2026-01-01T00:00:00+00:00"}
    rows[3] |= {"category": "correction", "data": {"sourceError": 'Say "Miller"'}, "earlier": [was]}
    store(db, *(row | {"earlier": row.get("earlier", [])} for row in rows))
    found = process()._storage.to_choose(user_id=ANN, earlier=True)
    items = {item.id: item for item in found.items}
    assert len(items) == len(rows)
    for expected in rows:
        item = items[expected["id"]]
        assert {name: getattr(item, name) for name in ("text", "category", "by_hand", "used_at", "words", "cutter")} == {name: expected[name] for name in ("text", "category", "by_hand", "used_at", "words", "cutter")}
        assert item.by_hand is expected["by_hand"] and item.made_on == expected["made_at"].date() and item.confidence == pytest.approx(expected["confidence"], abs=1e-15)
    assert [item.avoid for item in found.items if item.avoid] == ['Say "Miller"']
    assert [key for key, old in found.earlier.items() if old] == [("", "f3")]


def test_what_has_run_out_and_what_others_have_is_not_read(db):
    now = datetime.now(UTC)
    store(db, row(1, "Is there"), row(2, "Has run out", expires_at=now - timedelta(seconds=1)), row(3, "Will", expires_at=now + timedelta(days=1)), row(4, "Is Ben's", user_id="ben"))
    with db.sf() as session:
        found = memory_items.listed(session.scalar(memory_items.to_choose(of_person(ANN))))
    assert {item.text for item in found} == {"Is there", "Will"}


@pytest.mark.parametrize("count", [0, 1, 20, 1200])
def test_a_memory_comes_as_one_row_however_large_it_is(process, db, count):
    """Every row that a driver hands over can wait for another thread that computes."""
    memory = process()
    if count:
        store(db, *(row(number, f"Jar number {number} is on the shelf") for number in range(count)))
    with db.sf() as session:
        found = session.execute(memory_items.to_choose(of_person(ANN))).all()
    assert len(found) == 1 and len(json.loads(found[0][0] or "[]")) == count
    with statements(memory._storage._people.pool.engine) as said:
        assert len(memory._storage.to_choose(user_id=ANN).items) == count
    assert len(said) == 2


# --- a synth's memory: read before its admission, without the locks ---------------------------


async def bound_as_large(pottery, monkeypatch, limit=1):
    """The owner's storage, which can also write, reading as a run does: only a run asks how large the memory is."""
    monkeypatch.setattr(memory_items, "LARGE", limit)
    execution = (await pottery.run(BOB)).context[AGENT_EXECUTION_CONTEXT_KEY]
    service = pottery.agents.memory_service
    of_run = await service.bind(actor=BOB, instance_id=pottery.synth.id, execution=execution)
    bound = await service.bind(actor=ALICE, instance_id=pottery.synth.id, management_write=True)
    assert not bound.scope.large
    return pottery.backend().with_storage(instance_memory.SqlMemoryStorage(service, replace(bound.scope, large=of_run.scope.large)))._storage


@pytest_asyncio.fixture
async def synths(pottery, monkeypatch):
    """The storage of a synth's memory with two items, as its owner's use has it."""
    await pottery.use(DEFAULT)
    bound = await pottery.agents.memory_service.bind(actor=ALICE, instance_id=pottery.synth.id, management_write=True)
    storage = pottery.backend().with_storage(bound)._storage
    for text in ("The kiln is lit on Mondays", "Glaze is in the cellar"):
        await asyncio.to_thread(storage.add_item, text, "context", 0.5, agent_name="analyst", user_id="alice")
    return await bound_as_large(pottery, monkeypatch)


def meanwhile(monkeypatch, act):
    """*act* runs after each read for a choice, before anything else is asked."""
    real = instance_memory.InstanceMemory.read_then_admit

    def read_then_admit(service, scope, read):
        async def read_and_act(session, memory):
            found = await read(session, memory)
            await act()
            return found

        return real(service, scope, read_and_act)

    monkeypatch.setattr(instance_memory.InstanceMemory, "read_then_admit", read_then_admit)


def choice_of(storage):
    return asyncio.to_thread(storage.to_choose, agent_name="analyst", user_id="alice")


@pytest.mark.asyncio
async def test_others_use_the_synth_while_its_memory_is_read(synths, monkeypatch):
    added = []

    async def add():
        if not added:
            added.append(None)
            done = asyncio.to_thread(synths.add_item, "Clay comes on Friday", "context", 0.5, agent_name="analyst", user_id="alice")
            added.append(await asyncio.wait_for(done, 20))

    meanwhile(monkeypatch, add)
    found = await choice_of(synths)
    assert len(added) == 2 and {item.text for item in found.items} == {"The kiln is lit on Mondays", "Glaze is in the cellar", "Clay comes on Friday"}


KILN, GLAZE = "The kiln is lit on Mondays", "Glaze is in the cellar"
CHANGES = {
    "removed": (lambda storage, kiln, ask: storage.remove_item(kiln, **ask), {GLAZE}),
    "changed": (lambda storage, kiln, ask: storage.change_item(kiln, "The kiln is broken", None, None, **ask), {"The kiln is broken", GLAZE}),
    "gone into another": (lambda storage, kiln, ask: storage.change_item(kiln, GLAZE, None, None, **ask), {GLAZE}),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("change", CHANGES)
async def test_what_changes_while_it_is_read_is_given_as_it_is_then(synths, monkeypatch, change):
    kiln = next(item.id for item in (await choice_of(synths)).items if item.text == KILN)
    reads, (act, left) = [], CHANGES[change]

    async def once():
        reads.append(None)
        if len(reads) == 1:
            await asyncio.wait_for(asyncio.to_thread(act, synths, kiln, {"agent_name": "analyst", "user_id": "alice"}), 20)

    meanwhile(monkeypatch, once)
    assert {item.text for item in (await choice_of(synths)).items} == left
    # Under the locks nobody changes it any more, so a second time is enough for a memory that is written to all the time.
    assert len(reads) == 2
    assert {item.text for item in (await choice_of(synths)).items} == left and len(reads) == 3


@pytest.mark.asyncio
async def test_what_is_cleared_while_it_is_read_is_not_given(synths, monkeypatch):
    before = (await choice_of(synths)).cleared
    cleared = []

    async def clear():
        if not cleared:
            cleared.append(None)
            await asyncio.wait_for(asyncio.to_thread(synths.clear_all, user_id="alice"), 20)

    meanwhile(monkeypatch, clear)
    found = await choice_of(synths)
    assert cleared and found.items == () and found.cleared != before


@pytest.mark.asyncio
async def test_what_is_read_under_an_earlier_epoch_is_not_given(synths, monkeypatch):
    """Even if whatever raised the epoch left the revision as it was."""
    reads = []

    async def raise_epoch():
        reads.append(None)
        if len(reads) == 1:
            async with synths.service.agents._sf() as session, session.begin():
                await session.execute(update(AgentMemoryRow).values(epoch=AgentMemoryRow.epoch + 1))
                await session.execute(delete(MemoryItemRow))

    meanwhile(monkeypatch, raise_epoch)
    assert (await choice_of(synths)).items == () and len(reads) == 2


async def no_longer_shared(pottery, monkeypatch):
    await pottery.change(sharing="private")


async def paused(pottery, monkeypatch):
    await pottery.change(status="suspended")


async def without_an_account(pottery, monkeypatch):
    inactive_humans(pottery.agents, monkeypatch, inactive=(BOB,))


async def with_a_new_conversation_under_the_same_name(pottery, monkeypatch):
    async with pottery.sf() as session, session.begin():
        await session.execute(update(ThreadMetaRow).values(incarnation="another"))


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["before the read", "after the read"])
@pytest.mark.parametrize("exclude", [no_longer_shared, paused, without_an_account, with_a_new_conversation_under_the_same_name])
async def test_who_is_excluded_beside_the_read_gets_nothing_of_it(synths, pottery, monkeypatch, exclude, when):
    """The run was admitted when it bound the memory. What holds when it gets the items counts, not what held then."""
    runtime = await pottery.run(BOB)
    execution = runtime.context[AGENT_EXECUTION_CONTEXT_KEY]
    bound = await pottery.agents.memory_service.bind(actor=BOB, instance_id=pottery.synth.id, execution=execution)
    storage = pottery.backend().with_storage(bound)._storage
    choice = partial(storage.to_choose, agent_name="analyst", user_id="bob")
    assert len((await asyncio.to_thread(choice)).items) == 2
    done, read = [], []

    async def leave():
        read.append(None)
        if not done:
            done.append(None)
            await exclude(pottery, monkeypatch)

    meanwhile(monkeypatch, leave)
    if when == "before the read":
        done.append(None)
        await exclude(pottery, monkeypatch)
    with pytest.raises((AgentDenied, SpaceDenied)):
        await asyncio.to_thread(choice)
    assert done and read


@pytest.mark.asyncio
async def test_three_large_reads_run_at_a_time(synths, monkeypatch):
    gate = synths.service._reading
    acquire = gate.acquire
    waiting = reading = most = 0
    ready = asyncio.Event()

    # On the host loop each caller is counted once, either queued at the real
    # semaphore or holding its slot after the query. Keep the first reads there
    # until all eight are accounted for, whatever the database's speed.
    def check():
        if waiting + reading == 8:
            ready.set()

    async def enter():
        nonlocal waiting
        if gate.locked():
            waiting += 1
            check()
        return await acquire()

    async def stay():
        nonlocal reading, most
        reading += 1
        most = max(most, reading)
        check()
        try:
            await asyncio.wait_for(ready.wait(), 20)
        finally:
            reading -= 1

    monkeypatch.setattr(gate, "acquire", enter)
    meanwhile(monkeypatch, stay)
    # The default executor on a small runner can have fewer than eight workers.
    read = partial(synths.to_choose, agent_name="analyst", user_id="alice")
    loop = asyncio.get_running_loop()
    with ThreadPoolExecutor(max_workers=8) as workers:
        # Keep the loop running until every worker waiting on it has returned.
        async def all_reads():
            return await asyncio.gather(*(loop.run_in_executor(workers, read) for _ in range(8)), return_exceptions=True)

        found = await await_drained(all_reads(), on_cancel=ready.set)
    for one in found:
        if isinstance(one, BaseException):
            raise one
    assert len(found) == 8 and all(len(one.items) == 2 for one in found)
    assert most == 3


@pytest.mark.asyncio
async def test_only_a_memory_with_more_than_a_thousand_items_is_read_before_the_admission(synths, pottery, monkeypatch):
    """A small one is read at once under the locks, by as many statements as an empty one."""
    assert memory_items.LARGE == 1
    asked = []
    for limit in (1, 2, 1000):
        reads = []
        storage = await bound_as_large(pottery, monkeypatch, limit)
        meanwhile(monkeypatch, lambda reads=reads: asyncio.sleep(0, reads.append(None)))
        with statements(pottery.database.sync_engine) as said:
            assert len((await choice_of(storage)).items) == 2
        asked.append((len(reads), len(said)))
    (before, _), (_, two), _ = asked
    assert [reads for reads, _said in asked] == [before, 0, 0] and before == 1
    await asyncio.to_thread(storage.clear_all, user_id="alice")
    storage = await bound_as_large(pottery, monkeypatch, 1000)
    with statements(pottery.database.sync_engine) as said:
        assert (await choice_of(storage)).items == ()
    assert len(said) == two


def revision_of(storage):
    return storage.service.agents._sf, select(AgentMemoryRow.epoch, AgentMemoryRow.revision).where(AgentMemoryRow.instance_id == storage.scope.instance.id)


@pytest.mark.asyncio
async def test_every_change_of_an_item_moves_what_the_admission_compares(synths):
    ask = {"agent_name": "analyst", "user_id": "alice"}
    kiln, glaze = (item.id for item in sorted((await choice_of(synths)).items, key=lambda item: item.text, reverse=True))
    changes = [
        lambda: synths.add_item("Clay comes on Friday", "context", 0.5, **ask),
        lambda: synths.change_item(kiln, "The kiln is broken", None, None, **ask),
        lambda: synths.change_item(kiln, None, "correction", None, **ask),
        lambda: synths.change_item(kiln, "Glaze is in the cellar", None, None, **ask),
        lambda: synths.remove_item(glaze, **ask),
        lambda: synths.apply_changes({"upserts": [{"id": "new", "content": "The scales are new"}]}, expected_manifest_revision=seen[-1][1], **ask),
        lambda: synths.clear_all(user_id="alice"),
    ]
    sf, asked = revision_of(synths)
    seen = []
    for change in (lambda: None, *changes):
        await asyncio.to_thread(change)
        async with sf() as session:
            seen.append(tuple((await session.execute(asked)).one()))
    assert len(set(seen)) == len(changes) + 1
