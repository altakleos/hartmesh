"""What is left of people's items in the database when a custom agent or an account is deleted: nothing, and nothing comes back."""

import asyncio
import inspect
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from _agent_e2e_helpers import FakeToolCallingModel
from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import ValidationError
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from test_memory_item_rows import fact
from test_people_memory_in_rows import ANN, BEN, MAIN, SECRET, add, clearing, release, texts
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template

from app.gateway.routers import agents as agent_routes
from app.gateway.routers import memory as memory_routes
from deerflow.agents.lead_agent import prompt
from deerflow.agents.memory import clearings as record
from deerflow.agents.memory import database_pool, database_storage, reach
from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryCleared, MemoryOwnerGone, _normalize_fact, learning_from
from deerflow.agents.memory.database_pool import MemoryUnavailable, pool_of
from deerflow.agents.memory.manager import OTHERS, OWN, MemoryNotTheirs, MemoryReader, PersonMemoryName, Readable
from deerflow.agents.memory.tools import memory_add_tool
from deerflow.config import agents_config
from deerflow.config.database_config import DatabaseConfig
from deerflow.config.memory_config import MemoryConfig
from deerflow.config.paths import Paths
from deerflow.persistence import memory_clearings, memory_words
from deerflow.persistence.agents import AgentExistsError
from deerflow.persistence.agents.file import FileAgentStore
from deerflow.persistence.memory_clearings import MemoryClearingPendingRow, MemoryClearingRow, MemoryClearings
from deerflow.persistence.memory_items import MemoryItemRow, _columns, of_person
from deerflow.persistence.run.model import RunRow
from deerflow.tools.builtins.setup_agent_tool import setup_agent
from deerflow.utils.messages import ACCEPTED_AT_KEY, SENDER_KIND_KEY

BAKER = "baker"
RYE, TRAM = "Rye bread wants a warm oven", "Ann takes the tram"


@asynccontextmanager
async def on_loop(db):
    url = make_url(db.engine.url)
    engine = create_async_engine(url.set(drivername="sqlite+aiosqlite" if db.dialect == "sqlite" else "postgresql+asyncpg", query={}), poolclass=NullPool)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


def with_record(db, work):
    """Run *work* with the record of clearings, as the host does on its loop."""

    async def body():
        async with on_loop(db) as sf:
            return await work(MemoryClearings(sf))

    return asyncio.run(body())


@pytest.fixture
def filled(process):
    memory = process()
    add(memory, TRAM)
    add(memory, RYE, agent_name=BAKER)
    add(memory, RYE, user_id=BEN, agent_name=BAKER)
    return memory


@pytest.fixture
def agents(monkeypatch):
    """The agents that exist."""
    there = set()
    store = SimpleNamespace(owns=lambda name, *, user_id: (user_id, name) in there)
    monkeypatch.setattr("deerflow.persistence.agents.get_agent_store", lambda: store)
    return there


@pytest.fixture
def engine_loop(db, monkeypatch):
    """What a thread asks of the host's loop is answered from this database."""

    async def answer(ask):
        async with on_loop(db) as sf:
            monkeypatch.setattr(record, "open_session_factory", lambda: sf)
            return await ask()

    monkeypatch.setattr(record, "open_session_factory", lambda: object())
    monkeypatch.setattr(record, "run_on_engine_loop", lambda ask, timeout: asyncio.run(answer(ask)))


def left_behind(db, *, since=timedelta(minutes=11), name=BAKER):
    """A deletion that nobody ended."""
    began = datetime.now(UTC) - since
    with db.sf.begin() as session:
        session.add(MemoryClearingPendingRow(token="t", user_id=ANN, agent_name=name, started_at=began, renews=True))
    return began


def pending(db):
    with db.sf() as session:
        return session.scalar(sa.select(sa.func.count()).select_from(MemoryClearingPendingRow))


# --- a custom agent ---------------------------------------------------------------------------


def test_a_deleted_agents_items_go_and_no_earlier_reply_brings_them_back(filled, db):
    before = datetime.now(UTC)

    async def deleted(clearings):
        await clearings.confirm(await clearings.begin(ANN, BAKER, renews=True))

    with_record(db, deleted)
    assert texts(filled, BAKER) == [] and texts(filled) == [TRAM] and texts(filled, BAKER, BEN) == [RYE]
    row, main = clearing(db, BAKER), clearing(db)
    assert row.cleared_at >= before and row.number == 1 and main.one_cleared_at >= row.cleared_at and main.cleared_at is None
    # The text is not taken for one that is there already.
    assert add(filled, RYE) and RYE in texts(filled)


def test_a_deletion_that_was_not_made_keeps_everything(filled, db):
    async def refused(clearings):
        await clearings.withdraw(await clearings.begin(ANN, BAKER, renews=True))

    with_record(db, refused)
    assert texts(filled, BAKER) == [RYE] and clearing(db).one_cleared_at is None


def test_another_change_that_counts_as_a_clearing_takes_no_items(filled, db):
    async def imported(clearings):
        await clearings.confirm(await clearings.begin(ANN, BAKER))

    with_record(db, imported)
    assert texts(filled, BAKER) == [RYE]


@pytest.mark.parametrize("there", [False, True], ids=["gone", "still there"])
def test_a_deletion_left_half_way_is_finished_by_the_next_reader_if_the_agent_is_gone(filled, db, agents, there):
    if there:
        agents.add((ANN, BAKER))
    began = left_behind(db)
    age(db, RYE)
    with_record(db, lambda clearings: clearings.read(ANN, BAKER))
    assert texts(filled, BAKER) == ([RYE] if there else []) and pending(db) == 0
    assert clearing(db, BAKER).cleared_at == began
    assert (clearing(db).one_cleared_at is None) is there


def test_if_nobody_can_say_whether_the_agent_is_there_nothing_is_decided(filled, db, monkeypatch):
    def unreachable():
        raise OSError("away")

    monkeypatch.setattr("deerflow.persistence.agents.get_agent_store", unreachable)
    left_behind(db)
    with pytest.raises(OSError):
        with_record(db, lambda clearings: clearings.read(ANN, BAKER))
    assert pending(db) == 1 and texts(filled, BAKER) == [RYE]


@pytest.mark.parametrize("ends", ["made", "refused", "made and there is a new one"])
def test_a_deletion_that_a_reader_answered_for_still_does_its_work(filled, db, agents, monkeypatch, ends):
    agents.add((ANN, BAKER))

    async def body():
        async with on_loop(db) as sf:
            monkeypatch.setattr(record, "open_session_factory", lambda: sf)

            async def delete():
                async with sf.begin() as session:
                    await session.execute(sa.update(MemoryClearingPendingRow).values(started_at=datetime.now(UTC) - timedelta(minutes=11)))
                await MemoryClearings(sf).read(ANN, BAKER)
                if ends == "made":
                    agents.clear()
                return ends != "refused"

            async def was_made(outcome):
                return outcome

            await record.change_recorded(ANN, BAKER, delete, was_made, renews=True)

    asyncio.run(body())
    assert pending(db) == 0 and texts(filled, BAKER) == ([] if ends == "made" else [RYE])
    assert (clearing(db, BAKER).one_cleared_at is not None) is (ends == "made")
    assert texts(filled) == [TRAM] and texts(filled, BAKER, BEN) == [RYE]


def test_without_items_in_the_database_the_agents_are_not_asked_about(db, monkeypatch):
    monkeypatch.setattr("deerflow.persistence.agents.get_agent_store", lambda: pytest.fail("asked"))
    left_behind(db)
    with_record(db, lambda clearings: clearings.read(ANN, BAKER))
    assert pending(db) == 0 and clearing(db, BAKER).number == 1


@pytest.mark.parametrize("since", [timedelta(0), timedelta(minutes=11)], ids=["just now", "long ago"])
@pytest.mark.parametrize("made_by", ["page", "tool"])
def test_a_new_agent_of_that_name_starts_with_nothing(filled, db, engine_loop, monkeypatch, since, made_by):
    left_behind(db, since=since)
    made = []

    class Store:
        def exists(self, name, *, user_id):
            return False

        def get(self, name, *, user_id):
            raise FileNotFoundError(name)

        def create(self, name, *_args, user_id):
            made.append(texts(filled, name, user_id))

        update = create

    async def page():
        async with on_loop(db) as sf:
            monkeypatch.setattr(record, "open_session_factory", lambda: sf)
            body = agent_routes.AgentCreateRequest(name=BAKER, soul="Bakes")
            await agent_routes._persist_new_agent(body, BAKER, ANN)

    def tool():
        accepted(db, "making")
        runtime = SimpleNamespace(context={"agent_name": BAKER, "user_id": ANN, "thread_id": "making"}, tool_call_id="c")
        answer = setup_agent.func(soul="Bakes", description="Bread", runtime=runtime)
        assert "successfully" in answer.update["messages"][0].content

    monkeypatch.setattr(agent_routes, "get_agent_store", Store)
    monkeypatch.setattr(agent_routes, "load_agent_config", lambda *_a, **_k: None)
    monkeypatch.setattr(agent_routes, "_agent_config_to_response", lambda *_a, **_k: None)
    monkeypatch.setattr("deerflow.tools.builtins.setup_agent_tool.get_agent_store", Store)
    asyncio.run(page()) if made_by == "page" else tool()
    assert made == [[]] and texts(filled) == [TRAM] and pending(db) == 0


def a_run(memory, *, run=None, agent_name=BAKER, **more):
    own = PersonMemoryName(ANN, agent_name)
    return memory.read_by(MemoryReader(reads=(Readable(OWN, own), Readable(OTHERS, own)), run=run, **more))


def accepted(db, run, ahead=timedelta(0), thread=None):
    with db.sf.begin() as session:
        session.add(RunRow(run_id=run, thread_id=thread or run, user_id=ANN, status="success", created_at=datetime.now(UTC) + ahead))


def age(db, text):
    """This item is from long before."""
    with db.sf.begin() as session:
        session.execute(sa.update(MemoryItemRow).where(MemoryItemRow.text == text).values(made_at=datetime.now(UTC) - timedelta(days=1)))


def delete_agent(db):
    async def deleted(clearings):
        await clearings.confirm(await clearings.begin(ANN, BAKER, renews=True))

    with_record(db, deleted)


@pytest.mark.parametrize("under_way", [False, True], ids=["done", "under way"])
def test_words_that_are_made_while_an_agent_is_deleted_bring_nothing_back(filled, db, monkeypatch, under_way):
    with db.sf.begin() as session:
        session.execute(sa.update(MemoryItemRow).values(words="", cutter=""))
    cut, pool = memory_words.stored_words, filled._storage._people.pool

    def deleted_meanwhile(text):
        if under_way:
            with_record(db, lambda clearings: clearings.begin(ANN, BAKER, renews=True))
        else:
            delete_agent(db)
        return cut(text)

    monkeypatch.setattr(memory_words, "stored_words", deleted_meanwhile)
    memory_words._store(of_person(ANN, BAKER), lambda work, *, write: pool.write(work) if write else pool.read(work))
    with db.sf() as session:
        left = {(row.user_id, row.agent_name): row.words for row in session.scalars(sa.select(MemoryItemRow))}
    # Until the deletion is answered the item is there, for nobody to see, and it can still come back.
    assert left == {(ANN, ""): "", (BEN, BAKER): "", **({(ANN, BAKER): cut(RYE)} if under_way else {})}


WRITES = {
    "adds": lambda run, _id: run.add_item(SECRET, agent_name=BAKER, user_id=ANN),
    "changes": lambda run, id_: run.change_item(id_, SECRET, agent_name=BAKER, user_id=ANN),
    "removes": lambda run, id_: run.remove_item(id_, agent_name=BAKER, user_id=ANN),
}


@pytest.mark.parametrize("writes", WRITES)
@pytest.mark.parametrize("items", [True, False], ids=["with items", "without"])
def test_a_run_of_a_deleted_agent_writes_nothing_that_a_new_agent_of_that_name_finds(filled, db, writes, items):
    accepted(db, "old")
    id_ = filled.get_memory(user_id=ANN, agent_name=BAKER)["facts"][0]["id"]
    if not items:
        filled.delete_fact(id_, user_id=ANN, agent_name=BAKER)
    old = a_run(filled, run="old")
    delete_agent(db)
    with pytest.raises(MemoryNotTheirs, match="its agent was deleted"):
        WRITES[writes](old, id_)
    with_record(db, lambda clearings: clearings.finish_deletion(ANN, BAKER, datetime.now(UTC)))
    assert texts(filled, BAKER) == [] and texts(filled) == [TRAM]
    # What the new agent's runs learn is its own.
    accepted(db, "new")
    a_run(filled, run="new").add_item(RYE, agent_name=BAKER, user_id=ANN)
    assert texts(filled, BAKER) == [RYE]
    with pytest.raises(MemoryNotTheirs):
        WRITES["adds"](old, id_)


def test_what_a_deleted_agents_run_learned_late_is_not_stored_either(filled, db):
    said = [HumanMessage("I keep bees", additional_kwargs={ACCEPTED_AT_KEY: datetime.now(UTC).isoformat()}), AIMessage("Noted")]
    delete_agent(db)
    with_record(db, lambda clearings: clearings.finish_deletion(ANN, BAKER, datetime.now(UTC)))
    with learning_from(said, BAKER), pytest.raises(MemoryCleared):
        filled.create_fact(SECRET, user_id=ANN, agent_name=BAKER)
    assert texts(filled, BAKER) == []


@pytest.mark.parametrize("writes", WRITES)
@pytest.mark.parametrize("since", [timedelta(0), timedelta(minutes=11)], ids=["just now", "long ago"])
def test_while_nobody_has_said_how_a_deletion_ended_the_runs_from_before_it_store_nothing(filled, db, writes, since):
    """What such a run stored would outlast the deletion, and the person's other chats would be given it."""
    id_ = filled.get_memory(user_id=ANN, agent_name=BAKER)["facts"][0]["id"]
    accepted(db, "running", ahead=-timedelta(minutes=12))
    left_behind(db, since=since)
    with pytest.raises(MemoryNotTheirs, match="its agent was deleted"):
        WRITES[writes](a_run(filled, run="running"), id_)
    with db.sf() as session:
        assert session.scalars(sa.select(MemoryItemRow.text).where(MemoryItemRow.user_id == ANN, MemoryItemRow.agent_name == BAKER)).all() == [RYE]
    # Nobody else is held up.
    a_run(filled, run="running", agent_name=None).add_item(SECRET, agent_name=None, user_id=ANN)
    assert SECRET in texts(filled)


def test_while_a_memory_is_only_cleared_a_run_still_stores(filled, db):
    accepted(db, "running", ahead=-timedelta(minutes=1))
    with db.sf.begin() as session:
        session.add(MemoryClearingPendingRow(token="t", user_id=ANN, agent_name=BAKER, started_at=datetime.now(UTC), renews=False))
    WRITES["adds"](a_run(filled, run="running"), None)
    assert SECRET in texts(filled, BAKER)


def test_nothing_is_learned_while_a_deletion_is_under_way(filled, db):
    left_behind(db, since=timedelta(0))
    said = [HumanMessage("I keep bees", additional_kwargs={ACCEPTED_AT_KEY: datetime.now(UTC).isoformat()})]
    with learning_from(said, BAKER), pytest.raises(MemoryCleared):
        filled._storage._learner(ANN, BAKER).add_item(SECRET, "context", 0.9, agent_name=BAKER, user_id=ANN)
    assert pending(db) == 1 and texts(filled, BAKER) == [RYE]


def test_a_new_agent_of_that_name_learns_and_its_owner_adds_to_it(filled, db):
    delete_agent(db)
    add(filled, RYE, agent_name=BAKER)
    said = [HumanMessage("I keep bees", additional_kwargs={ACCEPTED_AT_KEY: datetime.now(UTC).isoformat()})]
    with learning_from(said, BAKER):
        filled._storage._learner(ANN, BAKER).add_item(SECRET, "context", 0.9, agent_name=BAKER, user_id=ANN)
    assert sorted(texts(filled, BAKER)) == sorted([RYE, SECRET])


def test_a_run_that_waited_goes_by_when_it_was_accepted(filled, db):
    accepted(db, "waiting")
    delete_agent(db)
    with pytest.raises(MemoryNotTheirs):
        WRITES["adds"](a_run(filled, run="waiting"), None)


def test_a_message_from_before_the_deletion_counts_also_if_its_run_was_accepted_later(filled, db):
    sent = datetime.now(UTC)
    delete_agent(db)
    accepted(db, "late")
    with pytest.raises(MemoryNotTheirs):
        WRITES["adds"](a_run(filled, run="late", asked_at=sent), None)


def test_a_run_accepted_by_a_clock_that_is_ahead_is_no_later_than_the_deletion(filled, db):
    accepted(db, "old", ahead=timedelta(seconds=30))
    delete_agent(db)
    with pytest.raises(MemoryNotTheirs):
        WRITES["adds"](a_run(filled, run="old"), None)


def test_a_run_goes_on_with_a_memory_that_was_only_cleared(filled, db):
    accepted(db, "old")
    run = a_run(filled, run="old")
    filled._storage.clear_one(agent_name=BAKER, user_id=ANN)
    WRITES["adds"](run, None)
    assert texts(filled, BAKER) == [SECRET]


def test_the_main_chats_run_goes_on_when_an_agent_is_deleted(filled, db):
    accepted(db, "main")
    run = a_run(filled, run="main", agent_name=None)
    delete_agent(db)
    run.add_item(SECRET, agent_name=None, user_id=ANN)
    assert sorted(texts(filled)) == sorted([TRAM, SECRET])


@pytest.mark.parametrize(("asked", "stored"), [(None, False), (timedelta(minutes=-1), False), (timedelta(minutes=1), True)], ids=["unknown", "before", "after"])
def test_a_run_without_a_record_goes_by_its_message(filled, db, asked, stored):
    delete_agent(db)
    run = a_run(filled, run="unrecorded", asked_at=asked and datetime.now(UTC) + asked)
    if stored:
        WRITES["adds"](run, None)
    else:
        with pytest.raises(MemoryNotTheirs):
            WRITES["adds"](run, None)
    assert texts(filled, BAKER) == ([SECRET] if stored else [])


def test_a_run_says_which_one_it_is_and_when_it_was_asked(filled, monkeypatch):
    monkeypatch.setattr(reach.memory, "get_memory_manager", lambda: filled)
    sent = datetime(2026, 5, 4, tzinfo=UTC)
    messages = [HumanMessage("Hello", additional_kwargs={ACCEPTED_AT_KEY: sent.isoformat()}), AIMessage("Yes?")]
    reader = reach.for_run_sync(SimpleNamespace(context={"thread_id": "t", "run_id": "r"}, state={"messages": messages}), user_id=ANN, agent_name=BAKER)._storage._reader
    assert (reader.run, reader.asked_at) == ("r", sent)
    reader = reach.for_run_sync(SimpleNamespace(context={}), user_id=ANN, agent_name=BAKER)._storage._reader
    assert (reader.run, reader.asked_at) == (None, None)


@pytest.mark.parametrize("knows", ["the record", "the messages", "both"])
@pytest.mark.parametrize("before", ["nothing", "an ended deletion", "a deletion that nobody ended"])
def test_what_is_said_while_an_agent_is_made_in_a_conversation_is_its_own(filled, db, engine_loop, monkeypatch, tmp_path, before, knows):
    """The run already has the new agent's name, and the conversation can have had runs before it."""
    monkeypatch.setattr(agents_config, "get_paths", lambda: Paths(base_dir=tmp_path))
    monkeypatch.setattr("deerflow.tools.builtins.setup_agent_tool.get_agent_store", FileAgentStore)
    monkeypatch.setattr(reach.memory, "get_memory_manager", lambda: filled)
    if before == "an ended deletion":
        delete_agent(db)
    elif before == "a deletion that nobody ended":
        left_behind(db, since=timedelta(minutes=2))
    asked = datetime.now(UTC)
    if knows != "the messages":
        accepted(db, "first", thread="making")
    said = [HumanMessage("I keep bees", additional_kwargs={ACCEPTED_AT_KEY: asked.isoformat()}, id="1"), AIMessage("Noted", id="2")]
    if before != "a deletion that nobody ended":
        with learning_from(said[:1], BAKER):
            filled._storage._learner(ANN, BAKER).add_item("Ann keeps bees", "context", 0.9, agent_name=BAKER, user_id=ANN)
    accepted(db, "second", thread="making" if knows != "the messages" else "elsewhere")

    def call(tool, id_, **args):
        return AIMessage("", tool_calls=[{"name": tool, "args": args, "id": id_}])

    model = FakeToolCallingModel(responses=[call("memory_add", "a", content="Ann bakes at night"), call("setup_agent", "b", soul="Bakes", description="Bread"), call("memory_add", "c", content="Ann sells on Fridays"), AIMessage("Done")])
    again = HumanMessage("Make it", additional_kwargs={ACCEPTED_AT_KEY: datetime.now(UTC).isoformat()} if knows != "the record" else {})
    context = {"agent_name": BAKER, "user_id": ANN, "thread_id": "making", "run_id": "second"}
    earlier = said if knows != "the record" else [HumanMessage("I keep bees")]
    state = create_agent(model, [memory_add_tool, setup_agent], context_schema=dict).invoke({"messages": [*earlier, again]}, context=context)

    assert FileAgentStore().owns(BAKER, user_id=ANN), state["messages"]
    learned = [] if before == "a deletion that nobody ended" else ["Ann keeps bees"]
    assert sorted(texts(filled, BAKER)) == sorted([*learned, "Ann bakes at night", "Ann sells on Fridays"])
    # And what was said before it was made can still be learned afterwards.
    with learning_from(said[:1], BAKER):
        filled._storage._learner(ANN, BAKER).add_item(SECRET, "context", 0.9, agent_name=BAKER, user_id=ANN)
    assert SECRET in texts(filled, BAKER) and RYE not in texts(filled, BAKER)


def test_a_clock_that_is_ahead_does_not_hold_up_the_new_agent(filled, db):
    accepted(db, "old", ahead=timedelta(hours=1))
    delete_agent(db)
    with pytest.raises(MemoryNotTheirs):
        WRITES["adds"](a_run(filled, run="old"), None)
    with_record(db, lambda clearings: clearings.finish_deletion(ANN, BAKER, datetime.now(UTC)))
    accepted(db, "new")
    WRITES["adds"](a_run(filled, run="new"), None)
    assert texts(filled, BAKER) == [SECRET]


def test_if_nobody_can_say_when_the_making_began_nothing_is_removed(filled, db, engine_loop):
    record.deletion_ended_sync(ANN, BAKER, SimpleNamespace(context={}, state={"messages": [HumanMessage("Make it")]}))
    assert texts(filled, BAKER) == [RYE]


def test_a_reader_that_ends_an_old_deletion_leaves_what_a_new_agent_is_taught_meanwhile(filled, db, agents):
    left_behind(db, since=timedelta(minutes=11))
    age(db, RYE)
    accepted(db, "making", ahead=-timedelta(minutes=5))
    making = a_run(filled, run="making")
    making.add_item(SECRET, agent_name=BAKER, user_id=ANN)
    with_record(db, lambda clearings: clearings.read(ANN, BAKER))
    making.add_item("Ann bakes at night", agent_name=BAKER, user_id=ANN)
    assert sorted(texts(filled, BAKER)) == sorted([SECRET, "Ann bakes at night"])


def test_a_new_agent_finds_nothing_that_was_left_there_in_any_other_way(filled, db):
    with_record(db, lambda clearings: clearings.finish_deletion(ANN, BAKER, datetime.now(UTC)))
    assert texts(filled, BAKER) == [] and texts(filled) == [TRAM] and texts(filled, BAKER, BEN) == [RYE]
    # Nothing says that an agent was deleted, or when.
    row = clearing(db, BAKER)
    assert (row.number, row.cleared_at, row.one_cleared_at, clearing(db).one_cleared_at) == (0, None, None, None)


def test_what_a_synth_of_that_name_remembers_stays(filled, db):
    with db.sf.begin() as session:
        session.add(MemoryItemRow(instance_id=BAKER, user_id="", agent_name="", **_columns(_normalize_fact(fact(1), scope={}), datetime.now(UTC), {})))
        session.add(MemoryItemRow(instance_id=BAKER, user_id=ANN, agent_name="", **_columns(_normalize_fact(fact(2), scope={}), datetime.now(UTC), {})))
    delete_agent(db)
    with_record(db, lambda clearings: clearings.finish_deletion(ANN, BAKER, datetime.now(UTC)))
    with db.sf() as session:
        assert session.scalar(sa.select(sa.func.count()).select_from(MemoryItemRow).where(MemoryItemRow.instance_id == BAKER)) == 2


@pytest.mark.parametrize("folder", ["agents", "users/ann/agents"], ids=["shared", "own"])
def test_an_agent_whose_name_is_refused_to_a_new_one_keeps_its_memory(filled, db, monkeypatch, tmp_path, folder):
    monkeypatch.setattr(agents_config, "get_paths", lambda: Paths(base_dir=tmp_path))
    monkeypatch.setattr(agent_routes, "get_agent_store", FileAgentStore)
    (there := tmp_path / folder / BAKER).mkdir(parents=True)
    (there / "config.yaml").write_text(f"name: {BAKER}\n", encoding="utf-8")

    async def body():
        async with on_loop(db) as sf:
            monkeypatch.setattr(record, "open_session_factory", lambda: sf)
            with pytest.raises(AgentExistsError):
                await agent_routes._persist_new_agent(agent_routes.AgentCreateRequest(name=BAKER, soul="Bakes"), BAKER, ANN)

    asyncio.run(body())
    assert texts(filled, BAKER) == [RYE]


class Killed(BaseException):
    """Nothing after it is run, as when the process ends."""


@pytest.mark.parametrize("fails", ["at once", "never", "and the process ends"])
def test_a_shared_agent_that_cannot_be_deleted_keeps_what_it_remembers(filled, db, monkeypatch, tmp_path, fails):
    monkeypatch.setattr(agents_config, "get_paths", lambda: Paths(base_dir=tmp_path))
    monkeypatch.setattr(agent_routes, "get_agent_store", FileAgentStore)
    monkeypatch.setattr("deerflow.persistence.agents.get_agent_store", FileAgentStore)
    monkeypatch.setattr(agent_routes, "_require_agents_api_enabled", lambda: None)
    monkeypatch.setattr(agent_routes, "get_effective_user_id", lambda: ANN)
    (there := tmp_path / "agents" / BAKER).mkdir(parents=True)
    (there / "config.yaml").write_text(f"name: {BAKER}\n", encoding="utf-8")
    age(db, RYE)

    def settle(**_who):
        if fails == "and the process ends":
            raise Killed
        if fails == "at once":
            raise TimeoutError("a save does not end")

    monkeypatch.setattr(agent_routes, "get_memory_manager", lambda: SimpleNamespace(settle_writes=settle, cancel_by_agent=lambda **_who: 0))

    async def body():
        async with on_loop(db) as sf:
            monkeypatch.setattr(record, "open_session_factory", lambda: sf)
            try:
                await inspect.unwrap(agent_routes.delete_agent)(BAKER, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace())))
            except HTTPException as error:
                return error.status_code
            except Killed:
                return None

    assert asyncio.run(body()) == {"at once": 500, "never": 409, "and the process ends": None}[fails]
    with db.sf.begin() as session:
        session.execute(sa.update(MemoryClearingPendingRow).values(started_at=datetime.now(UTC) - timedelta(minutes=11)))
    with_record(db, lambda clearings: clearings.read(ANN, BAKER))
    assert texts(filled, BAKER) == [RYE] and pending(db) == 0
    assert add(filled, SECRET, agent_name=BAKER) and SECRET in texts(filled, BAKER)


def test_a_deletion_whose_end_cannot_be_stored_is_ended_by_a_reader(filled, db, agents, monkeypatch):
    agents.add((ANN, BAKER))
    age(db, RYE)

    def failing(*_args):
        raise sa.exc.OperationalError("", {}, Exception("the disk is full"))

    async def body():
        async with on_loop(db) as sf:
            monkeypatch.setattr(record, "open_session_factory", lambda: sf)

            async def delete():
                agents.clear()
                return True

            async def was_made(outcome):
                return outcome

            with monkeypatch.context() as patched:
                patched.setattr("deerflow.persistence.memory_items.forget_agent", failing)
                await record.change_recorded(ANN, BAKER, delete, was_made, renews=True)

    asyncio.run(body())
    # Hidden from every other chat until then.
    main = filled.read_by(MemoryReader(reads=(Readable(OWN, PersonMemoryName(ANN)), Readable(OTHERS, PersonMemoryName(ANN)))))
    storage = main._storage
    assert pending(db) == 1 and [found["content"] for found in storage.found(storage.to_rank(agent_name="__default__", user_id=ANN))] == [TRAM]
    with db.sf.begin() as session:
        session.execute(sa.update(MemoryClearingPendingRow).values(started_at=datetime.now(UTC) - timedelta(minutes=11)))
    with_record(db, lambda clearings: clearings.read(ANN, BAKER))
    assert pending(db) == 0 and texts(filled, BAKER) == []


def test_an_agent_that_was_made_since_the_question_takes_its_items_with_it(filled, db, monkeypatch):
    """When the deletion was asked for there was none, so no record of it was begun."""
    monkeypatch.setattr(agent_routes, "_require_agents_api_enabled", lambda: None)
    monkeypatch.setattr(agent_routes, "get_effective_user_id", lambda: ANN)
    store = SimpleNamespace(owns=lambda _name, *, user_id: False)
    monkeypatch.setattr(agent_routes, "get_agent_store", lambda: store)
    monkeypatch.setattr("deerflow.persistence.agents.get_agent_store", lambda: store)
    monkeypatch.setattr(agent_routes, "_delete_agent_with_memory_cancel", lambda _name, _user_id: "deleted")

    async def body():
        async with on_loop(db) as sf:
            monkeypatch.setattr(record, "open_session_factory", lambda: sf)
            await inspect.unwrap(agent_routes.delete_agent)(BAKER, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace())))

    asyncio.run(body())
    assert texts(filled, BAKER) == [] and texts(filled) == [TRAM] and clearing(db, BAKER).number == 1


@pytest.mark.parametrize("since", [None, timedelta(minutes=5)], ids=["unknown", "before the deletion"])
def test_a_new_agent_keeps_nothing_from_before_the_deletion_that_nobody_ended(filled, db, since):
    """Also what no run of the old one wrote, which only its time tells."""
    began = left_behind(db, since=timedelta(minutes=2))
    with db.sf.begin() as session:
        session.execute(sa.update(MemoryItemRow).values(made_at=began - timedelta(minutes=1)))
    add(filled, SECRET, agent_name=BAKER)
    with_record(db, lambda clearings: clearings.finish_deletion(ANN, BAKER, since and datetime.now(UTC) - since))
    assert texts(filled, BAKER) == [SECRET]


def test_the_end_of_a_deletion_is_recorded_although_nobody_waits_for_the_new_agent_any_more(monkeypatch):
    done, started = [], asyncio.Event()

    async def ended(_user_id, name, _since):
        started.set()
        await asyncio.sleep(0.05)
        done.append(name)

    async def body():
        body = agent_routes.AgentCreateRequest(name=BAKER, soul="Bakes")
        making = asyncio.create_task(agent_routes._persist_new_agent(body, BAKER, ANN))
        await asyncio.wait_for(started.wait(), 5)
        making.cancel()
        with pytest.raises(asyncio.CancelledError):
            await making

    monkeypatch.setattr(agent_routes, "get_agent_store", lambda: SimpleNamespace(exists=lambda name, *, user_id: False))
    monkeypatch.setattr(agent_routes, "deletion_ended", ended)
    asyncio.run(body())
    assert done == [BAKER]


# --- an account -------------------------------------------------------------------------------


@pytest.mark.parametrize("act", ["begin", "record", "renew"])
def test_an_account_is_not_deleted_between_the_look_at_it_and_the_row(filled, db, monkeypatch, act):
    if db.dialect != "sqlite":
        pytest.skip("PostgreSQL holds the account's row")
    look, refused = memory_clearings._account_gone, []

    async def looked(session, user_id):
        gone = await look(session, user_id)
        with db.engine.connect() as other:
            other.exec_driver_sql("PRAGMA busy_timeout=50")
            try:
                other.exec_driver_sql("UPDATE users SET released_at = '2026-01-01 00:00:00' WHERE id = 'ann'")
            except sa.exc.OperationalError:
                refused.append(user_id)
        return gone

    monkeypatch.setattr(memory_clearings, "_account_gone", looked)
    with_record(db, lambda clearings: getattr(clearings, act)(ANN, BAKER))
    assert refused == [ANN]


def rows_of(db, user_id=ANN):
    with db.sf() as session:
        count = sa.select(sa.func.count())
        return tuple(session.scalar(count.select_from(row).where(row.user_id == user_id)) for row in (MemoryItemRow, MemoryClearingRow, MemoryClearingPendingRow))


def without_rows(db):
    """The account is deleted, and so are its rows."""
    release(db)
    with db.sf.begin() as session:
        session.execute(sa.delete(MemoryClearingRow).where(MemoryClearingRow.user_id == ANN))


@pytest.mark.parametrize(
    "act",
    [
        lambda memory: memory.clear_memory(user_id=ANN),
        lambda memory: memory._storage.clear_one(agent_name=BAKER, user_id=ANN),
        lambda memory: memory._storage.settle_writes(user_id=ANN),
    ],
    ids=["all", "one", "settle"],
)
def test_nothing_makes_a_row_for_a_deleted_account(filled, db, act):
    without_rows(db)
    act(filled)
    assert rows_of(db)[1] == 0 and texts(filled, BAKER, BEN) == [RYE]


def test_clearing_still_takes_the_items_of_a_deleted_account(filled, db):
    without_rows(db)
    filled._storage.clear_one(agent_name=BAKER, user_id=ANN)
    assert rows_of(db)[0] == 1
    filled.clear_memory(user_id=ANN)
    assert rows_of(db) == (0, 0, 0)


@pytest.mark.parametrize("ended_by", ["its end", "the next reader"])
def test_the_record_makes_no_row_for_a_deleted_account(filled, db, agents, ended_by):
    left_behind(db, name="helper")
    without_rows(db)

    async def ask(clearings):
        await clearings.record(ANN)
        await clearings.renew(ANN, BAKER)
        await clearings.withdraw(await clearings.begin(ANN, BAKER, renews=True))
        await clearings.begin(ANN, BAKER)
        await (clearings.confirm("t") if ended_by == "its end" else clearings.read(ANN, "helper"))

    with_record(db, ask)
    assert rows_of(db)[1:] == (0, 0)


def test_nothing_is_read_of_a_deleted_account_while_its_rows_are_there(filled, db):
    assert filled.get_context(ANN)
    tram, rye = (filled.get_memory(user_id=ANN, agent_name=agent)["facts"][0]["id"] for agent in (None, BAKER))
    release(db)
    assert texts(filled) == [] and rows_of(db)[0] == 2
    with pytest.raises(MemoryOwnerGone):
        filled.get_context(ANN)
    storage, main = filled._storage, PersonMemoryName(ANN)
    run = filled.read_by(MemoryReader(reads=(Readable(OWN, main), Readable(OTHERS, main))))._storage
    for read in (
        lambda: run.to_rank(agent_name="__default__", user_id=ANN),
        lambda: storage.read_item(tram, agent_name="__default__", user_id=ANN),
        lambda: run.read_item(f"{rye}@{BAKER}", agent_name="__default__", user_id=ANN),
        lambda: storage.page(before=None, search=None, limit=5, agent_name="__default__", user_id=ANN),
        lambda: storage.page(before=None, search="tram", limit=5, agent_name="__default__", user_id=ANN),
    ):
        with pytest.raises(MemoryOwnerGone):
            read()


# --- one process ------------------------------------------------------------------------------


def test_what_failed_after_the_change_does_not_say_that_nothing_is_stored(filled, monkeypatch):
    fact_id = add(filled, "Old")

    def unreachable(*_args, **_kwargs):
        raise MemoryUnavailable("away")

    whole = type(filled).get_memory
    monkeypatch.setattr(type(filled), "get_memory", unreachable)
    for change in (
        lambda: filled.create_fact("New", user_id=ANN),
        lambda: filled.update_fact(fact_id, content="Newer", user_id=ANN),
        lambda: filled.delete_fact(fact_id, user_id=ANN),
    ):
        with pytest.raises(MemoryUnavailable) as failed:
            change()
        assert failed.value.nothing_stored is False
    monkeypatch.setattr(type(filled), "get_memory", whole)
    assert texts(filled) == [TRAM, "New"]


def test_a_pool_is_closed_by_the_last_who_uses_it(db):
    url = db.engine.url.render_as_string(hide_password=False)
    storages = [database_storage.DatabaseMemoryStorage(database_storage_config(), pool_of(url, for_storage=True)) for _ in range(2)]
    first, second = storages
    first.close()
    first.close()  # Once more is not once for the other.
    assert second.load(**MAIN)["facts"] == []
    second.close()
    with pytest.raises(MemoryUnavailable):
        second.load(**MAIN)
    assert url not in database_pool._pools


def database_storage_config():
    from deerflow.agents.memory.backends.deermem.deermem.config import DeerMemConfig

    return DeerMemConfig(retrieval_adapter="")


@pytest.mark.parametrize(("backend", "settings", "told"), [("memory", {}, 1), ("sqlite", {}, 0), ("sqlite", {"storage_class": "shop.OwnStorage"}, 0)])
def test_the_log_says_once_that_the_settings_keep_people_in_files(monkeypatch, caplog, tmp_path, backend, settings, told):
    database = DatabaseConfig(backend=backend, sqlite_dir=str(tmp_path))
    monkeypatch.setattr(database_storage, "PEOPLE_MOVED", True)
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(database=database))
    database_storage._say_files.cache_clear()
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            database_storage.storage_hook(MemoryConfig(backend_config=settings))
    assert sum("kept in files" in message for message in caplog.messages) == told


# --- a backup ---------------------------------------------------------------------------------


def test_a_backup_brings_back_old_texts_and_what_was_typed_by_hand(process, db):
    page = process().read_by(MemoryReader(person=True))
    by_hand = page.add_item("The till is grey", "context", 0.8, agent_name=None, user_id=ANN).item["id"]
    page.change_item(by_hand, "The till is green", None, None, agent_name=None, user_id=ANN)
    run = process()
    add(run, "Learned by the way")

    backup = memory_routes.memory_response(page.get_memory(user_id=ANN)).model_dump(mode="json", exclude_none=True)
    page.clear_memory(user_id=ANN)
    body = memory_routes.MemoryImportRequest(**backup)
    assert memory_routes._import_checked(backup) == body
    page.import_memory(memory_routes.imported_document(page, body), user_id=ANN)

    back = {fact["content"]: fact for fact in page.get_memory(user_id=ANN)["facts"]}
    assert back["The till is green"]["byHand"] is True and "byHand" not in back["Learned by the way"]
    assert [old["content"] for old in back["The till is green"]["earlier"]] == ["The till is grey"]
    # Who typed it is not taken from the file.
    assert back["The till is green"]["origin"]["kind"] == "import"


def test_an_imported_item_is_from_no_time_to_come(process):
    page, before = process().read_by(MemoryReader(person=True)), datetime.now(UTC)
    times = {"old": "2024-03-01T00:00:00Z", "new": "2999-03-01T00:00:00Z"}
    page.import_memory({"facts": [{"id": key, "content": key, "createdAt": time, "updatedAt": time} for key, time in times.items()]}, user_id=ANN)
    made = {fact["content"]: fact["createdAt"] for fact in page.get_memory(user_id=ANN)["facts"]}
    assert made["old"] == times["old"] and before <= datetime.fromisoformat(made["new"]) <= datetime.now(UTC)


@pytest.mark.parametrize(("field", "value"), [("byHand", "yes"), ("byHand", 1), ("earlier", "Milk"), ("earlier", [{"content": "Milk"}, "Milk"])])
def test_an_import_says_which_part_of_a_fact_is_wrong_and_a_page_shows_the_rest(field, value):
    fact = {"id": "f", "content": "Tea", field: value}
    with pytest.raises(ValidationError, match=f"{field} must be"):
        memory_routes.MemoryImportRequest(facts=[fact])
    with pytest.raises(RequestValidationError) as failure:
        memory_routes._import_checked({"facts": [{"id": "first", "content": "Coffee"}, fact]})
    assert failure.value.errors()[0]["loc"] == ("body", "facts", 1, field)
    assert memory_routes.memory_response({"facts": [fact]}).facts[0].model_dump(exclude_none=True).keys().isdisjoint({field})


def test_files_are_given_nothing_they_have_no_place_for():
    body = memory_routes.MemoryImportRequest(facts=[{"id": "f", "content": "Tea", "byHand": True, "earlier": [{"content": "Milk"}]}])
    given = memory_routes.imported_document(SimpleNamespace(shows_items=False), body)["facts"][0]
    assert given["content"] == "Tea" and not {"byHand", "earlier"} & given.keys()


# --- what a run is told -----------------------------------------------------------------------


def test_a_synth_is_not_told_of_facts_that_were_chosen(monkeypatch):
    monkeypatch.setattr(database_storage, "storage_hook", lambda _memory: {"make_storage": object()})
    config = SimpleNamespace(memory=MemoryConfig(mode="tool"))
    assert "that were chosen" in prompt._build_memory_tool_section(app_config=config)
    assert "that were chosen" not in prompt._build_memory_tool_section(app_config=config, of_synth=True)


def test_a_save_on_its_way_ends_with_the_agent(filled, db):
    said = [HumanMessage(content=RYE, additional_kwargs={ACCEPTED_AT_KEY: datetime.now(UTC).isoformat(), SENDER_KIND_KEY: "person"}), AIMessage(content="Noted", additional_kwargs={ACCEPTED_AT_KEY: datetime.now(UTC).isoformat()})]

    async def deleted(clearings):
        await clearings.confirm(await clearings.begin(ANN, BAKER, renews=True))

    with_record(db, deleted)
    with learning_from(said, BAKER), pytest.raises(MemoryCleared):
        filled._storage.apply_changes({"upserts": [{"id": "late", "content": RYE}]}, agent_name=BAKER, user_id=ANN)
    assert texts(filled, BAKER) == []
