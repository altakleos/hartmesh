"""Searches in memories that are rows: one ranking over the stored words, for one memory and for several."""

import random
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update
from sqlalchemy.exc import DatabaseError
from test_memory_rank_items import _FOUND_BY_THE_INDEX
from test_people_memory_in_rows import ANN, BEN
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template
from test_people_memory_items import FOR_A_RUN

from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.core import relevance
from deerflow.agents.memory.backends.deermem.deermem.core.relevance import rank_matching_facts
from deerflow.agents.memory.manager import MemoryManagerError, MemoryReader, PersonMemoryName
from deerflow.persistence.memory_items import MemoryItemRow, MemoryItemVectorRow

MAIN = PersonMemoryName(ANN)
AGENTS = [PersonMemoryName(ANN, name) for name in (None, "baker", "packer", "seller", "driver")]
ACUTE, DOTS = "\u00b4", "\u00a8"


@pytest.fixture
def cuts(monkeypatch):
    seen = []
    monkeypatch.setattr(relevance, "_cut_folded", lambda text, _cut=relevance._cut_folded: (seen.append(text), _cut(text))[1])
    return seen


def fact(id_, content, confidence=0.5, category="context"):
    return {"id": id_, "content": content, "confidence": confidence, "category": category, "source": "manual"}


def keep(memory, name, facts):
    memory.import_memory({"facts": facts}, agent_name=name.agent_name, user_id=name.user_id)


def ids(found):
    return [one["id"] for one in found]


def ranked(memories, question):
    """The ids as ``rank_matching_facts`` orders the facts of all these memories, the main chat's first between equal ones."""
    return ids(rank_matching_facts([((name.agent_name or "", one["id"]), one) for name, facts in memories.items() for one in facts], question))


def test_every_question_is_answered_as_by_the_index_and_in_the_order_of_relevance(process, tmp_path, cuts):
    contents = dict.fromkeys(content for content, _question in _FOUND_BY_THE_INDEX)
    facts = [fact(f"f{number}", content, 0.3 + number / 50) for number, content in enumerate(contents)]
    in_rows, indexed = process(), DeerMem.from_config({"storage_path": str(tmp_path / "indexed"), "host_llm": object()})
    for memory in (in_rows, indexed):
        keep(memory, MAIN, facts)
    for content, question in _FOUND_BY_THE_INDEX:
        wanted = next(one["id"] for one in facts if one["content"] == content)
        assert wanted in ids(indexed.search(question, 50, user_id=ANN)), question
        cuts.clear()
        found, among = in_rows.search(question, 50, user_id=ANN), in_rows.search_memories(question, [MAIN], 50)
        assert cuts == [relevance.fold(question)] * 2, "only the question is cut"
        assert wanted in ids(found) and ids(found) == ids(among) == ranked({MAIN: facts}, question), question
        assert ids(in_rows.search(question, 1, user_id=ANN)) == ids(found)[:1] == ids(in_rows.search_memories(question, [MAIN], 1))
    indexed.close()


def test_the_facts_of_several_memories_are_ranked_as_one(process, cuts):
    memory, rng = process(), random.Random(5)
    stock = "kiln glaze shelf order plate oven the is on for clay clays 花园 浇水".split()
    kept = {}
    for place, name in enumerate(AGENTS):
        kept[name] = [fact(f"f{place}-{number}", f"{number} " + " ".join(rng.choices(stock, k=rng.randint(2, 9))), rng.choice([0.4, 0.6, 0.9]), rng.choice(["context", "goal"])) for number in range(40)]
        keep(memory, name, kept[name])
    keep(memory, PersonMemoryName(BEN), [fact("ben", "glaze for the kiln")])
    of = {one["id"]: name for name, facts in kept.items() for one in facts}
    goals = {name: [one for one in facts if one["category"] == "goal"] for name, facts in kept.items()}
    questions = {"glaze for the kiln", "clays", "花园 浇水", "nothing like it"}
    cuts.clear()
    for question in questions:
        found = memory.search_memories(question, AGENTS, 300)
        assert all(one["memory"] == of[one["id"]] for one in found)
        assert memory.search_memories(question, AGENTS[::-1], 7) == found[:7]
        among = memory.search_memories(question, AGENTS, 300, category="goal")
        one_memory = memory.search(question, 300, user_id=ANN, category="goal")
        asked = set(cuts)
        assert ids(found) == ranked(kept, question) and ids(among) == ranked(goals, question), question
        assert set(ids(one_memory)) == set(ranked({MAIN: goals[MAIN]}, question))
        assert asked <= questions, "no fact is cut"
        cuts.clear()


def test_a_result_of_several_memories_is_the_one_of_a_single_search(process):
    memory = process()
    keep(memory, MAIN, [fact("a", "The kiln cools slowly")])
    [found] = memory.search("kiln", user_id=ANN)
    assert memory.search_memories("kiln", [MAIN]) == [{**found, "memory": MAIN}]
    assert not {"words", "cutter", "key", "n", "text"} & found.keys()


def test_a_search_gives_each_reader_only_what_they_may_see(process):
    page = process().read_by(MemoryReader(person=True))
    page.create_fact("The kiln cools slowly", user_id=ANN)
    run = page.read_by(MemoryReader())
    for memory in (run, page):
        [found], [among] = memory.search("kiln", user_id=ANN), memory.search_memories("kiln", [MAIN])
        assert found["content"] == "The kiln cools slowly" and among == {**found, "memory": MAIN}
        assert (found.keys() == FOR_A_RUN) is (memory is run) and ("origin" in found) is (memory is page)


def test_what_a_run_chooses_from_has_run_out_nowhere_and_trusts_no_words_of_another_cutter(process, db):
    memory = process()
    keep(memory, MAIN, [fact("a", "The kiln cools slowly"), fact("b", "The shelf is full"), fact("c", "The oven is off"), fact("d", "The clay is wet")])
    now = datetime.now(UTC)
    with db.sf.begin() as session:
        for id_, values in {"b": {"expires_at": now - timedelta(minutes=1)}, "c": {"expires_at": now + timedelta(days=1)}, "d": {"words": "kiln", "cutter": "1 another"}}.items():
            session.execute(update(MemoryItemRow).where(MemoryItemRow.id == id_).values(**values))
    chosen = {item.key[1]: item for item in memory._storage.to_choose(user_id=ANN).items}
    assert chosen.keys() == {"a", "c", "d"}
    assert all((item.words, item.cutter) == (relevance.stored_words(item.text), relevance.cutter()) for item in chosen.values())


def test_a_sign_that_is_in_no_word_is_looked_for_as_it_stands(process):
    memory = process()
    keep(memory, MAIN, [fact("a", f"Write the sign {ACUTE} on the plates", 0.4), fact("b", f"Not the {ACUTE} but the {DOTS}", 0.8), fact("c", "Nothing", 0.9)])
    assert ids(memory.search(ACUTE, user_id=ANN)) == ["b", "a"]
    assert ids(memory.search(ACUTE, 1, user_id=ANN)) == ["b"]
    assert memory.search_memories(ACUTE, [MAIN]) == []


@pytest.mark.parametrize("question", ["kiln", ACUTE])
def test_a_memory_that_cannot_be_read_fails_every_question(process, db, question):
    memory = process()
    keep(memory, MAIN, [fact("a", "The kiln cools slowly")])
    MemoryItemVectorRow.__table__.drop(db.engine)
    MemoryItemRow.__table__.drop(db.engine)
    with pytest.raises((MemoryManagerError, DatabaseError)):
        memory.search_memories(question, [MAIN])
