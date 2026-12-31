"""The lesson uses the conversation, including the part before the new messages."""

from threading import Lock
from types import SimpleNamespace

import sqlalchemy as sa
from langchain_core.messages import AIMessage, HumanMessage
from test_memory_item_rows import statements
from test_memory_search_in_rows import MAIN, fact, keep
from test_mixed_memory_search import MODEL, OTHER, SERVICE, Item, Vector, pack
from test_people_memory_in_rows import ANN, BEN
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template

from deerflow.agents.memory.backends.deermem.deermem.core import embedding
from deerflow.agents.memory.manager import PersonMemoryName
from deerflow.persistence.memory_clearings import MemoryClearingRow


def prepare(db, memory, count=170):
    keep(memory, MAIN, [fact(str(i), f"Flag {i}") for i in range(count)] + [fact("new", "Shipping resumes in July")])
    keep(memory, OTHER, [fact("new", "The mill is closed")])
    keep(memory, PersonMemoryName(BEN), [fact("secret", "Private hours")])
    with db.sf.begin() as session:
        session.execute(sa.update(MemoryClearingRow).values(vectors_of=MODEL))
        for row in session.scalars(sa.select(Item)):
            direction = [0, 1] if row.agent_name else [1, 0] if row.id in ("new", "secret") else [-1, 0]
            session.add(Vector(n=row.n, model=MODEL, vector=pack(direction)))


def lesson(memory, messages):
    _, prompt = memory._updater._learn_from_items(messages, messages[-1:], thread_id="turn", agent_name=None, user_id=ANN, signals=frozenset())
    return "\n".join(line for m in prompt if m.type == "human" for line in m.content.splitlines() if line.startswith('{"id":'))


def test_old_and_new_messages_choose_over_all_readable_memories(db, process, monkeypatch):
    memory = process(embedding=SERVICE)
    prepare(db, memory, 3000)
    calls = []

    def ask(self, texts, within, *, source):
        calls.append((texts, within))
        return SimpleNamespace(result=lambda: [[0, 1], [1, 0]])

    monkeypatch.setattr(embedding.Client, "questions", ask)
    messages = [AIMessage(content="Work starts tomorrow"), HumanMessage(content="Flag " * 100 + "unused" + "x" * 500)]
    with statements(memory._storage._people.pool.engine) as sql:
        shown = lesson(memory, messages)
    assert calls == [(["Assistant: Work starts tomorrow", "User: " + "Flag " * 100 + "\n...[truncated]...\n" + "x" * 500], 30)]
    assert "Shipping resumes in July" in shown and "The mill is closed" in shown
    assert "Private hours" not in shown and "vector" not in shown
    assert shown.count('"content"') == 150
    assert sum("memory_item_vectors" in q for q, _ in sql) == 1


def test_a_change_while_reading_the_items_never_sends_to_the_old_service(db, process, monkeypatch):
    memory = process(embedding=SERVICE)
    prepare(db, memory)
    calls = []

    def ask(self, texts, within, *, source):
        calls.append(self._config.url)
        return SimpleNamespace(result=lambda: [[1, 0]])

    monkeypatch.setattr(embedding.Client, "questions", ask)
    updater = memory._updater
    settings = updater._config.embedding
    destination = settings
    monkeypatch.setattr(updater._config, "embedding_settings", lambda: destination)
    read = updater._storage.items_to_learn

    def switch(**scope):
        nonlocal destination
        found = read(**scope)
        destination = after_read
        return found

    monkeypatch.setattr(updater._storage, "items_to_learn", switch)
    messages = [HumanMessage(content="Flag")]
    after_read = None
    fallback = lesson(memory, messages)
    assert calls == [] and "Shipping resumes" not in fallback
    destination = settings
    after_read = settings.model_copy(update={"url": "http://later.invalid"})
    assert "Shipping resumes" in lesson(memory, messages)
    assert calls == ["http://later.invalid"]


def test_unfinished_memory_or_service_failure_uses_the_original_lesson(db, process, monkeypatch):
    memory = process(embedding=SERVICE)
    prepare(db, memory)
    messages = [HumanMessage(content="Flag")]
    baseline = lesson(process(), messages)
    monkeypatch.setattr(embedding.Client, "questions", lambda *args, **kw: SimpleNamespace(result=lambda: None))
    assert baseline == lesson(memory, messages)
    with db.sf.begin() as session:
        session.execute(sa.update(MemoryClearingRow).where(MemoryClearingRow.agent_name == OTHER.agent_name).values(vectors_of=""))
    monkeypatch.setattr(embedding.Client, "questions", lambda *args, **kw: SimpleNamespace(result=lambda: [[1, 0]]))
    assert baseline == lesson(memory, messages)


def test_a_synth_uses_the_speaker_and_also_finds_the_previous_wording(monkeypatch):
    from test_learning_step_sees_numbers import NOW, config, said, stored

    from deerflow.agents.memory.backends.deermem.deermem.core.learn import choose
    from deerflow.agents.memory.backends.deermem.deermem.core.prompt import format_conversation_for_update

    calls = []

    def ask(self, texts, within, *, source):
        calls.append(texts)
        return SimpleNamespace(result=lambda: [[1, 0]])

    monkeypatch.setattr(embedding.Client, "questions", ask)
    settings = config(embedding=SERVICE, staleness_review_enabled=False)
    items = [stored(i)._replace(model=MODEL, vector=pack([1, i])) for i in reversed(range(160))]
    items.append(stored(500, "New name", earlier=[{"text": "porcelain"}])._replace(model=MODEL, vector=b""))
    message = said("porcelain", name="Max")
    shown = choose(items, [message], settings, now=NOW, label_senders=True)
    assert calls == [[format_conversation_for_update([message], label_senders=True)]]
    assert [item["id"] for item in shown.items.values()][:6] == ["f0", "f1", "f2", "f3", "f500", "f4"]
    assert len(shown.items) == 150


def test_a_long_conversation_combines_batches_on_one_deadline(monkeypatch):
    from test_learning_step_sees_numbers import NOW, config, said, stored

    from deerflow.agents.memory.backends.deermem.deermem.core.learn import choose

    calls = []

    publication = Lock()

    def ask(self, texts, within, *, source):
        assert publication.locked()
        calls.append((len(texts), within))

        def answer():
            assert not publication.locked()
            return [[0, 1] if line.endswith("start") else [1, 0] if line.endswith("end") else [-1, 1] for line in texts]

        return SimpleNamespace(result=answer)

    monkeypatch.setattr(embedding.Client, "questions", ask)
    settings = config(embedding=SERVICE, staleness_review_enabled=False, embedding_submission=lambda: publication)
    items = [stored(i)._replace(model=MODEL, vector=pack([-1, 0])) for i in range(160)]
    for i, vector in enumerate(([0, 1], [1, 0]), 160):
        items.append(stored(i)._replace(model=MODEL, vector=pack(vector)))
    messages = [said("start")] + [said("later")] * 63 + [said("end")]
    shown = choose(items, messages, settings, now=NOW)
    assert [c[0] for c in calls] == [64, 1]
    assert 0 < calls[1][1] < calls[0][1] <= 30
    assert [item["id"] for item in shown.items.values()][:2] == ["f160", "f161"]


def test_even_a_small_lesson_ranks_what_it_shows_and_keeps_every_item(monkeypatch):
    from test_learning_step_sees_numbers import NOW, config, said, stored

    from deerflow.agents.memory.backends.deermem.deermem.core.learn import choose

    monkeypatch.setattr(embedding.Client, "questions", lambda *args, **kw: SimpleNamespace(result=lambda: [[1, 0]]))
    settings = config(embedding=SERVICE, staleness_review_enabled=False)
    items = [stored(i, "porcelain" if i == 7 else None)._replace(model=MODEL, vector=pack([1, i])) for i in reversed(range(8))]
    items.insert(0, stored(8, "Lost label")._replace(model=MODEL, vector=b""))
    shown = choose(items, [said("porcelain")], settings, now=NOW)
    assert [item["id"] for item in shown.items.values()] == ["f0", "f1", "f2", "f3", "f7", "f4", "f5", "f6", "f8"]


def test_a_pause_between_batches_discards_partial_answers(monkeypatch):
    from test_learning_step_sees_numbers import NOW, config, said, stored

    from deerflow.agents.memory.backends.deermem.deermem.core.learn import choose

    settings = config(embedding=SERVICE, staleness_review_enabled=False)
    calls = []

    def ask(self, texts, within, *, source):
        calls.append(len(texts))

        def done():
            settings.embedding = None
            return [[1, 0]] * len(texts)

        return SimpleNamespace(result=done)

    monkeypatch.setattr(embedding.Client, "questions", ask)
    items = [stored(i)._replace(model=MODEL, vector=pack([1, i])) for i in range(160)]
    messages = [said("insulation")] * 65
    shown = choose(items, messages, settings, now=NOW)
    assert calls == [64] and not shown.items


def test_the_service_only_gets_messages_the_update_can_learn_from(db, process, monkeypatch):
    from test_learning_step_sees_numbers import ACCEPTED_AT_KEY, LATER_THAN_ANY, Step, minute, said

    from deerflow.utils.messages import SENDER_KIND_HOST, SENDER_KIND_STRANGER, SUMMARY_MESSAGE_NAME

    memory = process(embedding=SERVICE)
    prepare(db, memory, 2)
    updater = memory._updater
    updater._llm = Step()
    calls = []

    def ask(self, texts, within, *, source):
        calls.append(texts)
        return SimpleNamespace(result=lambda: [[1, 0]] * len(texts))

    monkeypatch.setattr(embedding.Client, "questions", ask)
    messages = [
        said("Eligible earlier context", kind=SENDER_KIND_STRANGER),
        said("Pick up the parcel", ANN),
        AIMessage(content="At noon", id="noon"),
        said("Excluded visitor", kind=SENDER_KIND_STRANGER),
        said("Excluded notice", kind=SENDER_KIND_HOST),
        HumanMessage(content="Excluded marker", name=SUMMARY_MESSAGE_NAME, id="summary"),
    ]
    for message in messages:
        message.additional_kwargs[ACCEPTED_AT_KEY] = minute(LATER_THAN_ANY)
    assert updater.update_memory(messages, thread_id="pickup", user_id=ANN)
    assert list(updater._llm.shown[0].messages) == ["Eligible earlier context", "Pick up the parcel", "At noon"]
    assert calls == [["User: Eligible earlier context", "User: Pick up the parcel", "Assistant: At noon"]]


def test_the_model_changes_between_read_and_submission(db, process, monkeypatch):
    memory = process(embedding=SERVICE)
    prepare(db, memory)
    updater = memory._updater
    settings = updater._config.embedding
    read = updater._storage.items_to_learn
    calls = []

    def switch(**scope):
        found = read(**scope)
        updater._config.embedding = settings.model_copy(update={"model": "replacement"})
        return found

    def ask(self, texts, within, *, source):
        calls.append(texts)
        return SimpleNamespace(result=lambda: [[1, 0]])

    monkeypatch.setattr(embedding.Client, "questions", ask)
    monkeypatch.setattr(updater._storage, "items_to_learn", switch)
    shown = lesson(memory, [HumanMessage(content="Flag")])
    assert calls == []
    assert "Shipping resumes" not in shown


def test_review_reserves_space_without_moving_matches_from_their_rank(monkeypatch):
    from datetime import timedelta

    from test_learning_step_sees_numbers import NOW, config, said, stored

    from deerflow.agents.memory.backends.deermem.deermem.core.learn import choose

    monkeypatch.setattr(embedding.Client, "questions", lambda *args, **kw: SimpleNamespace(result=lambda: [[1, 0]]))
    settings = config(embedding=SERVICE, staleness_review_enabled=True, staleness_min_candidates=1)
    due = {100: NOW - timedelta(days=1), 151: NOW - timedelta(days=2)}
    items = [stored(i, "porcelain" if i == 115 else None, made=NOW, review_at=due.get(i))._replace(model=MODEL, vector=pack([200, i])) for i in range(152)]
    for count in (150, 151, 152):
        shown = choose(items[:count], [said("porcelain")], settings, now=NOW)
        assert len(shown.items) == 150
        assert shown.items[5]["id"] == "f115" and shown.items[102]["id"] == "f100"
        assert shown.review == ((150, 102) if count == 152 else (102,))
        assert shown.items[150]["id"] == ("f151" if count == 152 else "f149")
