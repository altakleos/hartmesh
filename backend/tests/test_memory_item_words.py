"""The words of an item stand beside its text: who writes them, when they are made later, and that they go with the text."""

import asyncio
import hashlib
import json
import logging
import random
import threading
from datetime import timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from _storage_spaces_test_support import ALICE
from sqlalchemy import event, insert, select, update
from test_agent_instances import instances as instances
from test_conversation_memory_copy import KILN, LONG_AGO, SHELF, Conversation, items, person_memory, row_of, turn_of
from test_conversation_memory_copy import people as people
from test_conversation_memory_copy import shop as shop
from test_memory_item_rows import BOT, PERSON, WITH, fact, store
from test_memory_item_rows import db as db
from test_memory_item_rows import with_synths as with_synths
from test_person_memory_names import DEFAULT
from test_synth_memory_names import pottery as pottery

from deerflow.agent_instances import memory_search
from deerflow.agents.memory.backends.deermem.deermem.core import relevance
from deerflow.agents.memory.backends.deermem.deermem.core.choose import Item, Room, choose, own_first, search_items
from deerflow.agents.memory.backends.deermem.deermem.core.relevance import cutter, stored_words
from deerflow.agents.memory.manager import InstanceMemoryName, PersonMemoryName, current_memory_execution, memory_execution_scope
from deerflow.persistence import memory_items, memory_uses, memory_words
from deerflow.persistence.memory_item_fields import HAND, Origin
from deerflow.persistence.memory_items import MemoryItemRow, add_item, change_item, clear, lock, make_room

SCOPE = {"of": "test"}
ORIGIN = Origin(HAND, LONG_AGO.isoformat(), by_id="ann")
MEMORIES = pytest.mark.parametrize("memory", [BOT, PERSON, WITH], ids=["synth", "person", "person with a synth"])


@pytest.fixture(autouse=True)
def nothing_was_taken_up():
    memory_words._TAKEN_UP.clear()


def words_of(db):
    return {row["id"]: (row["words"], row["cutter"]) for row in db.rows().values()}


def cut(text):
    return stored_words(text), cutter()


# --- written with the text --------------------------------------------------------------------


@MEMORIES
def test_whoever_writes_a_text_writes_its_words(db, memory):
    with db.sf.begin() as session:
        store(session, memory, fact(1, content="Zoë glazes the BIG pots, the big ones"))
        added = add_item(session, lock(session, memory), KILN, category="context", confidence=0.8, origin=ORIGIN, scope=SCOPE).id
    assert words_of(db) == {"fact_1": ("zoe glazes the big pots ones", cutter()), added: cut(KILN)}

    with db.sf.begin() as session:
        change_item(session, lock(session, memory), added, content=SHELF, origin=ORIGIN, scope=SCOPE)
        store(session, memory, fact(1, content="Mara packs"))
    assert words_of(db) == {"fact_1": cut("Mara packs"), added: cut(SHELF)}


@MEMORIES
def test_a_text_that_stays_is_not_cut_again(db, memory):
    with db.sf.begin() as session:
        store(session, memory, fact(1), fact(2))
        session.execute(update(MemoryItemRow).values(words="as they were"))
    with db.sf.begin() as session:
        store(session, memory, fact(1, confidence=0.3))
        change_item(session, lock(session, memory), "fact_2", category="goal", origin=ORIGIN, scope=SCOPE)
    assert {words for words, _cutter in words_of(db).values()} == {"as they were"}
    assert {row["revision"] for row in db.rows().values()} == {2}


def test_words_go_with_their_text(db):
    with db.sf.begin() as session:
        store(session, BOT, fact(1, content="Plum jam"), fact(2, content="Pear cake"), fact(3, content="Fig tart"), fact(4, content="Quince jelly"))
    with db.sf.begin() as session:
        # Changed, gone into another one, deleted, dropped to make room.
        store(session, BOT, fact(1, content="Rye bread"))
        change_item(session, lock(session, BOT), "fact_2", content="Fig tart", origin=ORIGIN, scope=SCOPE)
        store(session, BOT, delete=["fact_4"])
    left = json.dumps(words_of(db))
    assert not any(word in left for word in ("plum", "jam", "pear", "cake", "quince", "jelly")) and "fig" in left
    with db.sf.begin() as session:
        make_room(session, lock(session, BOT), 1)
    assert len(words_of(db)) == 1
    with db.sf.begin() as session:
        clear(session, lock(session, BOT))
    assert words_of(db) == {}


def test_one_change_cuts_only_so_much_and_a_long_text_keeps_no_other_waiting(db):
    long = "Glaze " * memory_items.CUT_AT_ONCE
    with db.sf.begin() as session:
        store(session, BOT, fact("long", content=long), *(fact(number, content=f"Jar {number} " + "holds fine salt " * 6) for number in range(100)))
    found = words_of(db)
    done = {id_ for id_, (_words, by) in found.items() if by}
    assert "fact_long" not in done and "fact_0" in done and 10 < len(done) < 100
    assert all(pair == ("", "") for id_, pair in found.items() if id_ not in done)


def test_nobody_loads_a_dictionary_to_store_a_text(db, monkeypatch):
    monkeypatch.setattr(relevance, "_jieba_available", True)
    dictionary = SimpleNamespace(cut=lambda text: text.split(" "), dt=SimpleNamespace(initialized=False), __version__="0.42.1")
    monkeypatch.setattr(relevance, "jieba", dictionary, raising=False)
    with db.sf.begin() as session:
        store(session, BOT, fact(1))
    assert words_of(db) == {"fact_1": ("", "")}
    dictionary.dt.initialized = True
    with db.sf.begin() as session:
        store(session, BOT, fact(2))
    assert words_of(db)["fact_2"] == ("the shop has 2 doors", "1 jieba 0.42.1")


def test_the_name_of_the_cutter_has_its_version_and_fits_its_column(monkeypatch):
    assert cutter() in ("1 pairs", f"1 jieba {getattr(getattr(relevance, 'jieba', None), '__version__', '')}")
    monkeypatch.setattr(relevance, "_jieba_available", True)
    monkeypatch.setattr(relevance, "jieba", SimpleNamespace(__version__="0.42.10.post20261229"), raising=False)
    assert cutter().startswith("1 jieba 0.42.10") and len(cutter()) <= MemoryItemRow.cutter.type.length


def test_whoever_changes_how_texts_are_cut_gives_the_cutter_a_new_number(monkeypatch):
    """Words that are stored would no longer be what a message is cut into. Raise ``relevance._CUT`` with these words."""
    monkeypatch.setattr(relevance, "_jieba_available", False)
    assert (relevance._CUT, stored_words("Zoë's CAFÉ-bar, naïve_x Pythonを使う 花园在夏天 замо́к й ё मुझे 100% ﬁn Straße")) == (1, "zoe s cafe bar naive_x python を 使 う 花园 园在 在夏 夏天 замок й ё मुझे 100 fin straße")


# --- made later ---------------------------------------------------------------------------------


def uncut(db, *memories, count=3, by=""):
    with db.sf.begin() as session:
        for memory in memories:
            store(session, memory, *(fact(number) for number in range(count)))
        session.execute(update(MemoryItemRow).values(words="stale", cutter=by))


def store_later(session, memory, **more):
    found = session.execute(memory_items.without_words(memory, cutter())).all()
    return memory_items.store_words(session, {row.n: (row.text, stored_words(row.text)) for row in found}, cutter(), **more)


@pytest.mark.parametrize("by", ["", "1 another"])
def test_words_of_no_cutter_or_another_are_made_for_one_memory_and_nothing_else_changes(db, by):
    uncut(db, BOT, PERSON, by=by)
    before = db.rows()
    with db.sf.begin() as session:
        assert store_later(session, BOT) == 3
        assert store_later(session, BOT) == 0
    for key, row in db.rows().items():
        mine = row["instance_id"] == "s1"
        assert (row["words"], row["cutter"]) == (cut(row["text"]) if mine else ("stale", by))
        assert {**row, "words": "", "cutter": ""} == {**before[key], "words": "", "cutter": ""}


def test_words_of_a_text_that_changed_or_went_meanwhile_are_not_stored(db):
    uncut(db, BOT)
    with db.sf() as session:
        found = session.execute(memory_items.without_words(BOT, cutter())).all()
    with db.sf.begin() as session:
        store(session, BOT, fact(0, content="Another text"), delete=["fact_1"])
        # As the release before writes it: with no words.
        session.execute(update(MemoryItemRow).where(MemoryItemRow.id == "fact_0").values(words="", cutter=""))
    with db.sf.begin() as session:
        assert memory_items.store_words(session, {row.n: (row.text, stored_words(row.text)) for row in found}, cutter()) == 1
    assert words_of(db) == {"fact_0": ("", ""), "fact_2": cut("The shop has 2 doors")}


def test_who_stores_words_waits_for_nobody_who_writes(db):
    if db.dialect == "sqlite":
        pytest.skip("SQLite has one writer")
    uncut(db, BOT)
    with db.sf() as first, db.sf.begin() as second:
        store(first, BOT, fact(1, content="Another text"))
        second.execute(sa.text("SET LOCAL lock_timeout = '2s'"))
        assert store_later(second, BOT) == 2
        first.rollback()


def test_they_are_read_in_parts(db):
    uncut(db, BOT, count=memory_items.WORDS_AT_ONCE + 5)
    with db.sf() as session:
        first = session.execute(memory_items.without_words(BOT, cutter())).all()
        rest = session.execute(memory_items.without_words(BOT, cutter(), after=first[-1].n)).all()
    assert (len(first), len(rest)) == (memory_items.WORDS_AT_ONCE, 5) and first[-1].n < rest[0].n


# --- a synth's runs -------------------------------------------------------------------------------


@MEMORIES
@pytest.mark.parametrize("why", ["a long text", "no dictionary yet"])
def test_words_that_arrive_while_a_text_is_replaced_do_not_stay_with_the_new_one(db, memory, monkeypatch, why):
    with db.sf.begin() as session:
        store(session, memory, fact(1, content=KILN))
        session.execute(update(MemoryItemRow).values(words="", cutter=""))
    if why == "no dictionary yet":
        monkeypatch.setattr(relevance, "cuts_at_once", lambda: False)
    new = SHELF if why == "no dictionary yet" else "clay " * memory_items.CUT_AT_ONCE
    real, stored = memory_items._store_one, []

    def after_the_words_of_the_old_text(*args, **more):
        # On SQLite only one writes at a time, so there they come before or after.
        if db.dialect != "sqlite":
            with db.sf.begin() as other:
                stored.append(store_later(other, memory))
        real(*args, **more)

    monkeypatch.setattr(memory_items, "_store_one", after_the_words_of_the_old_text)
    with db.sf.begin() as session:
        change_item(session, lock(session, memory), "fact_1", content=new, origin=ORIGIN, scope=SCOPE)
    assert stored == ([1] if db.dialect != "sqlite" else [])
    assert words_of(db) == {"fact_1": ("", "")}


async def written_behind():
    async with asyncio.timeout(30):
        while memory_uses.NOTES._writing:
            await asyncio.sleep(0.02)


async def leave_uncut(shop):
    await written_behind()
    async with shop.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).values(words="", cutter=""))
    memory_words._TAKEN_UP.clear()


@pytest.fixture
def cuts(monkeypatch):
    """The texts that are cut, each with the thread that does it."""
    seen = []
    monkeypatch.setattr(relevance, "_cut_folded", lambda text, _cut=relevance._cut_folded: (seen.append((text, threading.current_thread())), _cut(text))[1])
    return seen


@pytest.mark.asyncio
async def test_a_start_cuts_what_has_no_words_and_leaves_the_storing_to_another_thread(shop, monkeypatch, cuts):
    shop = await shop()
    await leave_uncut(shop)
    waiting, statements = [], []
    monkeypatch.setattr(memory_uses.NOTES, "put", waiting.append)

    def noted(_connection, _cursor, statement, *_rest):
        statements.append(statement)

    event.listen(shop.database.sync_engine, "after_cursor_execute", noted)
    try:
        chat = await Conversation(shop).turn("When is the kiln fired?")
        other = await Conversation(shop).turn("When is the kiln fired?")
        await Conversation(shop).turn("When is the kiln fired?")
    finally:
        event.remove(shop.database.sync_engine, "after_cursor_execute", noted)
    assert KILN in chat.copy and chat.copy == other.copy
    assert not any("words=" in statement.replace(" ", "") for statement in statements)
    [store_them] = [write for write in waiting if write.func is memory_words._store]

    await asyncio.to_thread(store_them)
    assert {(row.words, row.cutter) for row in (await items(shop)).values()} == {cut(row.text) for row in (await items(shop)).values()}
    cuts.clear()
    memory_words._TAKEN_UP.clear()
    third = await Conversation(shop).turn("When is the kiln fired?")
    assert third.copy == chat.copy and KILN.lower() not in {text for text, _thread in cuts}
    assert not [write for write in waiting if write.func is memory_words._store][1:]


def test_a_memory_is_taken_up_again_after_a_minute_and_each_by_itself(monkeypatch):
    waiting, now = [], [1000.0]
    monkeypatch.setattr(memory_uses.NOTES, "put", waiting.append)
    monkeypatch.setattr(memory_words, "time", SimpleNamespace(monotonic=lambda: now[0]))
    pool, other = object(), object()
    for database, memory, after, count in ((pool, BOT, 0, 1), (pool, BOT, 59, 1), (pool, PERSON, 0, 2), (other, BOT, 0, 3), (pool, BOT, 2, 4), (pool, BOT, 1, 4)):
        now[0] += after
        memory_words.store_behind(database, memory, None)
        assert len(waiting) == count

    monkeypatch.setattr(memory_words, "_MOST_REMEMBERED", 2)
    memory_words.store_behind(other, PERSON, None)
    assert list(memory_words._TAKEN_UP) == [(id(pool), BOT), (id(other), PERSON)], "no more than that is kept"


@pytest.mark.asyncio
async def test_a_start_cuts_a_text_without_words_once_whoever_writes(shop, monkeypatch, cuts):
    shop = await shop([f"Jar {number} stands in row {number} and holds salt" for number in range(60)], max_injection_tokens=300)
    await leave_uncut(shop)
    monkeypatch.setattr(memory_uses.NOTES, "put", lambda _write: None)
    cuts.clear()
    await Conversation(shop).turn("Which jar has Alicia filled with salt?")
    texts = [text for text, _thread in cuts if text.startswith("jar ")]
    assert len(texts) == len(set(texts)) == 60


def test_a_large_memory_is_known_not_to_fit_without_counting_all_of_it():
    counted = []
    room = Room(max_tokens=300, count=lambda text: (counted.append(text), len(text) // 4)[1])
    now = LONG_AGO + timedelta(days=1)
    items = [Item("m", str(number), f"Jar {number} stands in row {number} and holds salt", "context", 0.5, LONG_AGO) for number in range(400)]
    choice = choose(items, {}, shares=own_first("m", (), 300), room=room, now=now)
    lines = [text for text in counted if text.startswith("- [")]
    assert choice.items and len(lines) == len(set(lines)) < len(choice.items) + 60, "no line a second time"


def test_nobody_waits_for_a_loop_that_has_ended():
    loop = asyncio.new_event_loop()
    try:
        assert memory_words.on_loop(None, loop)(None, write=False) is None
    finally:
        loop.close()


@pytest.mark.asyncio
async def test_what_a_run_waits_for_is_not_the_storing(shop, cuts):
    shop = await shop()
    await leave_uncut(shop)
    chat = await Conversation(shop).turn("When is the kiln fired?")
    assert KILN in chat.copy
    await written_behind()
    assert all(row.cutter == cutter() for row in (await items(shop)).values())
    assert any(thread.name == "memory-uses" for text, thread in cuts if text == KILN.lower())


@pytest.mark.asyncio
async def test_a_memory_cleared_or_changed_while_its_words_are_made_gets_none_of_them_back(shop, monkeypatch):
    shop = await shop([KILN, SHELF])
    await leave_uncut(shop)
    loop, original = asyncio.get_running_loop(), memory_words.stored_words

    async def meanwhile():
        async with shop.sf() as session, session.begin():
            await session.execute(sa.delete(MemoryItemRow).where(MemoryItemRow.id == "f0"))
            await session.execute(update(MemoryItemRow).values(text="Lids are red"))

    def slow(text):
        if text == KILN:
            asyncio.run_coroutine_threadsafe(meanwhile(), loop).result(20)
        return original(text)

    monkeypatch.setattr(memory_words, "stored_words", slow)
    memory_words.store_behind(loop, memory_items.of_bot(shop.synth.id), memory_words.on_loop(shop.sf, loop))
    await written_behind()
    assert {id_: (row.text, row.words, row.cutter) for id_, row in (await items(shop)).items()} == {"f1": ("Lids are red", "", "")}


@pytest.mark.asyncio
async def test_what_goes_wrong_with_the_words_names_no_text_and_stops_nothing(shop, monkeypatch, caplog):
    shop = await shop()
    await leave_uncut(shop)

    def broken(_session, words, *_args):
        raise RuntimeError(str(words))

    monkeypatch.setattr(memory_items, "store_words", broken)
    with caplog.at_level(logging.DEBUG, logger="deerflow"):
        chat = await Conversation(shop).turn("When is the kiln fired?")
        await written_behind()
    assert KILN in chat.copy and "RuntimeError" in caplog.text and "kiln" not in caplog.text.lower()


@pytest.mark.asyncio
async def test_an_import_has_its_words_soon(shop):
    shop = await shop([], max_facts=500)
    storage = await shop.agents.memory_service.bind(actor=ALICE, instance_id=shop.synth.id, management_write=True)
    from deerflow.agents.memory import get_memory_manager

    manager = get_memory_manager().with_storage(storage, synth=True)
    facts = [{"content": f"Jar {number} stands in row {number} and holds coarse grey salt", "category": "context", "confidence": 0.7} for number in range(260)]
    answer = await asyncio.to_thread(manager.import_memory, {"facts": facts}, user_id=ALICE.subject_id, agent_name=storage.scope.agent_name)
    assert "cutter" not in json.dumps(answer)
    await written_behind()
    stored = (await items(shop)).values()
    assert len(stored) == 260 and all((row.words, row.cutter) == cut(row.text) for row in stored)


@pytest.mark.asyncio
@pytest.mark.parametrize("way", ["a start", "a search", "an import"])
async def test_a_persons_items_get_their_missing_words_as_a_synths_do(people, monkeypatch, cuts, way):
    real, on = memory_items.store_words, []
    monkeypatch.setattr(memory_items, "store_words", lambda *args: (on.append(threading.current_thread().name), real(*args))[1])
    shop, _ids = await people([KILN, SHELF], agent_name="helper", retrieval_relevance_enabled=True, max_facts=500)
    await leave_uncut(shop)
    cuts.clear()
    if way == "a start":
        assert KILN in (await turn_of(shop, "When is the kiln fired?", "helper")).copy
    elif way == "a search":
        [found, *_] = await person_memory(shop, "search", "kiln", agent_name="helper")
        assert found["content"] == KILN and not {"words", "cutter", "key"} & set(found)
    else:
        facts = [{"content": f"Jar {number} stands in row {number} and holds coarse grey salt", "category": "context", "confidence": 0.7} for number in range(120)]
        await person_memory(shop, "import_memory", {"facts": facts}, agent_name="helper")
    await written_behind()
    async with shop.sf() as session:
        stored = (await session.scalars(select(MemoryItemRow))).all()
    assert len(stored) == (120 if way == "an import" else 2) and all((row.words, row.cutter) == cut(row.text) for row in stored)
    assert any(thread.name == "memory-uses" for _text, thread in cuts)
    assert on and all(name.startswith("memory-write") for name in on), "in a transaction, as every write"


# --- the lookups ------------------------------------------------------------------------------------


@pytest.mark.parametrize("weight, diversity", [(0.7, 0.0), (0.7, 0.3), (1.0, 0.5), (0.0, 0.3)])
def test_a_search_with_stored_words_finds_what_it_found_before(weight, diversity):
    rng = random.Random(3)
    stock = "kiln glaze shelf order plate oven the is on for clay clays".split()
    facts = [{"id": number, "content": " ".join(rng.choices(stock, k=rng.randint(2, 9))), "confidence": rng.choice([0.4, 0.6, 0.9])} for number in range(120)]
    rows = [SimpleNamespace(key=fact["id"], text=fact["content"], confidence=fact["confidence"], words=stored_words(fact["content"]), cutter=cutter()) for fact in facts]
    for question in ("glaze for the kiln", "clays", "order", "nothing like it"):
        before = relevance.order_facts_for_query(facts, question, relevance_weight=weight, diversity_weight=diversity, idf=relevance.build_idf([relevance.tokenize(fact["content"]) for fact in facts]), limit=8)
        now = search_items(rows, question, relevance_weight=weight, diversity_weight=diversity, limit=8)
        assert [row.key for row in now] == [fact["id"] for fact in before]


async def search(shop, question, **more):
    chat = Conversation(shop)
    runtime, execution = await chat.runtime(ALICE)
    from deerflow.agents.memory import get_memory_manager

    def find():
        with memory_execution_scope(execution):
            assert current_memory_execution() is execution
            manager = shop.agents.memory_service.manager(execution, get_memory_manager())
            return manager.search(question, user_id=ALICE.subject_id, agent_name=execution.definition.config["name"].lower(), **more)

    return await asyncio.to_thread(find)


@pytest.mark.asyncio
async def test_a_search_by_relevance_reads_the_words_and_shows_none(shop, pottery, cuts):
    shop = await shop([KILN, SHELF, "The kiln repair man is called Otto", "Le café ouvre à neuf heures"])
    await pottery.use(DEFAULT, retrieval_relevance_enabled=True, retrieval_relevance_weight=0.7)
    async with shop.sf() as session, session.begin():
        for row in (await session.scalars(select(MemoryItemRow))).all():
            row.words, row.cutter = cut(row.text)
        await session.execute(insert(MemoryItemRow), [row_of(shop.synth, "goal", "Fire the second kiln", category="goal", confidence=0.9)])
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.id == "goal").values(words="fire the second kiln", cutter=cutter()))
    cuts.clear()
    found = await search(shop, "kiln repair", top_k=2)
    assert [fact["content"] for fact in found] == ["The kiln repair man is called Otto", "Fire the second kiln"]
    assert not {"words", "cutter", "key"} & {key for fact in found for key in fact}
    assert {text for text, _thread in cuts} == {"kiln repair"}
    assert [fact["content"] for fact in await search(shop, "cafe", top_k=1)] == ["Le café ouvre à neuf heures"]
    assert [fact["id"] for fact in await search(shop, "kiln", category="goal")] == ["goal"]


@pytest.mark.asyncio
async def test_a_search_cuts_no_text_of_a_synth_in_one_memory_or_several(shop, pottery, cuts):
    shop = await shop([KILN, SHELF, "Otto repairs the kiln, the kiln door and the shelf", "Le café ouvre à neuf heures"])
    async with shop.sf() as session, session.begin():
        for row in (await session.scalars(select(MemoryItemRow))).all():
            row.words, row.cutter = cut(row.text)
    names = [PersonMemoryName(ALICE.subject_id), InstanceMemoryName(shop.synth.id)]
    for question in ("kiln door", "cafe"):
        cuts.clear()
        alone = await search(shop, question)
        several = await memory_search.search_memories(shop.agents, question, names, actor=ALICE)
        assert alone and [fact["content"] for fact in several] == [fact["content"] for fact in alone]
        assert several == [{**fact, "memory": names[1]} for fact in alone]
        assert [text for text, _thread in cuts] == [question] * 2


@pytest.mark.asyncio
async def test_a_search_makes_the_words_that_are_missing(shop, pottery):
    shop = await shop()
    await pottery.use(DEFAULT, retrieval_relevance_enabled=True)
    await leave_uncut(shop)
    assert (await search(shop, "kiln"))[0]["content"] == KILN
    await written_behind()
    assert all(row.cutter == cutter() for row in (await items(shop)).values())


# --- as private as the text ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_no_reader_is_shown_the_words(shop):
    shop = await shop([])
    async with shop.sf() as session, session.begin():
        await session.execute(insert(MemoryItemRow), [row_of(shop.synth, "f0", KILN, words="secretword", cutter=cutter(), used_at=LONG_AGO + timedelta(days=1))])
    storage = await shop.agents.memory_service.bind(actor=ALICE, instance_id=shop.synth.id, management_write=True)
    from deerflow.agents.memory import get_memory_manager

    storage.configure(get_memory_manager()._config)

    def read():
        return [storage.shown(storage.scope.agent_name), storage.load(storage.scope.agent_name), storage.read_item("f0")]

    shown = json.dumps(await asyncio.to_thread(read), default=str)
    assert KILN in shown and "secretword" not in shown and '"cutter"' not in shown
    assert hashlib.sha256(KILN.encode()).hexdigest() not in shown
