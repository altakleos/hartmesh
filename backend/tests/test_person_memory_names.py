"""A person's memories in a service that keeps each under a name: clearing one gives it a new name.

An invented backend and mem0's stand-in are asked the same things. Both can store late, as a
service that works after the call has returned, and can refuse to remove.
"""

from __future__ import annotations

import asyncio
import inspect
import itertools
import json
import logging
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import sqlalchemy as sa
from _named_memory_backend import NamedMemoryBackend
from fastapi import HTTPException
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_memory_clearing_records import url as url

from app.gateway import account_export
from app.gateway.message_times import stamp_accepted
from app.gateway.routers import agents as agent_routes
from app.gateway.routers import memory as memory_routes
from deerflow.agents.lead_agent.prompt import _get_memory_context
from deerflow.agents.memory import manager as manager_module
from deerflow.agents.memory import reach, tools
from deerflow.agents.memory.clearings import clearing_for_flush
from deerflow.agents.memory.manager import MemoryManager, MemoryReadError
from deerflow.agents.memory.summarization_hook import memory_flush_hook
from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
from deerflow.agents.middlewares.summarization_middleware import SummarizationEvent
from deerflow.client import DeerFlowClient
from deerflow.config import memory_config
from deerflow.config.memory_config import MemoryConfig
from deerflow.config.paths import Paths
from deerflow.persistence import engine, models  # noqa: F401 -- register the application schema
from deerflow.persistence.agents.file import FileAgentStore
from deerflow.persistence.base import Base
from deerflow.persistence.memory_clearings import MemoryClearings
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.user_context import reset_current_user, set_current_user

ANN, BEN = "ann", "ben"
REQUEST = SimpleNamespace(state=SimpleNamespace(), headers={}, app=SimpleNamespace(state=SimpleNamespace()))
TEA, RUST, AUTUMN = "Drinks green tea", "Writes Rust", "Moves house in autumn"
INVENTED, MEM0, DEFAULT = "_named_memory_backend:NamedMemoryBackend", "mem0", "deermem"
both = pytest.mark.parametrize("kind", [INVENTED, MEM0])


class Invented:
    def __init__(self, office):
        self.store = office.backend().store

    def texts(self, text):
        return self.store.texts(text)

    def everything(self):
        return {record["content"] for records in self.store.kept.values() for record in records}

    def hold(self, on=True):
        self.store.hold = on

    def store_late(self):
        self.store.store_late()

    def refuse(self, on=True):
        self.store.refuse_all = on

    def put(self, text, content):
        self.store.kept.setdefault(text, []).append({"id": content, "content": content, "category": "context", "confidence": 1.0, "createdAt": "", "source": ""})

    @property
    def calls(self):
        return len(self.store.calls)


class Mem0:
    def __init__(self, standin):
        self.standin = standin

    def texts(self, text):
        return self.standin.texts(text)

    def everything(self):
        return {record["memory"] for record in self.standin.records}

    def hold(self, on=True):
        self.standin.hold = on

    def store_late(self):
        self.standin.store_late()

    def refuse(self, on=True):
        self.standin.refuse_all = on

    def put(self, text, content):
        self.standin.seed(content, user_id=text)

    @property
    def calls(self):
        return len(self.standin.calls)


class TodaysBackend(NamedMemoryBackend):
    """A backend that knows neither ``bind`` nor ``remove``, as one written before them."""

    bind, remove = MemoryManager.bind, MemoryManager.remove

    def clear_memory(self, *, user_id=None, agent_name=None):
        for text in [text for text in self.store.kept if text == user_id or text.startswith(f"{user_id}.")]:
            del self.store.kept[text]
        return {"facts": []}


class Office:
    """One installation, with the callers of a memory that the product has."""

    def __init__(self, sf, folder, monkeypatch):
        self.sf, self.folder, self.monkeypatch, self.statements = sf, folder, monkeypatch, []
        monkeypatch.setattr(engine, "_session_factory", sf)
        monkeypatch.setattr(engine, "_engine_loop", asyncio.get_running_loop())
        monkeypatch.setattr("deerflow.config.agents_config.get_paths", lambda: Paths(folder))
        self.agents = FileAgentStore()
        monkeypatch.setattr(agent_routes, "get_agent_store", lambda: self.agents)
        monkeypatch.setattr(agent_routes, "_require_agents_api_enabled", lambda: None)
        self.standin = None
        sa.event.listen(sf.kw["bind"].sync_engine, "before_cursor_execute", lambda *args: self.statements.append(args[2]))

    async def use(self, kind, **backend_config):
        """Change the backend, as a new configuration and a restart do."""
        if kind == MEM0 and self.standin is None:
            from _mem0_standin import Mem0StandIn

            self.standin = Mem0StandIn().install(self.monkeypatch)
        settings = {"storage_path": str(self.folder), **backend_config}
        self.monkeypatch.setattr(memory_config, "_memory_config", MemoryConfig(manager_class=kind, backend_config=settings))
        self.monkeypatch.setattr(manager_module, "_memory_manager", None)
        await asyncio.to_thread(self.backend)
        if kind == INVENTED:  # The service goes on when the installation is started again.
            self.kept = self.backend()._store = getattr(self, "kept", None) or self.backend().store
        self.service = Mem0(self.standin) if kind == MEM0 else Invented(self) if kind == INVENTED else None
        return self

    def backend(self):
        return manager_module._get_host_memory_manager()

    async def as_person(self, call, user=ANN):
        token = set_current_user(SimpleNamespace(id=user))
        try:
            return await call()
        finally:
            reset_current_user(token)

    async def route(self, name, *args, user=ANN, **kwargs):
        return await self.as_person(lambda: inspect.unwrap(getattr(memory_routes, name))(*args, REQUEST, **kwargs), user)

    async def say(self, text, agent=None, *, user=ANN, thread="desk"):
        [question] = stamp_accepted({"messages": [HumanMessage(content=text, id="q")]}, _now())["messages"]
        await self.hand_over([question, AIMessage(content="Noted.", id="a")], agent, user=user, thread=thread)

    async def hand_over(self, messages, agent=None, *, user=ANN, thread="desk"):
        runtime = SimpleNamespace(context={"thread_id": thread, "user_id": user, **({"agent_name": agent} if agent else {})})
        await MemoryMiddleware(agent_name=agent).aafter_agent({"messages": messages}, runtime)

    async def compact(self, text, agent=None, *, user=ANN):
        """Hand over what a compaction is about to take out, with the read that goes before it."""
        runtime = SimpleNamespace(context={"thread_id": "desk", "user_id": user, **({"agent_name": agent} if agent else {})})
        [question] = stamp_accepted({"messages": [HumanMessage(content=text, id="q")]}, _now())["messages"]
        messages = (question, AIMessage(content="Noted.", id="a"))
        clearing = await clearing_for_flush(runtime, agent)
        event = SummarizationEvent(messages_to_summarize=messages, preserved_messages=(), thread_id="desk", agent_name=agent, runtime=runtime, conversation=messages, clearing=lambda: clearing)
        await asyncio.to_thread(memory_flush_hook, event)

    async def prompt(self, agent=None, *, user=ANN):
        return await asyncio.to_thread(_get_memory_context, agent, user_id=user)

    async def search(self, query, agent=None, *, user=ANN):
        runtime = SimpleNamespace(context={"thread_id": "desk", "user_id": user, **({"agent_name": agent} if agent else {})})
        return json.loads(await asyncio.to_thread(tools.memory_search_tool.func, runtime, query))

    async def seen(self, agent=None, *, user=ANN):
        """What the person reads on the page; every other reader has to agree."""
        page = {fact.content for fact in (await self.route("get_memory", user=user, agent_name=agent)).facts}
        export = {fact["content"] for fact in (await account_export.memory_export_document(user, agent_name=agent))["facts"]}
        prompt = await self.prompt(agent, user=user)
        assert export == page and all(fact in prompt for fact in page)
        for fact in {TEA, RUST, AUTUMN} - page:
            assert fact not in prompt
            assert fact not in {result.get("text") or result["content"] for result in (await self.search(fact, agent, user=user))["results"]}
        return page - {"Noted."}

    async def clear(self, agent=None, *, user=ANN):
        return await self.route("clear_memory", user=user, agent_name=agent)

    async def embedded(self, call, *, agent=None):
        client = DeerFlowClient.__new__(DeerFlowClient)
        client._agent_name = agent
        return await self.as_person(lambda: asyncio.to_thread(getattr(client, call)))

    async def new_agent(self, name):
        await asyncio.to_thread(self.agents.create, name, {"name": name}, "Be kind.", user_id=ANN)

    async def delete_agent(self, name):
        return await self.as_person(lambda: inspect.unwrap(agent_routes.delete_agent)(name, REQUEST))


def _now():
    return datetime.now(UTC).isoformat()


@asynccontextmanager
async def _office(url, folder, monkeypatch):
    made = create_async_engine(url[0])
    try:
        async with made.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sf = async_sessionmaker(made, expire_on_commit=False)
        async with sf() as session, session.begin():
            session.add_all([UserRow(id=name, email=f"{name}@example.com") for name in (ANN, BEN)])
        yield Office(sf, folder, monkeypatch)
    finally:
        await made.dispose()


@pytest.fixture
def office(url, tmp_path, monkeypatch):
    def go(body, kind=INVENTED, **settings):
        async def inside():
            async with _office(url, tmp_path / "home", monkeypatch) as made:
                await made.use(kind, **settings)
                await asyncio.wait_for(body(made), 60)
                assert made.standin is None or made.standin.rejected == []

        with patch("deerflow.agents.memory.backends.deermem.deermem.core.queue.threading.Timer"):
            asyncio.run(inside())

    return go


# --- whose memory is read -------------------------------------------------------------


@both
def test_an_agent_has_a_memory_of_its_own_and_the_main_chat_reads_it_too(office, kind):
    async def body(made):
        made.service.put(ANN, AUTUMN)  # From before memories had names.
        await made.say(TEA, "Helper", thread="lab")
        await made.say(RUST)
        assert await made.seen("helper") == {TEA}
        assert await made.seen() == {TEA, RUST, AUTUMN}
        assert await made.seen("helper", user=BEN) == set() == await made.seen(user=BEN)
        await made.say("Keeps bees", "helper", user=BEN, thread="yard")
        assert await made.seen("helper", user=BEN) == {"Keeps bees"} == await made.seen(user=BEN)
        assert await made.seen("helper") == {TEA} and await made.seen() == {TEA, RUST, AUTUMN}

    office(body, kind)


@both
def test_what_an_agent_never_learned_reads_as_empty_and_leaves_no_record(office, kind):
    """Anybody can put any name into the address."""

    async def body(made):
        assert await made.seen("nobody") == set()
        with pytest.raises(HTTPException) as refused:
            await made.route("get_memory", agent_name="../x")
        assert refused.value.status_code == 422
        async with made.sf() as session:
            assert await session.scalar(sa.text("SELECT count(*) FROM memory_clearings")) == 0

    office(body, kind)


# --- clearing -------------------------------------------------------------------------


@both
@pytest.mark.parametrize("cleared", [None, "HELPER"], ids=["everything", "one agent"])
def test_what_is_stored_after_a_clearing_comes_back_to_nobody(office, kind, cleared):
    async def body(made):
        await made.say(RUST)
        made.service.hold()
        await made.say(TEA, "helper", thread="lab")
        await made.clear(cleared)
        made.service.store_late()
        made.service.hold(False)
        assert TEA in made.service.everything()
        assert await made.seen("helper") == set()
        assert await made.seen() == (set() if cleared is None else {RUST})
        await made.say(AUTUMN, "helper", thread="lab")
        assert await made.seen("helper") == {AUTUMN}
        await made.clear(cleared)
        assert TEA not in made.service.everything()

    office(body, kind)


@both
def test_a_hand_over_checked_before_the_clearing_never_reaches_the_new_name(office, kind, monkeypatch):
    from deerflow.agents.middlewares import memory_middleware

    async def body(made):
        checked = memory_middleware.to_learn

        async def then_cleared(*args, **kwargs):
            learning = await checked(*args, **kwargs)
            await made.clear()
            return learning

        monkeypatch.setattr(memory_middleware, "to_learn", then_cleared)
        await made.say(TEA)
        assert await made.seen() == set()
        assert made.service.texts(ANN)[0] == TEA

    office(body, kind)


@both
def test_a_service_that_refuses_is_said_and_the_memory_is_empty_all_the_same(office, kind):
    async def body(made):
        await made.say(TEA)
        await made.say(TEA, "helper")
        made.service.refuse()
        with pytest.raises(HTTPException) as refused:
            await made.clear()
        assert refused.value.status_code == 500
        assert await made.seen() == set() == await made.seen("helper")
        made.service.refuse(False)
        await made.clear()
        assert made.service.everything() == set()

    office(body, kind)


@both
def test_a_clearing_that_could_not_be_recorded_loses_nothing(office, kind):
    async def body(made):
        await made.say(TEA)
        async with made.sf() as session, session.begin():
            await session.execute(sa.text("ALTER TABLE memory_clearings RENAME TO away"))
        with pytest.raises(HTTPException) as refused:
            await made.clear()
        assert refused.value.status_code == 500
        async with made.sf() as session, session.begin():
            await session.execute(sa.text("ALTER TABLE away RENAME TO memory_clearings"))
        assert await made.seen() == {TEA}

    office(body, kind)


@both
def test_two_clearings_at_once_leave_an_empty_memory_that_learns(office, kind):
    async def body(made):
        await made.say(TEA)
        await made.say(TEA, "helper")
        await asyncio.gather(made.clear(), made.clear("helper"), made.clear())
        assert await made.seen() == set() and made.service.everything() == set()
        await made.say(RUST)
        assert await made.seen() == {RUST}

    office(body, kind)


# --- what cannot be found out -----------------------------------------------------------


@pytest.mark.parametrize("policy", ["fail_open", "fail_closed"])
def test_without_the_names_nothing_is_asked_of_the_service(office, policy):
    async def body(made):
        await made.say(TEA)
        async with made.sf() as session, session.begin():
            await session.execute(sa.text("DROP TABLE memory_clearings"))
        before = made.service.calls
        await made.say(RUST)
        if policy == "fail_closed":
            with pytest.raises(MemoryReadError):
                await made.prompt()
        else:
            assert await made.prompt() == ""
        assert "error" in await made.search(TEA)
        with pytest.raises(HTTPException) as unreadable:
            await made.route("get_memory")
        assert unreadable.value.status_code == 503
        assert made.service.calls == before

    office(body, MEM0, failure_policy={"read": policy})


# --- another backend -------------------------------------------------------------------


@both
@pytest.mark.parametrize("cleared", [None, "helper"], ids=["everything", "one agent"])
def test_what_was_cleared_is_not_back_after_a_change_of_the_backend(office, kind, cleared):
    async def body(made):
        await made.say(TEA, "helper")
        await made.use(DEFAULT)
        for agent in (None, "helper"):
            await asyncio.to_thread(made.backend().create_fact, RUST, user_id=ANN, agent_name=agent)
        await made.clear(cleared)
        await asyncio.to_thread(made.backend().create_fact, AUTUMN, user_id=ANN, agent_name="helper")
        await made.use(kind)
        assert await made.seen("helper") == set()
        await made.clear(cleared)
        await made.use(DEFAULT)
        assert await made.seen("helper") == set()
        assert await made.seen() == (set() if cleared is None else {RUST})

    office(body, MEM0 if kind == MEM0 else INVENTED)


def test_clearing_makes_no_folder_for_somebody_the_default_backend_never_knew(office):
    async def body(made):
        await made.say(TEA)
        await made.clear()
        await made.clear("helper")
        assert not (made.folder / "users" / ANN).exists()

    office(body)


# --- deleting an agent ------------------------------------------------------------------


@both
@pytest.mark.parametrize("refused", [False, True], ids=["removed", "refused"])
def test_a_deleted_agents_memory_is_read_by_nobody_and_a_new_one_starts_empty(office, kind, refused, caplog):
    async def body(made):
        await made.new_agent("helper")
        await made.say(TEA, "helper")
        made.service.refuse(refused)
        with caplog.at_level(logging.INFO):
            await made.delete_agent("helper")
        assert await made.seen() == set()
        assert (TEA in made.service.everything()) is refused
        assert ("ann.agent.helper.0" in " ".join(record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING)) is refused
        await made.new_agent("helper")
        assert await made.seen("helper") == set()

    office(body, kind)


@both
def test_a_deletion_that_is_refused_changes_nothing(office, kind):
    async def body(made):
        await made.say(TEA, "helper")
        with pytest.raises(HTTPException) as missing:
            await made.delete_agent("helper")
        assert missing.value.status_code == 404
        assert await made.seen("helper") == {TEA} == await made.seen()

    office(body, kind)


# --- what is bound ----------------------------------------------------------------------


@both
def test_if_nobody_can_say_whether_an_agent_is_gone_its_content_is_not_removed(office, kind):
    async def body(made):
        await made.new_agent("helper")
        await made.say(TEA, "helper")
        fails = OSError("disk")
        # It is there when the deletion is asked for. After that nobody can say.
        with patch.object(made.agents, "delete", side_effect=fails), patch.object(made.agents, "owns", side_effect=itertools.chain([True], itertools.repeat(fails))), pytest.raises(HTTPException) as failed:
            await made.delete_agent("helper")
        assert failed.value.status_code == 500 and TEA in made.service.everything()
        assert await made.seen("helper") == set(), "it counts as deleted"

    office(body, kind)


@both
def test_if_nobody_can_say_whether_an_agent_is_the_persons_own_its_deletion_does_not_begin(office, kind):
    async def body(made):
        await made.new_agent("helper")
        await made.say(TEA, "helper")
        with patch.object(made.agents, "owns", side_effect=OSError("disk")), patch.object(MemoryClearings, "begin") as begun, pytest.raises(HTTPException) as failed:
            await made.delete_agent("helper")
        assert failed.value.status_code == 500 and not begun.called
        assert made.agents.owns("helper", user_id="ann") and await made.seen("helper") == {TEA}
        await made.delete_agent("helper")
        assert not made.agents.owns("helper", user_id="ann") and await made.seen("helper") == set()

    office(body, kind)


@both
def test_a_deletion_whose_end_could_not_be_recorded_removes_nothing_yet(office, kind):
    """The name in use is still the one the content is under."""

    async def body(made):
        await made.new_agent("helper")
        await made.say(TEA, "helper")
        calls = made.service.calls
        with patch.object(MemoryClearings, "confirm", side_effect=sa.exc.OperationalError("DELETE", {}, Exception("gone"))), patch.object(reach, "take_out_earlier") as removal:
            await made.delete_agent("helper")
        assert removal.call_count == 0 and made.service.calls == calls and TEA in made.service.everything()

    office(body, kind)


@both
def test_clearing_one_agent_leaves_the_other_agents_and_the_main_chats_memory(office, kind):
    async def body(made):
        await made.say(AUTUMN)
        await made.say(TEA, "helper")
        await made.say(RUST, "scout")
        await made.clear("helper")
        assert [await made.seen(agent) for agent in ("helper", "scout", None)] == [set(), {RUST}, {AUTUMN, RUST}]
        await made.say(TEA, "scout")
        assert await made.seen("scout") == {RUST, TEA}

    office(body, kind)


TURN = [HumanMessage(content=RUST), AIMessage(content="Noted.")]
WRITES = {
    "add": lambda manager: manager.add("desk", TURN, user_id=ANN),
    "add_nowait": lambda manager: manager.add_nowait("desk", TURN, user_id=ANN),
    "aadd": lambda manager: asyncio.run(manager.aadd("desk", TURN, user_id=ANN)),
    "create_fact": lambda manager: manager.create_fact(RUST, user_id=ANN),
    "update_fact": lambda manager: manager.update_fact("m1", RUST, user_id=ANN),
    "delete_fact": lambda manager: manager.delete_fact("m1", user_id=ANN),
    "import_memory": lambda manager: manager.import_memory({"facts": []}, user_id=ANN),
    "clear_memory": lambda manager: manager.clear_memory(user_id=ANN),
    "delete_memory": lambda manager: manager.delete_memory(user_id=ANN),
}


@both
@pytest.mark.parametrize("write", WRITES)
def test_a_memory_that_is_only_read_refuses_a_write(office, kind, write):
    from deerflow.agents.memory.manager import MemoryManagerError

    async def body(made):
        await made.say(TEA)
        manager, kept, calls = await reach.of_person(ANN), made.service.everything(), made.service.calls
        # A backend without this write says so; one with it refuses the manager that only reads.
        with pytest.raises((MemoryManagerError, NotImplementedError)):
            await asyncio.to_thread(WRITES[write], manager)
        assert made.service.everything() == kept and made.service.calls == calls

    office(body, kind)


@both
def test_changing_an_item_and_importing_are_refused_and_change_nothing(office, kind):
    async def body(made):
        await made.say(TEA)
        change = memory_routes.FactPatchRequest(content=RUST)
        for call in (
            lambda: made.route("create_memory_fact_endpoint", memory_routes.FactCreateRequest(content=RUST)),
            lambda: made.route("delete_memory_fact_endpoint", "m1"),
            lambda: made.route("update_memory_fact_endpoint", "m1", change),
            lambda: made.route("import_memory", memory_routes.MemoryImportRequest(facts=[])),
        ):
            with pytest.raises(HTTPException) as refused:
                await call()
            assert refused.value.status_code == 501
        assert await made.seen() == {TEA}

    office(body, kind)


# --- what it costs ----------------------------------------------------------------------


@pytest.mark.parametrize("kind, expected", [(INVENTED, 1), (DEFAULT, 0)])
def test_a_prompt_and_a_page_ask_the_database_once_and_not_at_all_under_the_default(office, kind, expected):
    async def body(made):
        await made.say(TEA)
        for look in (made.prompt, lambda: made.route("get_memory"), lambda: made.search(TEA)):
            made.statements.clear()
            await look()
            assert len(made.statements) == expected

    office(body, kind)


# --- an account that is gone, and other ways into a memory --------------------------------


@pytest.mark.parametrize("kind", [INVENTED, MEM0, DEFAULT])
@pytest.mark.parametrize("agent", [None, "helper"])
def test_a_hand_over_after_the_account_was_deleted_reaches_no_backend(office, kind, agent):
    async def body(made):
        await made.clear()
        async with made.sf() as session, session.begin():
            await session.execute(sa.text("DELETE FROM memory_clearings"))
            await session.execute(sa.update(UserRow).where(UserRow.id == ANN).values(released_at=datetime.now(UTC)))
        handed = []
        with patch.object(type(made.backend()), "add", lambda *_a, **_k: handed.append(1)):
            await made.say(TEA, agent)
            await made.compact(TEA, agent)
        assert handed == []
        async with made.sf() as session:
            assert await session.scalar(sa.text("SELECT count(*) FROM memory_clearings")) == 0

    office(body, kind)


@both
@pytest.mark.parametrize("built", [True, False], ids=["built", "not built yet"])
def test_what_is_compacted_goes_to_the_name_that_was_read_with_it(office, kind, built, monkeypatch):
    async def body(made):
        await made.say(RUST, "helper")
        await made.clear("helper")
        if kind == MEM0 and not built:
            monkeypatch.setattr(manager_module, "_memory_manager", None)
        await made.compact(TEA, "Helper")
        assert made.service.texts("ann.agent.helper.1")[0] == TEA
        assert await made.seen("helper") == {TEA}

    office(body, kind)


@both
def test_a_run_off_the_loop_writes_to_the_same_name(office, kind):
    async def body(made):
        await made.clear()
        runtime = SimpleNamespace(context={"thread_id": "desk", "user_id": ANN})
        [question] = stamp_accepted({"messages": [HumanMessage(content=TEA, id="q")]}, _now())["messages"]
        await asyncio.to_thread(MemoryMiddleware().after_agent, {"messages": [question, AIMessage(content="Noted.", id="a")]}, runtime)
        assert made.service.texts("ann.main.1")[0] == TEA

    office(body, kind)


@both
def test_a_person_waits_for_a_slow_service_only_so_long(office, kind, monkeypatch):
    from deerflow.agents.memory import clearings

    async def body(made):
        await made.say(TEA)
        goes_on, removed = threading.Event(), type(made.backend()).remove
        monkeypatch.setattr(clearings, "REMOVAL_SECONDS", 0.1)
        with patch.object(type(made.backend()), "remove", lambda self, names: (goes_on.wait(20), removed(self, names))[1]):
            try:
                with pytest.raises(HTTPException) as refused:
                    await asyncio.wait_for(made.clear(), 10)
                assert (refused.value.status_code, refused.value.detail) == (500, "Failed to clear memory data.")
                assert await made.seen() == set()
            finally:
                goes_on.set()
            async with asyncio.timeout(10):
                while made.service.everything():
                    await asyncio.sleep(0.02)

    office(body, kind)


@both
def test_a_default_copy_that_cannot_be_emptied_fails_the_clearing_and_the_service_is_still_asked(office, kind, monkeypatch):
    from deerflow.agents.memory import removals

    async def body(made):
        await made.say(TEA)
        monkeypatch.setattr(removals, "_empty_default_copy", lambda *_a: (_ for _ in ()).throw(OSError("disk")))
        with pytest.raises(HTTPException) as refused:
            await made.clear()
        assert refused.value.status_code == 500 and made.service.everything() == set()

    office(body, kind)


def test_without_a_database_mem0_is_asked_as_by_the_embedded_client(office, monkeypatch):
    async def body(made):
        monkeypatch.setattr(engine, "_session_factory", None)
        await made.say(TEA, "helper")
        await made.say(RUST)
        assert await made.seen() == {TEA, RUST} == await made.seen("helper")
        with pytest.raises(HTTPException) as refused:
            await made.clear("helper")
        assert refused.value.status_code == 501
        await made.clear()
        assert made.service.everything() == set()
        for agent in ("helper", None):
            await made.say(TEA if agent else RUST, agent)
        for agent in (None, "helper"):
            assert {TEA, RUST} < {fact["content"] for fact in (await made.embedded("get_memory", agent=agent))["facts"]}
        await made.embedded("clear_memory")
        assert made.service.everything() == set()

    office(body, MEM0)


def test_a_backend_with_only_todays_calls_works_for_a_person_as_ever(office):
    async def body(made):
        store = made.backend().store
        await made.say(TEA)
        await made.say(RUST, "helper", thread="lab")
        assert await made.seen() == {TEA} and await made.seen("helper") == {RUST}
        await made.clear()
        assert await made.seen() == set() == await made.seen("helper") and store.kept == {}
        await made.say(AUTUMN)
        assert await made.seen() == {AUTUMN}
        assert not any(bound for _operation, bound, _texts in store.calls)

    office(body, f"{__name__}:TodaysBackend")


@both
def test_an_agent_deleted_under_another_backend_has_a_new_name_too(office, kind):
    async def body(made):
        await made.new_agent("helper")
        await made.say(TEA, "helper")
        await made.use("noop")
        await made.delete_agent("helper")
        await made.use(kind)
        assert await made.seen("helper") == set() == await made.seen()
        await made.new_agent("helper")
        assert await made.seen("helper") == set()
        await made.say(RUST, "helper")
        assert await made.seen("helper") == {RUST} == await made.seen()

    office(body, kind)


@pytest.mark.parametrize("agent", [None, "helper"])
def test_an_import_under_the_default_backend_renews_no_name(office, agent):
    async def body(made):
        await made.say(TEA, agent)
        await made.use(DEFAULT)
        facts = [memory_routes.ImportedFact(id="f1", content=RUST)]
        await made.route("import_memory", memory_routes.MemoryImportRequest(facts=facts), agent_name=agent)
        await made.use(MEM0)
        assert await made.seen(agent) == {TEA}

    office(body, MEM0)


def test_a_crash_after_the_record_leaves_an_empty_memory_and_the_next_clearing_removes_it(office, monkeypatch):
    from deerflow.agents.memory import clearings

    async def body(made):
        await made.say(TEA)
        with monkeypatch.context() as crash:
            crash.setattr(clearings, "take_out_earlier", AsyncMock(side_effect=asyncio.CancelledError))
            with pytest.raises(asyncio.CancelledError):
                await made.clear()
        assert await made.seen() == set() and TEA in made.service.everything()
        await made.clear()
        assert made.service.everything() == set()

    office(body)


@both
def test_a_clearing_in_another_process_holds_for_the_next_use_here(office, kind):
    """Nobody keeps a name for longer than one use."""

    async def body(made):
        await made.say(TEA, "helper")
        assert await made.seen("helper") == {TEA}
        await MemoryClearings(made.sf).renew(ANN)
        assert await made.seen("helper") == set() == await made.seen()
        await made.say(RUST, "helper")
        assert made.service.texts("ann.agent.helper.1")[0] == RUST

    office(body, kind)
