"""What learning from a conversation with one of a person's agents may do in all their memories.

The rules are those of ``test_learning_keeps_what_was_said.py``, whose table goes through here
too, with the item in another memory than the one the conversation teaches.
"""

import json
import threading
from datetime import datetime, timedelta

import pytest
import sqlalchemy as sa
from langchain_core.messages import AIMessage, HumanMessage
from test_learning_keeps_what_was_said import CASES, LONG_BEFORE, REMOVAL, merge, new, pier
from test_learning_step_sees_numbers import NEW_PIER, NOW, OLD_PIER, Step, minute, reply, said
from test_memory_item_rows import statements
from test_people_memory_in_rows import ANN, BEN, WAIT, clearing
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template
from test_people_memory_items import base as base
from test_people_memory_items import browser as browser
from test_person_reads_all_memories import BAKER, GARDENER, HEDGE, RYE, SPARE, TRAM, everything, there
from test_what_a_deletion_leaves_of_a_memory import delete_agent

from deerflow.agents.memory.backends.deermem.deermem.core import learn
from deerflow.agents.memory.backends.deermem.deermem.core.paths import DEFAULT_AGENT_BUCKET
from deerflow.persistence import memory_items, memory_learned
from deerflow.persistence.memory_clearings import MemoryClearingPendingRow, MemoryClearingRow
from deerflow.persistence.memory_item_fields import HAND, PERSON, REPLY, Origin
from deerflow.persistence.memory_items import of_bot, of_person, of_person_with
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.utils.messages import SENDER_KIND_HOST, SENDER_KIND_STRANGER, SENDER_KIND_UNKNOWN

STEAM = "Rye bread wants steam"


@pytest.fixture
def model(base):
    base._updater._llm = Step()
    return base._updater._llm


def talk(base, db, messages, answer, *, agent=None, thread="desk", began=NOW - timedelta(days=1), began_as=None, user_id=ANN):
    """A conversation of the person with *agent* that began then, learned from; what the model was shown."""
    failed = []

    def tried(shown):
        try:
            return answer(shown)
        except BaseException as error:
            failed.append(error)
            raise

    with db.sf.begin() as session:
        session.merge(ThreadMetaRow(thread_id=thread, user_id=user_id, created_at=began, began_as=began_as))
    model = base._updater._llm
    model.answer = tried
    stored = base._updater.update_memory(list(messages), thread_id=thread, agent_name=agent or DEFAULT_AGENT_BUCKET, user_id=user_id)
    if failed:
        raise failed[0]
    return stored


def whole(db, memory):
    with db.sf() as session:
        return memory_items.read_items(session, memory, whole=True)


def write(db, memory, operation, *args, **more):
    with db.sf.begin() as session:
        return operation(session, memory_items.lock(session, memory), *args, **more).id


def person(text, at=5, **more):
    return said(text, ANN, at=at, id="m1", **more)


def instead(old, text, *numbers):
    return lambda shown: {"newFacts": [new(text, *numbers)], "factsToRemove": [{"id": shown.facts[old], **REMOVAL, "from": list(numbers), "replacementFactIndex": 0}]}


def gone(*texts, why="taken_back"):
    return lambda shown: {"newFacts": [], "factsToRemove": [{"id": shown.facts[text], **REMOVAL, "from": [1], "why": why} for text in texts]}


def put(db, memory, text):
    """An item that a reply taught long ago, so that nothing is held against a change."""
    return write(db, memory, memory_items.add_item, text, category="context", confidence=0.7, origin=Origin(REPLY, LONG_BEFORE.isoformat()), scope={"of": "test"}, learned=True)


@pytest.fixture
def filled(base, db):
    """Ann's three memories, Ben's two, a synth's, and what Ann has with that synth."""
    db.admit("s1")
    memories = [(of_person(ANN), TRAM), (of_person(ANN, BAKER), RYE), (of_person(ANN, GARDENER), HEDGE), (of_person(BEN), SPARE), (of_person(BEN, BAKER), "Ben wants less salt")]
    for memory, text in (*memories, (of_bot("s1"), "The team wants a report"), (of_person_with(ANN, "s1"), "Ann wants the report short")):
        put(db, memory, text)
    return base


# --- the same rules -----------------------------------------------------------------------------------


# What nobody can say who said is learned without the other memories, so it has no item to change there (further down).
@pytest.mark.parametrize(("learns", "case"), [pytest.param(agent, case, id=f"{agent}-{name}") for agent in (None, BAKER, GARDENER) for name, case in CASES.items() if agent == BAKER or name != "somebody unknown says it"])
def test_an_item_of_one_memory_and_a_conversation_with_another(base, db, model, learns, case):
    held_by = of_person(ANN, BAKER)
    item_id = write(db, held_by, memory_items.add_item, OLD_PIER, category="context", confidence=0.8, origin=Origin(PERSON, LONG_BEFORE.isoformat(), message="m0"), scope={"of": "test"}, learned=True)
    write(db, held_by, memory_items.change_item, item_id, content=NEW_PIER, origin=Origin(HAND, NOW.isoformat()), scope={"of": "test"})
    [before] = whole(db, held_by)
    talk(base, db, case.messages, lambda shown: case.answer(pier(shown)), agent=learns)
    # The one time of the last deletion is in the main chat's row, whoever learned of it.
    row = clearing(db)
    assert row.deleted_said_at == case.deleted and (row.deleted_at is None) is (case.deleted is None) and clearing(db, BAKER).deleted_at is None
    assert there(db, of_person(ANN)) == there(db, of_person(ANN, GARDENER)) == []
    if case.says is None:
        assert whole(db, held_by) == []
        return
    [item] = whole(db, held_by)
    assert (item["id"], item["content"], tuple(old["text"] for old in item["earlier"])) == (item_id, case.says, case.before)
    if case.message is None:
        assert item == before
    else:
        assert (item["origin"]["kind"], item["origin"]["at"], item["origin"]["message"], item["heldSince"]) == ("person", minute(5), "m1", minute(5))


# --- what the step is shown ---------------------------------------------------------------------------


def test_the_step_is_shown_all_their_memories_with_the_agents_names_and_nobody_elses(filled, db, model):
    talk(filled, db, [person("Hello"), reply("Hi")], lambda _shown: {"newFacts": []}, agent=BAKER)
    [shown] = model.shown
    assert set(shown.facts) == {TRAM, RYE, HEDGE}
    lines = {text: next(line for line in shown.human.splitlines() if text in line) for text in shown.facts}
    assert '"memory_of": "the main chat"' in lines[TRAM] and f'"memory_of": "{GARDENER}"' in lines[HEDGE] and "memory_of" not in lines[RYE]
    assert '"memory_of"' in shown.system
    for text in (SPARE, "less salt", "The team wants", "report short"):
        assert text not in shown.human + shown.system


def test_a_synth_and_a_person_with_one_memory_are_told_nothing_of_others(base, db, model):
    put(db, of_person(ANN), TRAM)
    talk(base, db, [person("Hello"), reply("Hi")], lambda _shown: {"newFacts": []})
    assert "memory_of" not in model.shown[0].system + model.shown[0].human
    assert learn.instruction(learn.Shown({}, (), {})) == learn.INSTRUCTION


@pytest.mark.parametrize("kind", [SENDER_KIND_UNKNOWN, SENDER_KIND_STRANGER, SENDER_KIND_HOST, None])
def test_what_nobody_can_say_who_wrote_teaches_one_memory_only(filled, db, model, kind):
    all_of_them = kind in (SENDER_KIND_HOST, None)
    message = person("It is so", kind=kind) if kind else HumanMessage(content="It is so", id="m1", additional_kwargs={"accepted_at": minute(5)})
    before = everything(db)
    talk(filled, db, [message, reply(HEDGE)], lambda _shown: {"newFacts": [new(HEDGE, 2)]}, agent=BAKER)
    assert set(model.shown[0].facts) == ({TRAM, RYE, HEDGE} if all_of_them else {RYE})
    # The one that isn't shown the others is not told either that one of them says this.
    assert there(db, of_person(ANN, BAKER)) == ([RYE] if all_of_them else [RYE, HEDGE])
    assert {key: row for key, row in everything(db).items() if key in before} == before


def test_only_the_memory_that_learns_is_reviewed_and_merged(base, db, model):
    base._config.staleness_review_enabled, base._config.staleness_min_candidates = True, 1
    base._config.consolidation_enabled, base._config.consolidation_min_facts = True, 2
    old = Origin(REPLY, "2020-01-01T00:00:00+00:00")
    texts = {agent: [f"{agent or 'main'} jar {number}" for number in range(3)] for agent in (None, BAKER)}
    for agent, some in texts.items():
        for text in some:
            write(db, of_person(ANN, agent), memory_items.add_item, text, category="context", confidence=0.9, origin=old, scope={}, learned=True, more={"createdAt": old.at})

    def answer(shown):
        assert sorted(shown.review) == sorted(shown.facts[text] for text in texts[None])
        others = [shown.facts[text] for text in texts[BAKER]]
        merged = {"sourceIds": others[:2], "consolidated": fact_of("Two jars")}
        return {"newFacts": [], "staleFactsToRemove": [{"id": others[2], "reason": "old"}], "factsToConsolidate": [merged]}

    before = {row["id"]: row for row in db.rows().values() if row["agent_name"] == BAKER}
    talk(base, db, [person("Hello"), reply("Hi")], answer)
    assert {row["id"]: row for row in db.rows().values() if row["agent_name"] == BAKER} == before


def fact_of(text):
    return {key: value for key, value in new(text).items() if key != "from"}


# --- where a new text goes ------------------------------------------------------------------------------


def test_what_one_agent_learns_is_stored_once_and_there(filled, db, model):
    talk(filled, db, [person("Ann pays on Fridays"), reply("Fine")], lambda _shown: {"newFacts": [new("Ann pays on Fridays", 1)]}, agent=BAKER)
    # Said again to another agent, whose step does not see that it is there.
    talk(filled, db, [person("Ann pays on Fridays", at=6), reply("Fine")], lambda _shown: {"newFacts": [new("ann pays on fridays", 1)]}, agent=GARDENER, thread="bench")
    assert there(db, of_person(ANN, BAKER)) == [RYE, "Ann pays on Fridays"] and there(db, of_person(ANN, GARDENER)) == [HEDGE]
    assert whole(db, of_person(ANN, BAKER))[1]["origin"]["at"] == minute(6)
    # Of somebody else's the step knows nothing.
    talk(filled, db, [person(SPARE), reply("Fine")], lambda _shown: {"newFacts": [new(SPARE, 1)]}, thread="shelf")
    assert there(db, of_person(ANN)) == [TRAM, SPARE] and there(db, of_person(BEN)) == [SPARE]


def test_a_correction_that_another_memory_says_already_goes_there(filled, db, model):
    talk(filled, db, [person("The hedge, not the tram"), reply("Fine")], instead(TRAM, HEDGE, 1), agent=BAKER)
    assert there(db, of_person(ANN)) == [] and there(db, of_person(ANN, BAKER)) == [RYE]
    [item] = whole(db, of_person(ANN, GARDENER))
    assert (item["content"], [old["text"] for old in item["earlier"]], item["origin"]["message"], item["scope"]) == (HEDGE, [TRAM], "m1", {"of": "test"})
    assert (clearing(db).revision, clearing(db, GARDENER).revision, clearing(db, BAKER).revision) == (2, 2, 1)


def test_one_save_raises_the_number_of_each_memory_it_changes_once(filled, db, model):
    def answer(shown):
        removed = [{"id": shown.facts[text], **REMOVAL, "from": [1], "replacementFactIndex": place} for place, text in enumerate((RYE, HEDGE))]
        return {"newFacts": [new(STEAM, 1), new("The hedge wants nothing", 1), new("Ann is away", 1), new("Ann is back soon", 1)], "factsToRemove": removed}

    talk(filled, db, [person("All of it"), reply("Fine")], answer)
    assert there(db, of_person(ANN)) == [TRAM, "Ann is away", "Ann is back soon"]
    assert (there(db, of_person(ANN, BAKER)), there(db, of_person(ANN, GARDENER))) == ([STEAM], ["The hedge wants nothing"])
    # Each stays an item of the memory it is in.
    assert [item["scope"] for agent in (BAKER, GARDENER) for item in whole(db, of_person(ANN, agent))] == [{"of": "test"}] * 2
    assert [clearing(db, agent).revision for agent in ("", BAKER, GARDENER)] == [2, 2, 2]


@pytest.mark.parametrize("agent", [None, BAKER])
def test_a_full_memory_gives_way_only_for_itself(process, db, agent):
    small = process(max_facts=10, fact_eviction_policy="hybrid-v1")
    small._updater._llm = Step()
    for name in (None, BAKER):
        for number in range(10 if name == BAKER else 3):
            put(db, of_person(ANN, name), f"{name} jar {number}")
    talk(small, db, [person("Ann is away"), reply("Fine")], lambda _shown: {"newFacts": [new("Ann is away", 1)]}, agent=agent)
    main, baker = there(db, of_person(ANN)), there(db, of_person(ANN, BAKER))
    assert (len(main), len(baker)) == ((4, 10) if agent is None else (3, 10)) and "Ann is away" in (main if agent is None else baker)


# --- what is gone stays gone ------------------------------------------------------------------------------


def nothing_comes_back(base, db, text, *, agent, thread, message=None):
    """In a conversation from before, neither a reply brings it back nor nobody's word nor an old message."""
    for place, (messages, numbers) in enumerate((([person("What was it?"), reply(text)], [2]), ([person("What was it?"), reply("Hm")], []), ([person(text, at=-30), reply("Fine")], [1]))):
        talk(base, db, messages, lambda _shown, numbers=numbers: {"newFacts": [new(text, *numbers)]}, agent=agent, thread=f"{thread}-{place}")


@pytest.mark.parametrize("agent", [None, GARDENER, BAKER])
def test_what_a_person_takes_back_in_one_place_is_gone_in_all(filled, db, model, agent):
    talk(filled, db, [person("Forget the bread"), reply("Done")], gone(RYE), agent=GARDENER)
    assert there(db, of_person(ANN, BAKER)) == [] and clearing(db).deleted_said_at == datetime.fromisoformat(minute(5))
    before = everything(db)
    nothing_comes_back(filled, db, RYE, agent=agent, thread="old")
    assert everything(db) == before
    # What they say again is stored, and a conversation that began later teaches as always.
    talk(filled, db, [person(RYE, at=9), reply("Fine")], lambda _shown: {"newFacts": [new(RYE, 1)]}, agent=agent, thread="old")
    assert RYE in there(db, of_person(ANN, agent))


@pytest.mark.parametrize("held_by", [None, BAKER])
def test_what_is_deleted_on_a_page_comes_back_through_no_old_conversation(filled, browser, db, model, held_by):
    text = RYE if held_by else TRAM
    [item_id] = [row["id"] for row in db.rows().values() if row["text"] == text]
    assert browser.delete(f"/api/memory/facts/{item_id}" + (f"?agent_name={held_by}" if held_by else "")).status_code == 200
    before = everything(db)
    assert len(before) == 6
    for agent in (None, BAKER, GARDENER):
        nothing_comes_back(filled, db, text, agent=agent, thread=f"old-{agent}")
    assert everything(db) == before


@pytest.mark.parametrize("agent", [None, BAKER, GARDENER])
def test_full_memories_are_corrected_and_forget_alike(process, db, agent):
    full = process(max_facts=10, fact_eviction_policy="hybrid-v1")
    full._updater._llm = Step()
    for name in (None, BAKER, GARDENER):
        for number in range(10):
            put(db, of_person(ANN, name), f"{name} jar {number}")
    old, right = "baker jar 3", "The third jar is empty"
    talk(full, db, [person("It is empty now"), reply("Fine")], instead(old, right, 1), agent=agent)
    held = {name: there(db, of_person(ANN, name)) for name in (None, BAKER, GARDENER)}
    assert [len(texts) for texts in held.values()] == [10, 10, 10] and right in held[BAKER] and old not in held[BAKER]
    before = everything(db)
    for name in held:
        nothing_comes_back(full, db, old, agent=name, thread=f"old-{name}")
    assert everything(db) == before
    # Now it is taken back, and there is room in one of them.
    talk(full, db, [person("Forget the jar", at=7), reply("Done")], gone(right), agent=agent)
    before = everything(db)
    assert len(before) == 29
    for name in held:
        for text in (old, right):
            nothing_comes_back(full, db, text, agent=name, thread=f"old-{name}")
    assert everything(db) == before


def test_the_time_of_a_deletion_outlives_the_agent_that_had_the_item(filled, db, model):
    talk(filled, db, [person("Forget the bread"), reply("Done")], gone(RYE), agent=BAKER)
    with db.sf.begin() as session:
        session.execute(sa.delete(MemoryClearingRow).where(MemoryClearingRow.agent_name == BAKER))
    nothing_comes_back(filled, db, RYE, agent=None, thread="old")
    assert there(db, of_person(ANN)) == [TRAM]


@pytest.mark.parametrize("agent", [None, GARDENER])
def test_an_old_text_of_one_memory_is_no_new_item_in_another(filled, db, model, agent):
    talk(filled, db, [person("Steam, not a warm oven"), reply("Fine")], instead(RYE, STEAM, 1), agent=agent)
    before = everything(db)
    nothing_comes_back(filled, db, RYE, agent=agent, thread="old")
    assert everything(db) == before
    talk(filled, db, [person(RYE, at=9), reply("Fine")], lambda _shown: {"newFacts": [new(RYE, 1)]}, agent=agent, thread="old")
    assert there(db, of_person(ANN, BAKER)) == [RYE] and RYE not in there(db, of_person(ANN, agent))


@pytest.mark.parametrize(
    ("began_as", "began", "asked", "numbers", "learned"),
    [(None, -1, 1, [2], False), ("launch", -1, 1, [2], True), ("launch", -1, -1, [2], False), ("launch", -1, None, [2], False), ("launch", -1, 1, [], False), (None, 1, 1, [2], True), ("launch", 1, 1, [], True)],
    ids=["before", "task-later", "task-earlier", "task-no-time", "task-no-message", "after", "task-after"],
)
def test_of_a_cleared_memory_the_others_take_only_what_a_person_said(filled, db, model, began_as, began, asked, numbers, learned):
    filled.clear_memory(user_id=ANN, agent_name=BAKER)
    cleared = clearing(db).one_cleared_at
    began, message = cleared + timedelta(days=began), said("What was it?", ANN, id="m1", kind=SENDER_KIND_HOST)
    message.additional_kwargs["accepted_at"] = asked and (cleared + timedelta(minutes=asked)).isoformat()
    talk(filled, db, [message, reply(RYE)], lambda _shown: {"newFacts": [new(RYE, *numbers)]}, thread="old", began=began, began_as=began_as)
    assert (RYE in there(db, of_person(ANN))) is learned
    # Also what they said before it was cleared: that memory is not this one.
    talk(filled, db, [person(STEAM, at=-30), reply("Fine")], lambda _shown: {"newFacts": [new(STEAM, 1)]}, thread="old", began=began, began_as=began_as)
    assert STEAM in there(db, of_person(ANN))


@pytest.mark.parametrize(("deleted", "own_words", "learned"), [(True, False, False), (True, True, True), (False, False, True)], ids=["a reply", "their own words", "only an import"])
def test_while_an_agent_is_deleted_no_reply_of_another_chat_brings_its_item_back(filled, db, model, deleted, own_words, learned):
    with db.sf.begin() as session:
        session.add(MemoryClearingPendingRow(token="t", user_id=ANN, agent_name=BAKER, started_at=NOW, renews=deleted))
    talk(filled, db, [person(RYE if own_words else "What was it?"), reply(RYE)], lambda _shown: {"newFacts": [new(RYE, 1 if own_words else 2)]}, thread="old", began=NOW - timedelta(days=1))
    assert (RYE in there(db, of_person(ANN))) is learned
    # A conversation that began later cannot have heard it.
    talk(filled, db, [person("And now?"), reply(HEDGE)], lambda _shown: {"newFacts": [new(STEAM, 2)]}, thread="new", began=NOW + timedelta(seconds=1))
    assert STEAM in there(db, of_person(ANN))


@pytest.mark.parametrize(("own_words", "learned"), [(False, False), (True, True)], ids=["a reply", "their own words"])
@pytest.mark.parametrize("began_as", [None, "launch"], ids=["begun meanwhile", "a timed task"])
def test_a_reply_that_repeats_an_item_of_an_agent_that_is_being_deleted_is_not_stored(filled, db, model, began_as, own_words, learned):
    """Its conversation may have begun later, or go on after a clearing: the item itself is still there to compare with."""
    with db.sf.begin() as session:
        session.add(MemoryClearingPendingRow(token="t", user_id=ANN, agent_name=BAKER, started_at=NOW, renews=True))
    began = NOW + timedelta(seconds=1) if began_as is None else NOW - timedelta(days=1)
    messages = [person(RYE if own_words else "What was it?"), AIMessage(content=RYE, id="r", additional_kwargs={"accepted_at": minute(5)})]
    number = 1 if own_words else 2
    talk(filled, db, messages, lambda _shown: {"newFacts": [new(RYE, number), new(STEAM, number)]}, began=began, began_as=began_as)
    assert (RYE in there(db, of_person(ANN))) is learned and STEAM in there(db, of_person(ANN))


@pytest.mark.parametrize("source", [None, 2, 1], ids=["no message", "a reply", "their own words"])
def test_only_a_person_can_merge_items_into_the_text_of_an_agent_being_deleted(filled, db, model, source):
    filled._config.consolidation_enabled, filled._config.consolidation_min_facts = True, 2
    main = of_person(ANN)
    put(db, main, STEAM)
    before = whole(db, main)
    with db.sf.begin() as session:
        session.add(MemoryClearingPendingRow(token="t", user_id=ANN, agent_name=BAKER, started_at=NOW, renews=True))
    messages = [person(RYE if source == 1 else "What was it?"), reply(RYE)]
    answer = merge(RYE, TRAM, STEAM, **({"from": [source]} if source else {}))
    talk(filled, db, messages, answer, began=NOW + timedelta(seconds=1))
    if source == 1:
        assert there(db, main) == [RYE]
    else:
        assert whole(db, main) == before


def test_only_the_items_of_the_agent_that_is_being_deleted_hold_a_reply_back(filled, db, model):
    """A conversation that is not shown the other memories stores what one of them says already."""
    with db.sf.begin() as session:
        session.add(MemoryClearingPendingRow(token="t", user_id=ANN, agent_name=BAKER, started_at=NOW, renews=True))
    talk(filled, db, [person("And now?", kind=SENDER_KIND_UNKNOWN), reply(HEDGE)], lambda _shown: {"newFacts": [new(HEDGE, 2)]}, began=NOW + timedelta(seconds=1))
    assert there(db, of_person(ANN)) == [TRAM, HEDGE]


@pytest.mark.parametrize(
    ("agent", "of", "refused"),
    [(None, DEFAULT_AGENT_BUCKET, 1), (BAKER, BAKER, 1), (None, None, 1), (BAKER, None, 1), ("newcomer", None, 1), (BAKER, GARDENER, 0), (None, BAKER, 0), (BAKER, DEFAULT_AGENT_BUCKET, 0)],
    ids=["main-alone", "agent-alone", "all-main", "all-agent", "all-newcomer", "another-agent", "agent-not-main", "main-not-agent"],
)
def test_what_a_person_said_before_a_clearing_counts_against_the_cleared_memories_alone(filled, db, model, agent, of, refused):
    filled.clear_memory(user_id=ANN, agent_name=of) if of else filled.clear_memory(user_id=ANN)
    at = clearing(db).cleared_at if of is None else clearing(db).one_cleared_at
    old = said("Ann pays on Fridays", ANN, at=0, id="m1")
    old.additional_kwargs["accepted_at"] = (at - timedelta(minutes=1)).isoformat()
    storage, before = filled._updater._storage, everything(db)
    conversation = learn.number_messages([old], thread_id="old", label_senders=False, whose=ANN)
    shown = learn.Shown({}, (), {})
    lesson = learn.lesson_of(learn.read_answer(json.dumps({"newFacts": [new("Ann pays on Fridays", 1)]}), shown, conversation), shown, conversation, [], filled._config, order=lambda *_a: [], metrics={}, now=NOW)
    # Even if its message had slipped through before the save.
    done = storage.learn(lesson, thread_id=None, agent_name=agent or DEFAULT_AGENT_BUCKET, user_id=ANN)
    assert (everything(db) == before) is bool(refused) and done["refused"] == refused


# --- cleared, corrected or deleted while the model reads ------------------------------------------------------


def test_a_memory_that_is_cleared_meanwhile_takes_no_part_and_the_others_go_on(filled, db, model):
    def answer(shown):
        removed = [{"id": shown.facts[text], **REMOVAL, "from": [1], "replacementFactIndex": place} for place, text in enumerate((RYE, HEDGE))]
        filled.clear_memory(user_id=ANN, agent_name=BAKER)
        return {"newFacts": [new(STEAM, 1), new("The hedge wants nothing", 1), new("Ann is away", 1)], "factsToRemove": removed}

    talk(filled, db, [person("All of it"), reply("Fine")], answer)
    assert there(db, of_person(ANN, BAKER)) == [] and there(db, of_person(ANN, GARDENER)) == ["The hedge wants nothing"]
    assert there(db, of_person(ANN)) == [TRAM, "Ann is away"]


def test_a_task_that_was_started_before_brings_nothing_back_that_is_cleared_meanwhile(filled, db, model):
    def answer(_shown):
        filled.clear_memory(user_id=ANN, agent_name=BAKER)
        return {"newFacts": [new(RYE, 2), new("Ann is away", 2)]}

    talk(filled, db, [person("Look it up", kind=SENDER_KIND_HOST), reply(RYE)], answer, began_as="launch")
    assert there(db, of_person(ANN)) == [TRAM] and there(db, of_person(ANN, BAKER)) == []


def rests_on(relation, text, old):
    if relation == "replaces":
        return instead(old, text, 1)
    return lambda shown: {"newFacts": [new(text, 1, **{relation: shown.facts[old]})]}


@pytest.mark.parametrize("relation", ["repeats", "restates", "replaces"])
@pytest.mark.parametrize(
    ("goes", "learns", "held_by", "old"),
    [("cleared", None, BAKER, RYE), ("cleared", BAKER, DEFAULT_AGENT_BUCKET, TRAM), ("being deleted", None, BAKER, RYE), ("deleted", None, BAKER, RYE)],
    ids=["an agent's", "the main chat's", "being deleted", "deleted"],
)
def test_what_rests_on_a_cleared_item_is_not_stored(filled, db, model, relation, goes, learns, held_by, old):
    def answer(shown):
        if goes == "cleared":
            filled.clear_memory(user_id=ANN, agent_name=held_by)
        elif goes == "deleted":
            delete_agent(db)
        else:
            with db.sf.begin() as session:
                session.add(MemoryClearingPendingRow(token="t1", user_id=ANN, agent_name=held_by, started_at=datetime.now(NOW.tzinfo), renews=True))
        return rests_on(relation, "Warm ovens are for it", old)(shown)

    talk(filled, db, [person("Yes, that"), reply("Fine")], answer, agent=learns)
    assert "Warm ovens are for it" not in [text for memory in (of_person(ANN), of_person(ANN, BAKER), of_person(ANN, GARDENER)) for text in there(db, memory)]


@pytest.mark.parametrize("relation", ["restates", "replaces"])
def test_what_a_person_says_of_an_item_that_only_ran_out_elsewhere_is_kept(filled, db, model, relation):
    """The memory was cleared long before they said it, so their words are worth what they are worth in one memory."""

    [rye] = whole(db, of_person(ANN, BAKER))

    def answer(shown):
        write(db, of_person(ANN, BAKER), memory_items.remove_item, rye["id"], origin=Origin(REPLY, minute(1)), learned=True, over=True)
        return rests_on(relation, "Warm ovens are for it", RYE)(shown)

    with db.sf.begin() as session:
        session.get_one(MemoryClearingRow, (ANN, BAKER)).cleared_at = LONG_BEFORE
    talk(filled, db, [person("Yes, that"), reply("Fine")], answer)
    assert there(db, of_person(ANN)) == [TRAM, "Warm ovens are for it"] and there(db, of_person(ANN, BAKER)) == []


def test_an_item_named_twice_for_one_text_goes_once_into_the_one_that_says_it(filled, db, model, caplog):
    """The model calls it the item to replace and the one that said this before, which is the same item."""

    def answer(shown):
        old = shown.facts[HEDGE]
        return {"newFacts": [{**new(TRAM, 1), "restates": old}], "factsToRemove": [{"id": old, **REMOVAL, "from": [1], "replacementFactIndex": 0}]}

    talk(filled, db, [person(TRAM), reply("Fine")], answer, agent=BAKER)
    assert "could not be stored" not in caplog.text
    assert (there(db, of_person(ANN)), there(db, of_person(ANN, BAKER)), there(db, of_person(ANN, GARDENER))) == ([TRAM], [RYE], [])


def test_a_memory_held_for_an_entry_that_fails_is_held_again_for_the_next(filled, db, model, monkeypatch):
    """What takes back the entry gives back the memory too."""
    put(db, of_person(ANN, GARDENER), STEAM)
    before = clearing(db, GARDENER).revision
    change, lock, taken = memory_learned.change_item, memory_learned.lock, []

    def failing(session, held, item_id, **more):
        done = change(session, held, item_id, **more)
        if more.get("content") == "The hedge is cut in March":
            raise ValueError("no")
        return done

    monkeypatch.setattr(memory_learned, "change_item", failing)
    monkeypatch.setattr(memory_learned, "lock", lambda session, memory: taken.append(memory.agent_name) or lock(session, memory))

    def answer(shown):
        texts = {HEDGE: "The hedge is cut in March", STEAM: "Rye bread wants no steam"}
        removals = [{"id": shown.facts[old], **REMOVAL, "from": [1], "replacementFactIndex": place} for place, old in enumerate(texts)]
        return {"newFacts": [new(text, 1) for text in texts.values()], "factsToRemove": removals}

    talk(filled, db, [person("Both are otherwise"), reply("Fine")], answer, agent=BAKER)
    assert sorted(there(db, of_person(ANN, GARDENER))) == sorted([HEDGE, "Rye bread wants no steam"])
    assert taken.count(GARDENER) == 2 and clearing(db, GARDENER).revision == before + 1


def test_an_agent_that_is_being_deleted_meanwhile_is_left_alone(filled, db, model):
    def answer(shown):
        with db.sf.begin() as session:
            session.add(MemoryClearingPendingRow(token="t1", user_id=ANN, agent_name=BAKER, started_at=datetime.now(NOW.tzinfo), renews=True))
        removed = [{"id": shown.facts[text], **REMOVAL, "from": [1], "why": "over"} for text in (RYE, HEDGE)]
        return {"newFacts": [], "factsToRemove": removed}

    talk(filled, db, [person("All of it"), reply("Fine")], answer)
    assert there(db, of_person(ANN, BAKER)) == [RYE] and there(db, of_person(ANN, GARDENER)) == []


def test_an_item_corrected_on_the_page_meanwhile_stays_as_it_was_corrected(filled, db, model):
    def answer(shown):
        [item_id] = [row["id"] for row in db.rows().values() if row["text"] == RYE]
        filled.change_item(item_id, STEAM, user_id=ANN, agent_name=BAKER)
        return instead(RYE, "Rye bread wants sugar", 1)(shown)

    talk(filled, db, [person("Sugar"), reply("Fine")], answer)
    assert there(db, of_person(ANN, BAKER)) == [STEAM] and there(db, of_person(ANN)) == [TRAM]


@pytest.mark.parametrize("same", [True, False], ids=["same-text", "two-texts"])
def test_two_agents_that_learn_at_once_take_turns(process, db, monkeypatch, same):
    """Both saves have been read when the first one stops with the person's row held; the second then waits and sees what it stored."""
    first, second = process(), process()
    texts = {BAKER: "Ann is away", GARDENER: "Ann is away" if same else "Ann is back"}
    put(db, of_person(ANN, BAKER), RYE)
    entered, go, asked = threading.Event(), threading.Event(), threading.Event()
    store = memory_learned.store_lesson

    def stopped(session, held, *args, **more):
        if held.memory.agent_name == BAKER:
            entered.set()
            assert go.wait(WAIT)
        return store(session, held, *args, **more)

    monkeypatch.setattr(memory_learned, "store_lesson", stopped)
    done = {}

    def learns(base, agent):
        base._updater._llm = Step()

        def answer(_shown):
            if agent == GARDENER:
                asked.set()
            return {"newFacts": [new(texts[agent], 1)]}

        done[agent] = talk(base, db, [person(texts[agent]), reply("Fine")], answer, agent=agent, thread=agent)

    threads = [threading.Thread(target=learns, args=pair) for pair in ((first, BAKER), (second, GARDENER))]
    with db.sf.begin() as session:
        for agent in texts:
            session.merge(ThreadMetaRow(thread_id=agent, user_id=ANN, created_at=NOW))
    try:
        threads[0].start()
        assert entered.wait(WAIT)
        threads[1].start()
        if db.dialect == "postgresql":
            assert asked.wait(WAIT)
            threads[1].join(0.3)
        assert threads[1].is_alive()
    finally:
        go.set()
    for thread in threads:
        thread.join(WAIT)
    assert done == {BAKER: True, GARDENER: True}
    assert there(db, of_person(ANN, BAKER)) == [RYE, "Ann is away"] and there(db, of_person(ANN, GARDENER)) == ([] if same else ["Ann is back"])


# --- how often the database is asked ----------------------------------------------------------------------------


def test_a_step_over_five_memories_asks_as_often_as_over_one(base, db, model):
    asked = {}
    talk(base, db, [person("Ann is away"), reply("Fine")], lambda _shown: {"newFacts": [new("Ann is away", 1)]}, thread="t-0")
    for memories in (1, 5):
        for number in range(1, memories):
            put(db, of_person(ANN, f"agent-{number}"), f"Agent {number} wants work")
        with statements(base._updater._storage._people.pool.engine) as said_there:
            text = f"Ann is away {memories}"
            assert talk(base, db, [person(text), reply("Fine")], lambda _shown, text=text: {"newFacts": [new(text, 1)]}, thread=f"t-{memories}")
        asked[memories] = len(said_there)
    assert asked[1] == asked[5]
