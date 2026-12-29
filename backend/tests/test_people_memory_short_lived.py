"""A person's memory in the database: no written summary, and items that are kept for a time only.

What holds for a while only is stored with an end. It runs out, has a small limit of its own
and takes no part in the limit of items. A synth's memory takes none of them.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from test_learning_keeps_what_was_said import new
from test_learning_over_all_memories import model as model
from test_learning_over_all_memories import person, talk
from test_learning_step_sees_numbers import NOW, Step, config, reply, shown_of, stored
from test_memory_item_rows import statements
from test_people_memory_in_rows import ANN, BEN
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template
from test_people_memory_items import base as base
from test_people_memory_items import browser as browser
from test_people_memory_items import page as page
from test_person_reads_all_memories import run

from deerflow.agent_instances.memory import SqlMemoryStorage
from deerflow.agents.memory import reach
from deerflow.agents.memory.backends.deermem.deermem.core import learn
from deerflow.agents.memory.backends.deermem.deermem.core.paths import DEFAULT_AGENT_BUCKET
from deerflow.agents.memory.manager import MemoryConflictError, MemoryReader, PersonMemoryName
from deerflow.persistence import memory_items, memory_learned
from deerflow.persistence.memory_item_fields import REPLY, Origin
from deerflow.persistence.memory_items import MemoryItemRow, of_bot, of_person

BUSY = "Ann is preparing the spring fair"
HOME = "Ann lives in Ghent"


def temporary(text=BUSY, *numbers, **more):
    return new(text, *(numbers or (1,)), durability="temporary", **more)


def learned(base, db, *entries, text="I am busy", at=5, thread="desk", **talking):
    answer = {"newFacts": list(entries)}
    return talk(base, db, [person(text, at)], lambda _shown: answer, thread=thread, **talking)


def rows(db, memory=None):
    """Every row that is there, run out or not."""
    row = MemoryItemRow
    memory = memory or of_person(ANN)
    with db.sf() as session:
        return {found.text: found for found in session.scalars(sa.select(row).where(row.user_id == memory.user_id, row.instance_id == memory.instance_id).order_by(row.n)).all()}


def days_left(row):
    return (row.expires_at - datetime.now(UTC)) / timedelta(days=1)


def run_out(db, *texts):
    with db.sf.begin() as session:
        session.execute(sa.update(MemoryItemRow).where(MemoryItemRow.text.in_(texts)).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))


def texts(memory):
    return sorted(fact["content"] for fact in memory.get_memory(user_id=ANN)["facts"])


# --- learning -------------------------------------------------------------------------------------


@pytest.mark.parametrize(("given", "kept"), [({"expected_valid_days": 7}, 7), ({"expected_valid_days": 400}, 30), ({}, 30), ({"expected_valid_days": "soon"}, 30)])
def test_what_a_person_is_busy_with_is_stored_for_a_time(base, db, model, given, kept):
    learned(base, db, temporary(**given))
    [row] = rows(db).values()
    assert kept - 0.1 < days_left(row) <= kept
    assert "expected_valid_days" not in row.data and "expiresAt" not in row.data
    assert "temporary" in model.shown[-1].system


@pytest.mark.parametrize("label", [{"scope": "thread"}, {"scope": "project"}, {"authority": "transactional"}])
def test_what_holds_for_one_conversation_or_is_an_order_is_still_not_stored(base, db, model, label):
    learned(base, db, temporary(**label))
    assert rows(db) == {}


def test_a_synth_keeps_no_item_for_a_time_and_is_not_asked_for_one():
    shown = shown_of([])
    assert "temporary" not in learn.instruction(shown) and "temporary" in learn.instruction(shown, short_lived=True)
    conversation = learn.number_messages([person("busy")], thread_id="chat", label_senders=True)
    answer = learn.read_answer(json.dumps({"newFacts": [temporary()]}), shown, conversation)
    lesson = learn.lesson_of(answer, shown, conversation, [], config(), metrics={}, now=NOW)
    assert lesson.new == []
    assert learn.lesson_of(answer, shown, conversation, [], config(), metrics={}, now=NOW, short_lived=True).new[0].short


def test_the_step_sees_which_items_end_and_never_reviews_or_merges_them():
    old = datetime(2020, 1, 1, tzinfo=UTC)
    items = [stored(number, made=old, category="knowledge", expiresAt=NOW.isoformat()) for number in range(12)]
    shown = shown_of(items, staleness_review_enabled=True, consolidation_enabled=True)
    assert shown.review == () and shown.groups == {}
    assert '"temporary": true' in learn.facts_text(shown)
    lasting = shown_of([stored(number, made=old, category="knowledge") for number in range(12)], staleness_review_enabled=True, consolidation_enabled=True)
    assert lasting.review and lasting.groups


def test_an_item_that_ends_takes_no_part_in_the_limit_of_the_others_or_in_their_duplicates(process, db, monkeypatch):
    base = process(max_facts=10)
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: base)
    base._updater._llm = Step()
    lasting = {f"Shelf number {number}" for number in range(9)}
    learned(base, db, temporary())
    learned(base, db, *(new(text, 1) for text in sorted(lasting)), at=6, thread="shelves")
    learned(base, db, new("One more shelf", 1), at=7, thread="tenth")
    assert set(rows(db)) == lasting | {BUSY, "One more shelf"}
    learned(base, db, new("The last shelf", 1), at=8, thread="eleventh")
    saved = rows(db)
    assert len(saved) == 11 and saved[BUSY].expires_at is not None and "The last shelf" in saved
    assert sum(row.expires_at is None for row in saved.values()) == 10


def test_short_and_lasting_items_are_not_near_duplicates():
    ending = stored(11, "The warehouse by the harbour closes at six", expiresAt=NOW.isoformat())

    def made(*entries, items, **settings):
        settings = config(max_facts=10, staleness_review_enabled=False, **settings)
        shown = shown_of(items, max_facts=10, staleness_review_enabled=False)
        conversation = learn.number_messages([person("busy")], thread_id="chat", label_senders=True)
        answer = learn.read_answer(json.dumps({"newFacts": list(entries)}), shown, conversation)
        return learn.lesson_of(answer, shown, conversation, items, settings, metrics={}, now=NOW, short_lived=True)

    two = made(temporary("The kiosk on the square sells lemon ice cream"), new("The kiosk on the square sells lemon ice cream now", 1), items=[], fact_dedup_enabled=True).new
    assert [entry.near for entry in two] == [None, None]
    # What lasts is not taken for what ends, however near the texts are.
    [entry] = made(new("The warehouse by the harbour closes at six daily", 1), items=[ending], fact_dedup_enabled=True).new
    assert entry.near is None


def test_a_lasting_item_is_never_made_one_that_ends(base, db, model):
    learned(base, db, new(HOME, 1))
    learned(base, db, temporary(HOME), at=6, thread="second")
    assert rows(db)[HOME].expires_at is None


def test_said_again_as_lasting_it_stays_and_a_reply_changes_nothing(base, db, model):
    learned(base, db, temporary(expected_valid_days=3))
    talk(base, db, [reply("Right, the fair")], lambda _shown: {"newFacts": [new(BUSY, 1)]}, thread="second")
    assert days_left(rows(db)[BUSY]) < 3
    learned(base, db, temporary(expected_valid_days=20), at=6, thread="third")
    assert 19 < days_left(rows(db)[BUSY]) <= 20
    learned(base, db, new(BUSY, 1), at=7, thread="fourth")
    assert rows(db)[BUSY].expires_at is None and len(rows(db)) == 1


@pytest.mark.parametrize("lasting", [True, False])
def test_a_corrected_item_ends_only_if_the_new_text_does(base, db, model, lasting):
    learned(base, db, temporary(expected_valid_days=3))
    entry = new("The fair is in June", 1) if lasting else temporary("The fair is in June", expected_valid_days=9)

    def answer(shown):
        return {"newFacts": [entry], "factsToRemove": [{"id": shown.facts[BUSY], "scope": "user", "reason": "corrected", "from": [1], "replacementFactIndex": 0}]}

    talk(base, db, [person("It is in June", 6)], answer, thread="second")
    [row] = rows(db).values()
    assert row.text == "The fair is in June"
    assert row.expires_at is None if lasting else 8 < days_left(row) <= 9


def test_a_correction_that_holds_for_a_while_leaves_a_lasting_item_lasting(base, db, model):
    learned(base, db, new(HOME, 1))

    def answer(shown):
        return {"newFacts": [temporary("Ann stays in Bruges")], "factsToRemove": [{"id": shown.facts[HOME], "scope": "user", "reason": "corrected", "from": [1], "replacementFactIndex": 0}]}

    talk(base, db, [person("For now it is Bruges", 6)], answer, thread="second")
    [row] = rows(db).values()
    assert row.text == "Ann stays in Bruges" and row.expires_at is None


@pytest.mark.parametrize("lasting", [True, False])
def test_a_person_who_writes_it_otherwise_says_how_long_it_holds(base, db, model, lasting):
    learned(base, db, temporary(expected_valid_days=3))
    text = BUSY.upper()
    entry = new(text, 1) if lasting else temporary(text, expected_valid_days=9)

    def answer(shown):
        return {"newFacts": [entry], "factsToRemove": [{"id": shown.facts[BUSY], "scope": "user", "reason": "corrected", "from": [1], "replacementFactIndex": 0}]}

    talk(base, db, [person("Write it large", 6)], answer, thread="second")
    [row] = rows(db).values()
    assert row.text == text
    assert row.expires_at is None if lasting else 8 < days_left(row) <= 9


@pytest.mark.parametrize("longer", ["the one that goes", "the one that stays"])
def test_two_that_end_merged_into_one_keep_the_later_end(base, db, model, longer):
    learned(base, db, temporary("The fair is in May", expected_valid_days=20 if longer == "the one that goes" else 3))
    learned(base, db, temporary("The fair is in June", expected_valid_days=20 if longer == "the one that stays" else 3), at=6, thread="second")

    def answer(shown):
        entry = temporary("The fair is in June", expected_valid_days=1)
        return {"newFacts": [entry], "factsToRemove": [{"id": shown.facts["The fair is in May"], "scope": "user", "reason": "corrected", "from": [1], "replacementFactIndex": 0}]}

    talk(base, db, [person("It was never May", 7)], answer, thread="third")
    [row] = rows(db).values()
    assert row.text == "The fair is in June" and 19 < days_left(row) <= 20


def test_what_is_finished_goes_without_a_time_of_deletion(base, db, model):
    learned(base, db, temporary())
    talk(base, db, [person("The fair is over", 6)], lambda shown: {"newFacts": [], "factsToRemove": [{"id": shown.facts[BUSY], "scope": "user", "reason": "done", "why": "over", "from": [1]}]}, thread="second")
    assert rows(db) == {}
    with db.sf() as session:
        assert memory_items.deletions_of(session, memory_items.lock(session, of_person(ANN))).deleted_at is None


def test_said_again_for_a_shorter_time_it_keeps_the_later_end(base, db, model):
    learned(base, db, temporary(expected_valid_days=20))
    learned(base, db, temporary(expected_valid_days=3), at=6, thread="second")
    assert 19 < days_left(rows(db)[BUSY]) <= 20


def run_out_now(db, text):
    with db.sf.begin() as session:
        session.execute(sa.update(MemoryItemRow).where(MemoryItemRow.text == text).values(expires_at=datetime.now(UTC)))


def ends_now(session):
    session.execute(sa.update(MemoryItemRow).where(MemoryItemRow.text == BUSY).values(expires_at=datetime.now(UTC)))


@pytest.mark.parametrize("when", ["while the model answers", "inside the save"])
@pytest.mark.parametrize("corrected", [False, True], ids=["said again", "corrected"])
def test_one_that_runs_out_after_it_was_shown_is_still_there_for_the_round(base, db, model, monkeypatch, when, corrected):
    learned(base, db, temporary())
    original_id = rows(db)[BUSY].id
    text = "The fair is in June" if corrected else BUSY

    def run_out_here(session=None):
        if session is None:
            with db.sf.begin() as session:
                ends_now(session)
        else:
            ends_now(session)

    if when == "inside the save":
        take = memory_learned._Save.take

        def taken(save, *args):
            run_out_here(save.session)
            return take(save, *args)

        monkeypatch.setattr(memory_learned._Save, "take", taken)

    def answer(shown):
        if when == "while the model answers":
            run_out_here()
        removed = [{"id": shown.facts[BUSY], "scope": "user", "reason": "corrected", "from": [1], "replacementFactIndex": 0}] if corrected else []
        return {"newFacts": [new(text, 1)], "factsToRemove": removed}

    talk(base, db, [person("It is in June", 6)], answer, thread="second")
    [row] = rows(db).values()
    assert row.text == text and row.expires_at is None
    assert row.id == original_id
    assert [old["text"] for old in row.earlier or []] == ([BUSY] if corrected else [])


def test_what_a_tool_is_asked_to_remember_stays(base, page, db, model):
    learned(base, db, temporary())
    bound = base.read_by(MemoryReader(reads=reach.readable(run(), user_id=ANN, agent_name=None)))
    added = bound.add_item(BUSY, "context", 0.7, user_id=ANN)
    assert added.item["content"] == BUSY and the_item(db).expires_at is None and len(rows(db)) == 1
    with pytest.raises(ValueError, match="Duplicate"):
        bound.add_item(BUSY, "context", 0.7, user_id=ANN)


# --- the two limits -------------------------------------------------------------------------------


def test_a_memory_holds_twenty_items_that_end_and_the_oldest_goes(base, db, model):
    for number in range(20):
        learned(base, db, temporary(f"Errand {number}"), thread=f"t{number}")
    assert len(rows(db)) == 20
    learned(base, db, temporary("Errand 20"), thread="t20")
    assert len(rows(db)) == 20 and "Errand 0" not in rows(db) and "Errand 20" in rows(db)


def test_one_that_ran_out_during_the_round_takes_no_place_from_a_live_one(base, db, model):
    for number in range(20):
        learned(base, db, temporary(f"Errand {number}"), thread=f"t{number}")

    def answer(_shown):
        run_out_now(db, "Errand 5")
        return {"newFacts": [temporary("Errand 20")]}

    talk(base, db, [person("I am busy", 6)], answer, thread="t20")
    assert "Errand 0" in rows(db) and "Errand 20" in rows(db)


def test_a_save_does_not_read_each_temporary_item_separately(base, db, model):
    def reads(thread, at):
        with statements(base._storage._people.pool.engine) as seen:
            learned(base, db, new(thread, 1), thread=thread, at=at)
        return sum(sql.startswith("SELECT") and "memory_items" in sql for sql, _ in seen)

    learned(base, db, temporary())
    first = reads("The desk is oak", 6)
    learned(base, db, *(temporary(f"Errand {i}") for i in range(8)), at=7, thread="errands")
    assert len(rows(db)) == 10
    assert 0 < reads("The lamp is green", 8) <= first


def test_items_that_end_do_not_count_toward_the_limit(process, db, monkeypatch):
    base = process(max_facts=10)
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: base)
    base._updater._llm = Step()
    learned(base, db, *[new(f"Fact number {number}", 1) for number in range(10)])
    learned(base, db, *[temporary(f"Errand {number}") for number in range(5)], at=6, thread="second")
    assert len(rows(db)) == 15
    page = base.read_by(MemoryReader(person=True))
    shown = page.page(limit=50, user_id=ANN)
    assert (shown.total, shown.full, shown.limit) == (15, True, 10)
    # A full memory still takes a short-lived item, and drops nothing lasting for it.
    learned(base, db, temporary("One more errand"), at=7, thread="third")
    assert len(rows(db)) == 16
    exported = page.get_memory(user_id=ANN)
    page.import_memory(exported, user_id=ANN)
    assert len(rows(db)) == 16 and sum(row.expires_at is not None for row in rows(db).values()) == 6


def test_in_a_memory_full_of_typed_items_the_new_lasting_one_is_taken_back(process, db, monkeypatch):
    base = process(max_facts=10)
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: base)
    base._updater._llm = Step()
    page = base.read_by(MemoryReader(person=True))
    for number in range(9):
        page.add_item(f"Typed number {number}", user_id=ANN)

    def filled_meanwhile(_shown):
        page.add_item("Typed number 9", user_id=ANN)
        return {"newFacts": [new("Ann has a dog", 1), temporary()]}

    talk(base, db, [person("I am busy", 5)], filled_meanwhile, thread="desk")
    assert BUSY in rows(db) and "Ann has a dog" not in rows(db) and len(rows(db)) == 11


# --- running out ----------------------------------------------------------------------------------


def test_one_that_has_run_out_is_in_no_read_and_goes_with_the_next_save(base, page, db, model):
    learned(base, db, temporary(), new(HOME, 1))
    run_out(db, BUSY)
    assert texts(page) == texts(base) == [HOME]
    assert BUSY not in base.get_context(ANN, agent_name=DEFAULT_AGENT_BUCKET, query="spring fair")
    shown = page.page(limit=10, user_id=ANN)
    assert (shown.total, [item["content"] for item in shown.items]) == (1, [HOME])
    assert page.page(limit=10, search="spring", user_id=ANN).items == []
    assert base.search("spring fair", user_id=ANN) == []
    assert page.read_item(rows(db)[BUSY].id, user_id=ANN) is None
    with pytest.raises(KeyError):
        page.change_item(rows(db)[BUSY].id, "Still busy", user_id=ANN)
    assert set(rows(db)) == {BUSY, HOME}
    learned(base, db, new("Ann has a dog", 1), at=6, thread="second")
    assert set(rows(db)) == {HOME, "Ann has a dog"}


def test_a_search_leaves_out_what_has_run_out(base, db, model):
    learned(base, db, temporary(), new(HOME, 1))
    names = [PersonMemoryName(ANN)]

    def found():
        return [sorted(fact["content"] for fact in results) for results in (base.search("Ann", 10, user_id=ANN), base.search_memories("Ann", names, 10))]

    assert found() == [sorted([BUSY, HOME])] * 2
    run_out(db, BUSY)
    assert found() == [[HOME]] * 2


def test_a_file_can_bring_the_id_of_one_that_has_run_out(base, page, db, model):
    learned(base, db, temporary())
    item_id = rows(db)[BUSY].id
    run_out(db, BUSY)
    page.import_memory({"facts": [{"id": item_id, "content": HOME}]}, user_id=ANN)
    assert set(rows(db)) == {HOME} and rows(db)[HOME].id == item_id


def test_one_of_another_memory_that_has_run_out_is_in_no_search_and_no_step(base, db, model):
    learned(base, db, temporary(), new(HOME, 1), agent="baker")
    seen = []

    def found():
        bound = base.read_by(MemoryReader(reads=reach.readable(run(), user_id=ANN, agent_name=None)))
        return [fact["content"] for fact in bound.search("spring fair", 10, user_id=ANN)]

    def look(at, thread):
        talk(base, db, [person("What about the spring fair?", at)], lambda shown: seen.append(set(shown.facts)) or {"newFacts": []}, thread=thread)

    look(6, "first")
    assert BUSY in found() and BUSY in seen[-1]
    run_out(db, BUSY)
    assert BUSY not in found()
    look(7, "second")
    assert BUSY not in seen[-1]


def test_clearing_one_memory_removes_what_has_run_out_in_it(base, db, model):
    learned(base, db, temporary(), new(HOME, 1))
    run_out(db, BUSY)
    base.clear_memory(user_id=ANN, agent_name=DEFAULT_AGENT_BUCKET)
    assert rows(db) == {}


def test_its_text_can_be_added_again_once_it_has_run_out(base, page, db, model):
    learned(base, db, temporary())
    run_out(db, BUSY)
    assert page.add_item(BUSY, user_id=ANN).item["content"] == BUSY
    assert [row.expires_at for row in rows(db).values()] == [None]


def test_one_that_has_run_out_in_another_memory_takes_nothing_in(base, page, db, model):
    learned(base, db, temporary(), agent="baker")
    run_out(db, BUSY)
    added = page.add_item(BUSY, user_id=ANN)
    assert added.item["content"] == BUSY and BUSY in texts(page)


def test_a_save_with_nothing_to_learn_removes_what_has_run_out_in_any_memory(base, db, model):
    learned(base, db, temporary())
    learned(base, db, temporary("Errand"), at=6, thread="elsewhere", agent="baker")
    run_out(db, BUSY, "Errand")
    talk(base, db, [person("Good morning", 8)], lambda _shown: {"newFacts": []}, thread="second")
    assert rows(db) == {}


def test_a_synths_rows_are_never_looked_through_for_it(db):
    db.admit("s1")
    with db.sf.begin() as session:
        memory_items.add_item(session, memory_items.lock(session, of_bot("s1")), "The team wants a report", category="context", confidence=0.7, origin=Origin(REPLY, NOW.isoformat()), scope={})
    with db.sf.begin() as session:
        session.execute(sa.update(MemoryItemRow).values(expires_at=datetime.now(UTC) - timedelta(days=1)))
        memory_items.drop_run_out(session, memory_items.lock(session, of_bot("s1")))
        assert session.scalar(sa.select(sa.func.count()).select_from(MemoryItemRow)) == 1


# --- by hand --------------------------------------------------------------------------------------


def the_item(db):
    return next(iter(rows(db).values()))


@pytest.mark.parametrize("change", [{"content": "Ann organises the spring fair"}, {"category": "goal"}, {"confidence": 0.5}])
def test_changed_by_hand_it_lasts(base, page, db, model, change):
    learned(base, db, temporary())
    page.change_item(the_item(db).id, user_id=ANN, **change)
    assert the_item(db).expires_at is None


def test_a_lasting_item_typed_into_one_that_ends_lasts(base, page, db, model):
    learned(base, db, temporary(), new(HOME, 1))
    page.change_item(rows(db)[HOME].id, BUSY, user_id=ANN)
    [row] = rows(db).values()
    assert row.text == BUSY and row.expires_at is None


def test_one_that_ends_typed_into_another_that_ends_lasts(base, page, db, model):
    learned(base, db, temporary(), temporary("Errand"))
    page.change_item(rows(db)["Errand"].id, BUSY, user_id=ANN)
    [row] = rows(db).values()
    assert row.text == BUSY and row.expires_at is None


def test_saved_unchanged_or_changed_by_a_tool_it_still_ends(base, page, db, model):
    learned(base, db, temporary())
    page.change_item(the_item(db).id, BUSY, user_id=ANN)
    assert the_item(db).expires_at is not None
    base.change_item(the_item(db).id, "Ann prepares the fair", user_id=ANN)
    assert the_item(db).expires_at is not None


def test_typed_again_by_hand_it_lasts(base, page, db, model):
    learned(base, db, temporary())
    page.add_item(BUSY, user_id=ANN)
    assert the_item(db).expires_at is None


def test_two_items_become_one_that_lasts_if_either_did(base, page, db, model):
    learned(base, db, temporary(), new(HOME, 1))
    busy = rows(db)[BUSY].id
    with db.sf.begin() as session:
        memory_items.change_item(session, memory_items.lock(session, of_person(ANN)), busy, content=HOME, origin=Origin(REPLY, NOW.isoformat()), scope={})
    assert [(row.text, row.expires_at) for row in rows(db).values()] == [(HOME, None)]


# --- a download and a file ------------------------------------------------------------------------


def test_a_synth_takes_a_file_without_ends():
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    assert [fact["content"] for fact in SqlMemoryStorage._of_file(SqlMemoryStorage, [{"content": HOME, "expiresAt": past}])] == [HOME]


def test_a_download_says_when_an_item_ends_and_an_import_keeps_it(base, page, browser, db, model):
    learned(base, db, temporary(expected_valid_days=5), new(HOME, 1))
    exported = browser.get("/api/memory/export").json()
    ends = {fact["content"]: fact.get("expiresAt") for fact in exported["facts"]}
    assert ends[HOME] is None and datetime.fromisoformat(ends[BUSY]) == rows(db)[BUSY].expires_at
    assert "expiresAt" not in base.get_memory(user_id=ANN)["facts"][0]
    assert browser.post("/api/memory/import", json=exported).status_code == 200
    assert 4 < days_left(rows(db)[BUSY]) <= 5 and rows(db)[HOME].expires_at is None


def test_a_file_can_not_keep_an_item_longer_nor_bring_one_back(base, page, db):
    far, gone = (datetime.now(UTC) + timedelta(days=400)).isoformat(), (datetime.now(UTC) - timedelta(days=1)).isoformat()
    facts = [{"content": "Far ahead", "expiresAt": far}, {"content": "Long over", "expiresAt": gone}, {"content": "Nonsense", "expiresAt": "soon"}]
    facts += [{"content": f"Errand {number}", "expiresAt": far, "createdAt": f"2026-01-{number + 1:02d}T00:00:00Z"} for number in range(22)]
    answer = page.import_memory({"facts": facts}, user_id=ANN)
    kept = rows(db)
    assert "Long over" not in kept and kept["Nonsense"].expires_at is None
    ending = [row for row in kept.values() if row.expires_at is not None]
    assert len(ending) == 20 and max(map(days_left, ending)) <= 30 and "Errand 0" not in kept
    assert answer == page.get_memory(user_id=ANN)


@pytest.mark.parametrize("replace", [False, True])
def test_an_import_cannot_change_a_row_reused_after_expiry(page, db, monkeypatch, replace):
    ends = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    page.import_memory({"facts": [{"id": "errand", "content": BUSY, "expiresAt": ends}]}, user_id=ANN)
    old = rows(db)[BUSY].n
    original = memory_items.plan_import

    def during(*args, **kwargs):
        plan = original(*args, **kwargs)
        run_out(db, BUSY)
        with db.sf.begin() as session, memory_items.as_of(None):
            memory_items.drop_run_out(session, memory_items.lock(session, of_person(ANN)))
        page.add_item(HOME, user_id=BEN)
        if db.dialect == "sqlite":
            assert rows(db, of_person(BEN))[HOME].n == old
        return plan

    monkeypatch.setattr(memory_items, "plan_import", during)
    facts = [{"id": "errand", "content": "A new errand"}] if replace else []
    with pytest.raises(MemoryConflictError):
        page.import_memory({"facts": facts}, user_id=ANN)
    assert list(rows(db, of_person(BEN))) == [HOME]
    assert not rows(db)


def test_an_item_keeps_its_end_when_the_whole_memory_is_saved(base, db, model):
    learned(base, db, temporary())
    document = base.get_memory(user_id=ANN)
    ends = rows(db)[BUSY].expires_at
    document["facts"][0]["expiresAt"] = (datetime.now(UTC) + timedelta(days=900)).isoformat()
    base._storage.save(document, DEFAULT_AGENT_BUCKET, user_id=ANN)
    assert rows(db)[BUSY].expires_at == ends


# --- no written summary ---------------------------------------------------------------------------


SUMMARY = {"shouldUpdate": True, "summary": "Ann runs a bakery", "scope": "user", "authority": "descriptive"}
FILE = {
    "version": "1.0",
    "user": {"workContext": {"summary": "Ann runs a bakery", "updatedAt": ""}, "topOfMind": {"summary": "The fair", "updatedAt": ""}},
    "history": {"recentMonths": {"summary": "She moved", "updatedAt": ""}},
    "facts": [{"id": "fact_1", "content": HOME, "category": "context", "confidence": 0.8}],
}


def assert_no_summary(base, page):
    for memory in (base, page):
        document = memory.get_memory(user_id=ANN)
        assert not any(section.get("summary") for part in ("user", "history") for section in document[part].values())
    context = base.get_context(ANN, agent_name=DEFAULT_AGENT_BUCKET, query="bakery fair")
    assert "bakery" not in context and "The fair" not in context and "She moved" not in context


def test_the_step_writes_no_summary_and_no_run_is_given_one(base, page, db, model):
    answer = {"user": {"workContext": SUMMARY, "topOfMind": SUMMARY}, "history": {"recentMonths": SUMMARY}, "newFacts": [new(HOME, 1)]}
    talk(base, db, [person("I live in Ghent")], lambda _shown: answer)
    assert_no_summary(base, page)
    assert texts(page) == [HOME]


def test_an_older_export_comes_in_without_its_summaries(base, page, browser, db):
    assert browser.post("/api/memory/import", json=FILE).status_code == 200
    assert_no_summary(base, page)
    assert texts(page) == [HOME]


def test_a_file_in_files_keeps_no_end_it_was_given(tmp_path):
    from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem

    files = DeerMem.from_config({"storage_path": str(tmp_path), "retrieval_adapter": "", "host_llm": object()})
    try:
        files.import_memory({"facts": [{"content": HOME, "expiresAt": NOW.isoformat()}]}, user_id=ANN, agent_name=DEFAULT_AGENT_BUCKET)
        [kept] = files.get_memory(user_id=ANN)["facts"]
        assert "expiresAt" not in kept
    finally:
        files.close()
