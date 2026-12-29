"""What is left of people's items in the database when a custom agent or an account is deleted: nothing, and nothing comes back."""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from test_people_memory_in_rows import ANN, BEN, MAIN, add, clearing, release, texts
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template

from app.gateway.routers import agents as agent_routes
from app.gateway.routers import memory as memory_routes
from deerflow.agents.lead_agent import prompt
from deerflow.agents.memory import clearings as record
from deerflow.agents.memory import database_pool, database_storage
from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryCleared, MemoryOwnerGone, learning_from
from deerflow.agents.memory.database_pool import MemoryUnavailable, pool_of
from deerflow.agents.memory.manager import MemoryReader
from deerflow.config.database_config import DatabaseConfig
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence.memory_clearings import MemoryClearingPendingRow, MemoryClearingRow, MemoryClearings
from deerflow.persistence.memory_items import MemoryItemRow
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


def test_without_items_in_the_database_the_agents_are_not_asked_about(db, monkeypatch):
    monkeypatch.setattr("deerflow.persistence.agents.get_agent_store", lambda: pytest.fail("asked"))
    left_behind(db)
    with_record(db, lambda clearings: clearings.read(ANN, BAKER))
    assert pending(db) == 0 and clearing(db, BAKER).number == 1


@pytest.mark.parametrize("since", [timedelta(0), timedelta(minutes=11)], ids=["just now", "long ago"])
@pytest.mark.parametrize("made_by", ["page", "tool"])
def test_a_new_agent_of_that_name_starts_with_nothing(filled, db, monkeypatch, since, made_by):
    left_behind(db, since=since)
    made = []

    class Store:
        def owns(self, name, *, user_id):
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
        monkeypatch.setattr(record, "open_session_factory", lambda: object())
        monkeypatch.setattr(record, "run_on_engine_loop", lambda ask, timeout: with_record(db, lambda clearings: clearings.finish_deletion(ANN, BAKER)))
        runtime = SimpleNamespace(context={"agent_name": BAKER, "user_id": ANN}, tool_call_id="c")
        answer = setup_agent.func(soul="Bakes", description="Bread", runtime=runtime)
        assert "successfully" in answer.update["messages"][0].content

    monkeypatch.setattr(agent_routes, "get_agent_store", Store)
    monkeypatch.setattr(agent_routes, "load_agent_config", lambda *_a, **_k: None)
    monkeypatch.setattr(agent_routes, "_agent_config_to_response", lambda *_a, **_k: None)
    monkeypatch.setattr("deerflow.tools.builtins.setup_agent_tool.get_agent_store", Store)
    asyncio.run(page()) if made_by == "page" else tool()
    assert made == [[]] and texts(filled) == [TRAM] and pending(db) == 0


# --- an account -------------------------------------------------------------------------------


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
    release(db)
    assert texts(filled) == [] and rows_of(db)[0] == 2
    with pytest.raises(MemoryOwnerGone):
        filled.get_context(ANN)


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
    page.import_memory(memory_routes.imported_document(page, body), user_id=ANN)

    back = {fact["content"]: fact for fact in page.get_memory(user_id=ANN)["facts"]}
    assert back["The till is green"]["byHand"] is True and "byHand" not in back["Learned by the way"]
    assert [old["content"] for old in back["The till is green"]["earlier"]] == ["The till is grey"]
    # Who typed it is not taken from the file.
    assert back["The till is green"]["origin"]["kind"] == "import"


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
