"""Read word matches and vector matches under the same memory permissions."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from test_agent_instances import instances as instances
from test_memory_item_rows import statements
from test_memory_search_in_rows import MAIN, fact, ids, keep
from test_memory_vectors import connection as connection
from test_memory_vectors import service as service
from test_people_memory_in_rows import ANN, BEN, MemoryOwnerGone, release
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template
from test_person_memory_in_a_run import CLAY, WITHOUT_VAT, Chat, both_know_something
from test_person_memory_names import DEFAULT
from test_person_memory_with_synth import _joined
from test_person_memory_with_synth import pottery as pottery
from test_synth_search_with_person import asking, search

from deerflow.agents.memory import manager
from deerflow.agents.memory.backends.deermem.deermem.config import EmbeddingConfig
from deerflow.agents.memory.backends.deermem.deermem.core import embedding
from deerflow.agents.memory.backends.deermem.deermem.core.nearness import pack
from deerflow.agents.memory.manager import OTHERS, OWN, MemoryReader, PersonMemoryName, Readable
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.memory_clearings import MemoryClearingRow
from deerflow.persistence.memory_items import MemoryItemRow as Item
from deerflow.persistence.memory_items import MemoryItemVectorRow as Vector

SERVICE = dict(url="http://model.invalid", model="copper", dimensions=2)
MODEL = EmbeddingConfig(**SERVICE).model_id
OTHER = PersonMemoryName(ANN, "rides")


@pytest.fixture
def asked(monkeypatch):
    calls = []

    def start(self, texts, within=1, *, source, deadline=None):
        calls.append((texts, within))
        return SimpleNamespace(result=lambda: [[1, 0]])

    monkeypatch.setattr(embedding.Client, "questions", start)
    return calls


def fill(db, memory):
    keep(memory, MAIN, [fact(str(i), f"Ticket {i}") for i in range(9)] + [fact("w", "wheel bearing", category="goal")])
    keep(memory, OTHER, [fact("0", "Orange paint")])
    keep(memory, PersonMemoryName(BEN), [fact("z", "Turbo")])
    with db.sf.begin() as s:
        s.execute(sa.update(MemoryClearingRow).values(vectors_of=MODEL))
        for row in s.scalars(sa.select(Item)):
            if row.id != "w":
                angle = (int(row.id) + 2 if not row.agent_name else 1) if row.user_id == ANN else 0
                s.add(Vector(n=row.n, model=MODEL, vector=pack([10, angle])))


def test_one_question_per_search_across_memories_and_categories(db, process, asked):
    m = process(embedding=SERVICE)
    fill(db, m)
    for find in (m.look_up, m.search):
        result = find("wheel", 6, user_id=ANN)
        assert ids(result) == ["0", "1", "2", "3", "w", "4"]
        assert all("vector" not in str(hit) for hit in result)
    assert ids(m.search("wheel", category="goal", user_id=ANN)) == ["w"]
    hits = m.search_memories("wheel", [MAIN, OTHER], 6)
    assert [(hit["memory"], hit["id"]) for hit in hits] == [(OTHER, "0"), (MAIN, "0"), (MAIN, "1"), (MAIN, "2"), (MAIN, "w"), (MAIN, "3")]
    reader = m.read_by(MemoryReader(reads=(Readable(OWN, MAIN), Readable(OTHERS, MAIN))))
    with statements(reader._storage._people.pool.engine) as sql:
        assert [h["content"] for h in reader.look_up("wheel", 2, user_id=ANN)] == ["Orange paint", "Ticket 0"]
    assert len([q for q, _ in sql if q.startswith("SELECT")]) == 1
    assert asked == [(["wheel"], 1)] * 5


def test_one_unfinished_memory_or_bad_vector_restores_the_word_order(db, process, asked):
    m = process(embedding=SERVICE)
    fill(db, m)
    with db.sf.begin() as s:
        s.execute(sa.update(MemoryClearingRow).where(MemoryClearingRow.agent_name == "rides").values(vectors_of="old"))
        s.execute(sa.update(Vector).where(Vector.n.in_(sa.select(Item.n).where(Item.text == "Ticket 0"))).values(model="old"))
    assert ids(m.search_memories("wheel", [OTHER, MAIN])) == ["w"]
    assert ids(m.look_up("wheel", 1, user_id=ANN)) == ["1"]
    with db.sf.begin() as s:
        s.execute(sa.update(Vector).values(vector=b"x"))
    assert ids(m.look_up("wheel", user_id=ANN)) == ["w"]
    assert ids(process().search("wheel", user_id=ANN)) == ["w"]
    assert len(asked) == 3


@pytest.mark.parametrize("weighted", [True, False])
def test_only_the_first_ten_given_count_as_used(db, process, asked, weighted):
    m = process(embedding=SERVICE, token_counting="char", retrieval_relevance_enabled=weighted, max_injection_tokens=3000)
    keep(m, MAIN, [fact(str(i), f"Box {i}") for i in range(40)])
    with db.sf.begin() as s:
        s.execute(sa.update(MemoryClearingRow).values(vectors_of=MODEL))
        for row in s.scalars(sa.select(Item)):
            s.add(Vector(n=row.n, model=MODEL, vector=pack([40, int(row.id)])))
    _, note = m.context_with_note(ANN, query="oranges")
    # With equal confidence and no matching words the weighted order breaks
    # ties by ID, so positions five and ten take "10" and "11".
    expected = [*range(8), 10, 11] if weighted else range(10)
    assert {key for _, key, _, used in note["items"] if used} == set(map(str, expected))
    assert len(note["items"]) > 30 and "vector" not in str(note)
    assert asked == [(["oranges"], 1)]


@pytest.mark.asyncio
async def test_private_hit_requires_the_person_to_still_be_alone(pottery, asked, monkeypatch):
    from deerflow.config import app_config

    await both_know_something(pottery, DEFAULT)
    monkeypatch.setattr(manager._memory_manager._config, "embedding_submission", app_config.submitting_memory_question)
    send = embedding.Client.questions

    def submit(self, texts, within=1, *, source, deadline=None):
        assert app_config._publish_lock.locked()
        return send(self, texts, within, source=source, deadline=deadline)

    monkeypatch.setattr(embedding.Client, "questions", submit)
    setting = EmbeddingConfig(**SERVICE)
    monkeypatch.setattr(manager._memory_manager._config, "embedding", setting)
    monkeypatch.setattr(manager._memory_manager._config, "embedding_settings", lambda: setting)
    async with pottery.sf.begin() as s:
        for table in (MemoryClearingRow, AgentMemoryRow):
            await s.execute(sa.update(table).values(vectors_of=MODEL))
        for row in await s.scalars(sa.select(Item)):
            s.add(Vector(n=row.n, model=MODEL, vector=pack([1, 0] if row.user_id else [0, 1])))
    chat = await Chat(pottery).start(text="oranges")
    assert CLAY in chat.copy and WITHOUT_VAT in chat.copy
    assert [used for _, _, _, used in chat.note["items"]] == [1, 1]
    assert asked == [(["oranges"], 1)]
    runtime = asking(pottery, await pottery.run())
    hits = (await search(runtime, "oranges"))["results"]
    assert WITHOUT_VAT in hits[0]["text"] and CLAY in hits[1]["text"]
    setting = None
    assert not (await search(runtime, "oranges"))["results"]
    assert asked == [(["oranges"], 1)] * 2
    setting = EmbeddingConfig(**SERVICE)
    await _joined(pottery, runtime.context["thread_id"])
    [hit] = (await search(runtime, "oranges"))["results"]
    assert CLAY in hit["text"]


@pytest.mark.parametrize("tool", [True, False])
def test_the_prompt_follows_settings_even_before_the_service_answers(tool, monkeypatch):
    from deerflow.agents.lead_agent import prompt
    from deerflow.agents.memory import database_storage
    from deerflow.config.memory_config import MemoryConfig

    monkeypatch.setattr(database_storage, "storage_hook", lambda config: {"make_storage": object()})
    config = MemoryConfig(enabled=True, mode="tool" if tool else "middleware")

    database = SimpleNamespace(backend="sqlite")

    def read():
        return prompt._build_memory_tool_section(app_config=SimpleNamespace(memory=config, database=database)) if tool else prompt._lookup_guidance(config, database)

    assert "meaning" not in read()
    config.backend_config["embedding"] = SERVICE
    text = read()
    assert "meaning" in text and "short sentence" in text and "name or number" in text
    assert "other words" in text and "unrelated" in text and "every" in text
    assert "goes by words" not in text
    config.manager_class = "deerflow.agents.memory.backends.deermem.deer_mem:DeerMem"
    assert "meaning" in read()
    database.backend = "memory"
    assert "meaning" not in read()
    database.backend = "sqlite"
    config.backend_config["storage_class"] = "custom"
    assert "meaning" not in read()


def test_given_only_a_small_budget_the_nearest_answer_beats_recent_items(process, db, asked):
    m = process(embedding=SERVICE, token_counting="char", max_injection_tokens=100)
    keep(m, MAIN, [fact(str(i), f"Box {i} holds green ribbon") for i in range(3000)])
    with db.sf.begin() as s:
        s.execute(sa.update(MemoryClearingRow).values(vectors_of=MODEL))
        for row in s.scalars(sa.select(Item)):
            s.add(Vector(n=row.n, model=MODEL, vector=pack([1, 0] if row.id == "2777" else [0, 1])))
    text, note = m.context_with_note(ANN, query="oranges")
    assert "Box 2777" in text and note["items"][0][1] == "2777"


@pytest.mark.parametrize("path", ["context", "one", "several"])
@pytest.mark.parametrize("change", ["correct", "clear", "delete", "expire"])
def test_read_sees_changes_made_while_awaiting_the_question(db, process, monkeypatch, path, change):
    m = process(embedding=SERVICE, token_counting="char")
    fill(db, m)
    replies = []

    def answer():
        assert m._storage._people.pool.engine.pool.checkedout() == 0
        replies.append(change)
        if change == "clear":
            m.clear_memory(user_id=ANN)
        elif change == "delete":
            m.delete_fact("0", user_id=ANN)
        elif change == "correct":
            m.update_fact("0", "Ticket corrected", user_id=ANN)
        else:
            with db.sf.begin() as s:
                s.execute(sa.update(Item).where(Item.text == "Ticket 0").values(expires_at=datetime.now(UTC)))
        return [[1, 0]]

    monkeypatch.setattr(embedding.Client, "questions", lambda *args, **kw: SimpleNamespace(result=answer))
    if path == "context":
        text, _ = m.context_with_note(ANN, query="ticket")
    else:
        hits = m.look_up("ticket", user_id=ANN) if path == "one" else m.search_memories("ticket", [MAIN], top_k=10)
        text = " ".join(hit["content"] for hit in hits)
    assert replies == [change]
    assert "Ticket 0" not in text and "Orange paint" not in text and "Turbo" not in text
    assert ("Ticket corrected" in text) == (change == "correct")
    assert ("Ticket 1" in text) == (change != "clear")


@pytest.mark.parametrize("path", ["context", "one", "several"])
def test_an_account_closed_during_a_timeout_cannot_read_even_word_matches(db, process, monkeypatch, path):
    m = process(embedding=SERVICE, token_counting="char")
    fill(db, m)

    def timeout():
        release(db)
        return None

    monkeypatch.setattr(embedding.Client, "questions", lambda *args, **kw: SimpleNamespace(result=timeout))
    with pytest.raises(MemoryOwnerGone):
        if path == "context":
            m.context_with_note(ANN, query="ticket")
        elif path == "one":
            m.look_up("ticket", user_id=ANN)
        else:
            m.search_memories("ticket", [MAIN, OTHER])


@pytest.mark.asyncio
async def test_a_participant_joining_during_encoding_removes_access_to_private_facts(pottery, monkeypatch):
    await both_know_something(pottery, DEFAULT)
    setting = EmbeddingConfig(**SERVICE)
    monkeypatch.setattr(manager._memory_manager._config, "embedding_settings", lambda: setting)
    async with pottery.sf.begin() as s:
        for table in (MemoryClearingRow, AgentMemoryRow):
            await s.execute(sa.update(table).values(vectors_of=MODEL, vectors_at=table.revision))
        for row in await s.scalars(sa.select(Item)):
            s.add(Vector(n=row.n, model=MODEL, vector=pack([1, 0] if row.user_id else [0, 1])))
    runtime = asking(pottery, await pottery.run())
    loop = asyncio.get_running_loop()
    joined = []

    def answer():
        asyncio.run_coroutine_threadsafe(_joined(pottery, runtime.context["thread_id"]), loop).result(timeout=10)
        joined.append(True)
        return [[1, 0]]

    monkeypatch.setattr(embedding.Client, "questions", lambda *args, **kw: SimpleNamespace(result=answer))
    hits = (await search(runtime, "oranges"))["results"]
    assert joined == [True]
    assert [hit["text"] for hit in hits] == [CLAY]


def test_a_timeout_reads_only_words_and_holds_no_connection_while_waiting(db, process, monkeypatch):
    from deerflow.agents.memory.backends.deermem import deer_mem

    m = process(embedding=SERVICE)
    fill(db, m)
    events = []
    original = deer_mem.rank_items

    def rank(*args, **kw):
        events.append("words")
        return original(*args, **kw)

    def ask(self, texts, within=1, *, source, deadline=None):
        assert within == 1
        events.append("sent")

        def result():
            assert m._storage._people.pool.engine.pool.checkedout() == 0
            events.append("expired")
            return None

        return SimpleNamespace(result=result)

    monkeypatch.setattr(deer_mem, "rank_items", rank)
    monkeypatch.setattr(embedding.Client, "questions", ask)
    assert ids(m.look_up("wheel", user_id=ANN)) == ["w"]
    assert events == ["sent", "expired", "words"]


def test_three_vector_reads_leave_the_next_reader_free_to_search_by_words(process, db, asked, monkeypatch):
    m = process(embedding={**SERVICE, "max_active": 3, "max_waiting": 0})
    fill(db, m)
    depth = 0
    original = m._storage.to_rank
    nested = []

    def read(**options):
        nonlocal depth
        depth += 1
        if depth <= 3:
            nested.append(ids(m.look_up("wheel", 1, user_id=ANN)))
        return original(**options)

    monkeypatch.setattr(m._storage, "to_rank", read)
    assert ids(m.look_up("wheel", 1, user_id=ANN)) == ["0"]
    assert nested == [["w"], ["0"], ["0"]]
    assert len(asked) == 3


@pytest.mark.parametrize("path", ["context", "one", "several"])
def test_admission_lasts_through_ranking(process, db, asked, monkeypatch, path):
    from deerflow.agents.memory.backends.deermem.deermem.core import mixed

    m = process(embedding={**SERVICE, "max_active": 1, "max_waiting": 0}, token_counting="char")
    fill(db, m)
    original = mixed.order
    during = []

    def rank(*args, **kwargs):
        with monkeypatch.context() as patch:
            patch.setattr(mixed, "order", original)
            during.append(ids(m.look_up("wheel", 1, user_id=ANN)))
        return original(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(mixed, "order", rank)
        if path == "context":
            text, _ = m.context_with_note(ANN, query="wheel")
            assert "Ticket 0" in text
        elif path == "one":
            assert ids(m.look_up("wheel", 1, user_id=ANN)) == ["0"]
        else:
            assert ids(m.search_memories("wheel", [MAIN], 1)) == ["0"]
    assert during == [["w"]]
    assert ids(m.look_up("wheel", 1, user_id=ANN)) == ["0"]
    assert asked == [(["wheel"], 1)] * 2


def test_start_reads_packed_bytes_in_one_statement_without_converting_to_hex(db, process, asked):
    memory = process(embedding=SERVICE, token_counting="char")
    fill(db, memory)
    with statements(memory._storage._people.pool.engine) as sql:
        _, note = memory.context_with_note(ANN, query="wheel")
    reads = [q for q, _ in sql if q.startswith("SELECT")]
    assert len(reads) == 2
    [selection] = [q for q in reads if "memory_item_vectors" in q]
    assert "hex(" not in selection.lower() and "encode(" not in selection.lower()
    assert {key for _, key, _, used in note["items"] if used} == {str(i) for i in range(9)} | {"w"}


def test_filtering_categories_does_not_hide_an_unfinished_memory(db, process, asked):
    m = process(embedding=SERVICE)
    keep(m, MAIN, [fact("x", "Marble", category="goal")])
    keep(m, OTHER, [fact("y", "Snow")])
    with db.sf.begin() as s:
        s.execute(sa.update(MemoryClearingRow).where(MemoryClearingRow.agent_name == "").values(vectors_of=MODEL))
        s.add(Vector(n=s.scalar(sa.select(Item.n).where(Item.id == "x")), model=MODEL, vector=pack([1, 0])))
    reader = m.read_by(MemoryReader(reads=(Readable(OWN, MAIN), Readable(OTHERS, MAIN))))
    assert m.search_memories("agate", [MAIN, OTHER], category="goal") == []
    assert reader.search("agate", user_id=ANN, category="goal") == []
    assert ids(m.search("agate", user_id=ANN, category="goal")) == ["x"]


def test_adjusting_capacity_resumes_an_interrupted_pass_and_preserves_finished_vectors(db, process, connection, service, monkeypatch):
    from test_memory_vectors import PERSON, configuration, drain, ready, saved

    from deerflow.agents.memory import database_storage, vectors
    from deerflow.config.memory_config import MemoryConfig

    m = process()
    keep(m, MAIN, [fact(str(i), f"Envelope {i}") for i in range(30)])
    _, database = configuration(db)
    config = MemoryConfig()
    monkeypatch.setattr(m._config, "embedding_settings", lambda: database_storage.embedding_settings(config, database))
    assert vectors._worker(config, database) is None
    assert not m.search("postage", user_id=ANN) and not service.calls

    config = MemoryConfig(backend_config={"embedding": SERVICE})
    worker = vectors._worker(config, database)
    worker.step(connection)
    worker.close()
    partial = saved(db)
    assert 0 < len(partial) < 30 and not ready(db, PERSON, EmbeddingConfig(**SERVICE))
    assert not m.search("postage", user_id=ANN)

    config = MemoryConfig(backend_config={"embedding": {**SERVICE, "max_active": 2, "max_waiting": 1}})
    drain(vectors._worker(config, database), connection)
    finished = saved(db)
    assert len(finished) == 30 and partial.items() <= finished.items()
    assert sum(map(len, service.calls)) == 31
    assert ready(db, PERSON, EmbeddingConfig(**SERVICE)) and m.search("postage", user_id=ANN)

    count = len(service.calls)
    config = MemoryConfig(enabled=False, backend_config={"embedding": SERVICE})
    assert vectors._worker(config, database) is None
    assert not m.search("postage", user_id=ANN)
    assert len(service.calls) == count and saved(db) == finished
    config = MemoryConfig(backend_config={"embedding": SERVICE})
    drain(vectors._worker(config, database), connection)
    assert len(service.calls) == count and saved(db) == finished
    m.update_fact("0", "Letter", user_id=ANN)
    assert len(saved(db)) == 29 and not ready(db, PERSON, EmbeddingConfig(**SERVICE))
    drain(vectors._worker(config, database), connection)
    assert ready(db, PERSON, EmbeddingConfig(**SERVICE)) and service.calls[count:] == [["Letter"]]


def test_cached_manager_follows_operator_changes_without_reset(db, process, monkeypatch):
    from deerflow.agents.memory import database_storage
    from deerflow.config import app_config
    from deerflow.config.memory_config import MemoryConfig

    cfg = SimpleNamespace(memory=MemoryConfig(backend_config={"embedding": SERVICE}), database=SimpleNamespace(backend="sqlite"))

    for name in vars(app_config):
        if name.startswith("_app_config"):
            monkeypatch.setattr(app_config, name, getattr(app_config, name))
    app_config.set_app_config(cfg)
    peek = app_config.peek_loaded_app_config

    def installed(*, use_runtime_override=True):
        assert not use_runtime_override
        return peek(use_runtime_override=False)

    monkeypatch.setattr(app_config, "peek_loaded_app_config", installed)
    monkeypatch.setattr(manager, "get_memory_config", lambda: cfg.memory)
    original = process(embedding=SERVICE)
    fill(db, original)
    monkeypatch.setattr(database_storage, "storage_hook", lambda m: {"make_storage": lambda _: original._storage})
    for attr in ("_memory_manager", "_memory_judge_signature", "_failed_build", "_backends_cache"):
        monkeypatch.setattr(manager, attr, None)
    monkeypatch.setattr(manager, "resolve_deermem_storage_path", lambda _: original._config.storage_path)
    monkeypatch.setattr(manager, "_host_default_llm", lambda: object())
    calls = []
    locked = []

    def ask(self, texts, within=1, *, source, deadline=None):
        locked.append(app_config._publish_lock.locked())
        calls.append(str(self._config.url))

        def result():
            assert not app_config._publish_lock.locked()
            return [[1, 0]]

        return SimpleNamespace(result=result)

    monkeypatch.setattr(embedding.Client, "questions", ask)
    m = manager.get_memory_manager()
    try:
        for options in (SERVICE, None, {**SERVICE, "url": "http://new.invalid"}):
            cfg.memory = MemoryConfig(backend_config={"embedding": options} if options else {})
            for answer in (m.search("wheel", user_id=ANN), m.search_memories("wheel", [MAIN])):
                assert ids(answer)[0] == ("0" if options else "w")
            m.context_with_note(ANN, query="wheel")
        assert calls == ["http://model.invalid/"] * 3 + ["http://new.invalid/"] * 3

        def remove_service(user_id):
            assert not app_config._publish_lock.locked()
            app_config.set_app_config(SimpleNamespace(memory=MemoryConfig(), database=cfg.database))
            return True

        monkeypatch.setattr(m._storage, "keeps_items_of", remove_service)
        assert ids(m.search_memories("wheel", [MAIN])) == ["w"]
        assert len(calls) == 6
        assert locked == [True] * 6
    finally:
        m.close()
