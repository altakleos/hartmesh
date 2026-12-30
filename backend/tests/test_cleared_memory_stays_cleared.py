"""What a person cleared from a memory is not learned again from their old conversations.

The scripted model and the stand-in for a remote service remember every sentence they are
shown, so a sentence that is back was handed over again. Races are held open with gates.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_compaction_learns_once import AUTUMN, FACTS, NEOVIM, QUEUE_MODULE, RUST, TEA, Remembering
from test_memory_clearing_records import url as url
from test_message_times import gateway as gateway

from app.gateway.message_times import keep_accepted, stamp_accepted
from app.gateway.routers import memory as memory_routes
from app.gateway.services import launch_scheduled_thread_run
from deerflow.agents.memory import clearings, reach
from deerflow.agents.memory import manager as manager_module
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.clearings import messages_to_learn
from deerflow.agents.memory.database_pool import MemoryPool
from deerflow.agents.memory.database_storage import DatabaseMemoryStorage
from deerflow.agents.memory.manager import MemoryManager
from deerflow.agents.memory.summarization_hook import memory_flush_hook
from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
from deerflow.agents.middlewares.summarization_middleware import DeerFlowSummarizationMiddleware, SummarizationEvent
from deerflow.client import DeerFlowClient
from deerflow.config.authorization_config import AuthorizationConfig
from deerflow.config.database_config import DatabaseConfig
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence import engine, models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base
from deerflow.persistence.memory_clearings import Clearing, MemoryClearings
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.user_context import reset_current_user, set_current_user
from deerflow.tui.persistence import build_persistence
from deerflow.utils.messages import ACCEPTED_AT_KEY, IMPORTED_HISTORY_KEY

HOOK_MODULE = "deerflow.agents.memory.summarization_hook"
ANN = "ann"
WAIT = 20
TABLES = [Base.metadata.tables[name] for name in ("users", "threads_meta", "memory_clearings", "memory_clearings_pending", "memory_items", "person_memory_marks", "runs")]


class RemoteMemory(MemoryManager):
    """A memory in another service: it remembers whatever it is handed and keeps no mark."""

    kept: dict = {}

    @classmethod
    def from_config(cls, backend_config=None, *, mode="middleware", **_hooks):
        return cls(backend_config=backend_config, mode=mode)

    def add(self, thread_id, messages, *, agent_name=None, user_id=None, trace_id=None):
        said = " ".join(str(message.content) for message in messages)
        self.kept.setdefault((user_id, agent_name and agent_name.lower()), set()).update(fact for fact in FACTS if fact in said)

    def get_context(self, user_id, *, agent_name=None, thread_id=None, query=None):
        return ""

    def clear_memory(self, *, user_id=None, agent_name=None):
        for key in [key for key in self.kept if key[0] == user_id and (agent_name is None or agent_name.lower() == key[1])]:
            del self.kept[key]
        return {"facts": []}


class ReadOnlyMemory(MemoryManager):
    """A memory in another service that has no way to clear."""

    kept: dict = {}
    from_config = classmethod(RemoteMemory.from_config.__func__)
    add = RemoteMemory.add
    get_context = RemoteMemory.get_context


for remote in (RemoteMemory, ReadOnlyMemory):
    remote.supports_agent_scoped_management = True


def plain_url(url):
    """The same database for the code that runs on threads."""
    driver = "sqlite" if url.get_backend_name() == "sqlite" else "postgresql+psycopg"
    return url.set(drivername=driver, query={}).render_as_string(hide_password=False)


class Home:
    """One installation: its database, its memory and the route that clears."""

    def __init__(self, sf, folder, monkeypatch, kind):
        self.sf, self.folder, self.monkeypatch, self.loop = sf, folder, monkeypatch, asyncio.get_running_loop()
        self.model, self.clearings = Remembering(), MemoryClearings(sf)
        self.kind, self.memory = kind, None
        self.memory: Any = self.open() if kind in ("deermem", "database") else (RemoteMemory if kind == "remote" else ReadOnlyMemory)(kept={})
        monkeypatch.setattr(engine, "_session_factory", sf)
        monkeypatch.setattr(engine, "_engine_loop", self.loop)
        monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: self.memory)
        for module in (sys.modules[HOOK_MODULE], clearings):
            monkeypatch.setattr(module, "get_memory_config", lambda: MemoryConfig(enabled=True))

    def open(self):
        hooks = {name: manager_module._collect_host_hooks()[name] for name in ("may_write", "still_to_learn")}
        if getattr(self, "kind", "") == "database":
            hooks["make_storage"] = lambda config: DatabaseMemoryStorage(config, MemoryPool(plain_url(self.sf.kw["bind"].url)))
        return DeerMem.from_config({"storage_path": str(self.folder), "retrieval_adapter": "", "host_llm": self.model}, **hooks)

    def restart(self):
        if isinstance(self.memory, DeerMem):
            self.memory._storage.close()
            self.memory = self.open()

    async def clear(self, agent_name=None):
        token = set_current_user(SimpleNamespace(id=ANN))
        try:
            return await inspect.unwrap(memory_routes.clear_memory)(SimpleNamespace(state=SimpleNamespace(), headers={}), agent_name)
        finally:
            reset_current_user(token)

    def clear_from_a_thread(self, agent_name=None):
        asyncio.run_coroutine_threadsafe(self.clear(agent_name), self.loop).result(WAIT)

    async def save(self):
        if isinstance(self.memory, DeerMem):
            return await asyncio.to_thread(self.memory._queue.flush_sync, WAIT)

    async def remembered(self, agent_name=None):
        if not isinstance(self.memory, DeerMem):
            return set(self.memory.kept.get((ANN, agent_name), ()))
        stored = await asyncio.to_thread(self.memory.get_memory, agent_name=agent_name, user_id=ANN)
        return {fact["content"] for fact in stored["facts"]}


class Chat:
    """One conversation, its messages stamped as the Gateway stamps them."""

    def __init__(self, home, thread_id="desk", agent_name=None):
        self.home, self.agent_name, self.messages, self.count, self.replies = home, agent_name, [], 0, 0
        self.runtime = SimpleNamespace(context={"thread_id": thread_id, "user_id": ANN, **({"agent_name": agent_name} if agent_name else {})})
        self.began = datetime.now(UTC)

    async def on_record(self):
        """A memory in the database asks when a conversation began."""
        if getattr(self.home, "kind", None) == "database":
            async with self.home.sf.begin() as session:
                if await session.get(ThreadMetaRow, self.runtime.context["thread_id"]) is None:
                    session.add(ThreadMetaRow(thread_id=self.runtime.context["thread_id"], user_id=ANN, created_at=self.began))

    def ask(self, text, *, stamped=True, **extra):
        self.count += 1
        message = HumanMessage(content=text, id=f"q{self.count}", additional_kwargs=extra)
        if stamped:
            [message] = stamp_accepted({"messages": [message]}, datetime.now(UTC).isoformat())["messages"]
        self.messages.append(message)

    def reply(self, text="Noted."):
        self.replies += 1
        self.messages.append(AIMessage(content=text, id=f"a{self.replies}"))

    def say(self, text, **options):
        self.ask(text, **options)
        self.reply()

    async def end_run(self):
        await self.on_record()
        middleware = MemoryMiddleware(agent_name=self.agent_name, memory_config=MemoryConfig(enabled=True))
        await middleware.aafter_agent({"messages": list(self.messages)}, self.runtime)

    async def run(self, *texts, **options):
        """What was said, the end of the run, and the save after it."""
        for text in texts:
            self.say(text, **options)
        await self.end_run()
        await self.home.save()

    async def compact(self, keep=1):
        await self.on_record()
        model = MagicMock()
        model.with_config.return_value = model

        async def answer(*_args, **_kwargs):
            return SimpleNamespace(text="A short summary.")

        model.ainvoke = answer
        middleware = DeerFlowSummarizationMiddleware(model=model, trigger=("messages", 2), keep=("messages", keep), token_counter=len, before_summarization=[memory_flush_hook])
        result = await middleware.acompact_state({"messages": list(self.messages)}, self.runtime, force=True, raise_on_failure=True)
        assert result is not None
        self.messages = list(result.preserved_messages)
        await self.home.save()

    async def remembered(self):
        return await self.home.remembered(self.agent_name)


@asynccontextmanager
async def installation(url, folder, monkeypatch, kind="deermem"):
    made = create_async_engine(url[0])
    try:
        async with made.begin() as connection:
            await connection.run_sync(Base.metadata.create_all, tables=TABLES)
        home = Home(async_sessionmaker(made, expire_on_commit=False), folder / "memory", monkeypatch, kind)
        try:
            yield home
        finally:
            if kind == "database":
                home.memory._storage.close()
    finally:
        await made.dispose()


@pytest.fixture
def at_home(url, tmp_path, monkeypatch):
    """Run a case in an installation on each database."""

    def go(body, kind="deermem"):
        async def inside():
            async with installation(url, tmp_path, monkeypatch, kind) as home:
                await asyncio.wait_for(body(home), 60)

        with patch(QUEUE_MODULE + ".threading.Timer"), patch(QUEUE_MODULE + ".time.sleep"):
            asyncio.run(inside())

    return go


# The default backend with its files and with the database, and a memory elsewhere.
every_kind = pytest.mark.parametrize("kind", ["deermem", "database", "remote"])


# --- what was cleared stays cleared --------------------------------------------------------


@every_kind
@pytest.mark.parametrize("cleared", [None, "Helper"], ids=["everything", "one-agent"])
@pytest.mark.parametrize("then", ["goes-on", "restarts", "is-compacted", "restarts-and-is-compacted"])
def test_an_old_conversation_does_not_bring_it_back(at_home, kind, cleared, then):
    async def body(home):
        chat = Chat(home, agent_name="helper" if cleared else None)
        await chat.run(TEA)
        assert await chat.remembered() == {TEA}
        await home.clear(cleared)
        assert await chat.remembered() == set()
        if then.startswith("restarts"):
            home.restart()
        chat.say("Thanks, and what is new?")
        if then.endswith("is-compacted"):
            await chat.compact()
        else:
            await chat.run()
        assert await chat.remembered() == set()
        await chat.run(RUST)
        assert await chat.remembered() == {RUST}

    at_home(body, kind)


@every_kind
def test_what_is_said_afterwards_is_learned_also_when_it_repeats_something(at_home, kind):
    async def body(home):
        old, new = Chat(home), Chat(home, "kitchen")
        await old.run(TEA, NEOVIM)
        await home.clear()
        await old.run(TEA)
        assert await old.remembered() == {TEA}
        await new.run(AUTUMN)
        assert await old.remembered() == {TEA, AUTUMN}

    at_home(body, kind)


@every_kind
def test_clearing_one_agent_leaves_the_others_and_clearing_everything_covers_each(at_home, kind):
    async def body(home):
        chats = [Chat(home, "desk"), Chat(home, "lab", "helper"), Chat(home, "field", "scout")]
        # What two of a person's memories would both say, the database keeps in one.
        for chat, text in zip(chats, (TEA, AUTUMN, NEOVIM), strict=True):
            chat.say(text)
        await home.clear("HELPER")
        for chat in chats:
            await chat.run()
        assert [await chat.remembered() for chat in chats] == [{TEA}, set(), {NEOVIM}]
        for chat in chats:
            chat.say(RUST)
        await home.clear()
        for chat in chats:
            await chat.run()
        assert [await chat.remembered() for chat in chats] == [set(), set(), set()]

    at_home(body, kind)


@every_kind
def test_a_message_without_a_time_counts_as_older_only_once_the_memory_was_cleared(at_home, kind):
    async def body(home):
        chat = Chat(home)
        await chat.run(TEA, stamped=False)
        assert await chat.remembered() == {TEA}
        await home.clear()
        await chat.run()
        assert await chat.remembered() == set()

    at_home(body, kind)


@every_kind
@pytest.mark.parametrize("compacted", [False, True], ids=["after-a-run", "before-compacting"])
def test_a_reply_after_a_hidden_note_of_the_host_goes_with_the_message_before(at_home, kind, compacted):
    async def body(home):
        chat = Chat(home)
        await chat.run(TEA)
        await home.clear()
        chat.ask("What do I like?")
        chat.messages.append(HumanMessage(content="Current date: Monday", id="note", additional_kwargs={"hide_from_ui": True}))
        chat.messages.append(HumanMessage(content="You repeat yourself.", id="warning", name="loop_warning"))
        chat.reply(RUST)
        if compacted:
            chat.say("Thank you.")
            await chat.compact()
        else:
            await chat.run()
        if kind == "database":
            # It is shown there too, but a conversation from before the clearing teaches only what a person says.
            assert RUST in home.model.shown[-1] and await chat.remembered() == set()
        else:
            assert await chat.remembered() == {RUST}

    at_home(body, kind)


@every_kind
def test_a_message_sent_again_is_as_old_as_its_original_and_an_edited_one_is_new(at_home, kind):
    async def body(home):
        original, unstamped = Chat(home), Chat(home, "old", None)
        original.say(TEA)
        accepted = original.messages[0].additional_kwargs[ACCEPTED_AT_KEY]
        await home.clear()

        def again(text, time):
            graph_input = stamp_accepted({"messages": [HumanMessage(content=text, id="again")]}, datetime.now(UTC).isoformat())
            keep_accepted(graph_input, time)
            return graph_input["messages"]

        original.messages = again(TEA, accepted)
        original.reply()
        await original.run()
        # The original has no time, and a hidden one that has none is not a note of the host.
        unstamped.messages = again(NEOVIM, None)
        unstamped.messages[0].additional_kwargs["hide_from_ui"] = True
        unstamped.reply()
        await unstamped.run()
        assert await original.remembered() == set()

        edited = Chat(home, "edited")
        await edited.run(TEA)
        assert await edited.remembered() == {TEA}
        # Another answer to a message from after the clearing.
        accepted = edited.messages[0].additional_kwargs[ACCEPTED_AT_KEY]
        edited.messages = again(TEA, accepted)
        edited.reply(RUST)
        await edited.run()
        assert await edited.remembered() == {TEA, RUST}

    at_home(body, kind)


@every_kind
def test_a_queued_message_counts_from_when_it_was_sent_and_a_branch_keeps_the_times(at_home, kind):
    async def body(home):
        chat = Chat(home)
        sent = datetime.now(UTC).isoformat()
        chat.say("Hello")
        await home.clear()
        [queued] = stamp_accepted({"messages": [HumanMessage(content=TEA, id="queued")]}, sent)["messages"]
        chat.messages.append(queued)
        chat.reply()
        # Given to the run that is still going.
        chat.say(RUST)
        await chat.run()
        assert await chat.remembered() == {RUST}
        await home.clear()
        branch = Chat(home, "branch")
        branch.messages = list(chat.messages)
        await branch.run(AUTUMN)
        assert await branch.remembered() == {AUTUMN}

    at_home(body, kind)


@every_kind
def test_an_answer_without_a_message_of_its_own_goes_with_the_one_before(at_home, kind):
    """A run that waited for an answer goes on without a new message."""

    async def body(home):
        chat = Chat(home)
        chat.ask("Shall I look it up?")
        await home.clear()
        chat.reply(TEA)
        await chat.run()
        assert await chat.remembered() == set()

    at_home(body, kind)


def test_a_copied_conversation_is_still_one_after_its_copied_part_was_cleared(at_home):
    """There, only what the person writes is learned: a reply can repeat what the other person said."""

    async def body(home):
        chat = Chat(home)
        chat.say(TEA)
        for message in chat.messages:
            message.additional_kwargs[IMPORTED_HISTORY_KEY] = True
        await home.clear()
        chat.ask(RUST)
        chat.reply(NEOVIM)
        await chat.run()
        assert await chat.remembered() == {RUST}

    at_home(body, "remote")


def test_the_model_that_learns_is_shown_neither_older_messages_nor_a_time(at_home):
    async def body(home):
        chat = Chat(home)
        await chat.run(TEA)
        await home.clear()
        chat.say(RUST)
        chat.say(NEOVIM)
        await chat.compact(keep=2)
        assert len(home.model.shown) == 2 and TEA not in home.model.shown[1] and RUST in home.model.shown[1]
        assert ACCEPTED_AT_KEY not in home.model.shown[1] and str(datetime.now(UTC).year) not in home.model.shown[1]

    at_home(body)


def test_a_new_answer_is_learned_although_only_its_question_stays(at_home):
    """A compaction can keep the question of a long turn and remove what was answered."""

    async def body(home):
        chat = Chat(home)
        chat.say(TEA)
        await home.clear()
        chat.ask("What do I write programs in?")
        chat.reply(RUST)
        chat.reply("Anything else?")
        old, answered, question, reply, last = chat.messages
        event = SummarizationEvent((old, answered, reply), (question, last), "desk", None, chat.runtime, conversation=tuple(chat.messages))
        await asyncio.to_thread(memory_flush_hook, event)
        await home.save()
        assert await chat.remembered() == {RUST}

    at_home(body, "remote")


def test_a_backend_is_not_asked_when_everything_is_older(at_home):
    async def body(home):
        chat = Chat(home)
        chat.say(TEA)
        chat.say(RUST)
        await home.clear()
        with patch.object(RemoteMemory, "add") as asked:
            await chat.end_run()
            await chat.compact()
        asked.assert_not_called()

    at_home(body, "remote")


def test_a_backend_that_asks_for_the_whole_conversation_gets_none_of_the_cleared_part(at_home):
    given = []

    class Positions(RemoteMemory):
        def add_nowait(self, thread_id, messages, *, agent_name=None, user_id=None, conversation=None, **_):
            given.append([message.id for message in conversation])

    async def body(home):
        home.memory = Positions(kept={})
        chat = Chat(home)
        chat.say(TEA)
        await home.clear()
        chat.say(RUST)
        chat.say("Thanks.")
        await chat.compact()

    at_home(body, "remote")
    assert given == [["q2", "a2", "q3", "a3"]]


def test_the_prompt_of_a_scheduled_run_is_learned_after_a_clearing(at_home, gateway):
    async def body(home):
        chat = Chat(home)
        await chat.run(TEA)
        await home.clear()
        launched, running = [], asyncio.Event()

        async def run_agent(*_args, graph_input, **_options):
            launched.extend(graph_input["messages"])
            running.set()

        accounts = patch("app.gateway.services._refuse_launch_for_refused_owner", AsyncMock())  # Not the subject here.
        with accounts, patch("app.gateway.services.resolve_agent_factory", return_value=object()), patch("app.gateway.services.run_agent", side_effect=run_agent):
            await launch_scheduled_thread_run(app=gateway.app, thread_id="desk", assistant_id=None, prompt=TEA, owner_user_id=ANN)
            await asyncio.wait_for(running.wait(), WAIT)
        chat.messages += launched
        chat.reply()
        await chat.run()
        assert await chat.remembered() == {TEA}

    at_home(body)


# --- the one place that leaves out -----------------------------------------------------------


T0 = datetime(2026, 5, 1, 12, tzinfo=UTC)
T1, T2 = T0 + timedelta(microseconds=1), T0 + timedelta(hours=1)


def _human(message_id, time=T2, **extra):
    return HumanMessage(content=message_id, id=message_id, additional_kwargs={ACCEPTED_AT_KEY: time.isoformat() if time else None, **extra})


def _reply(message_id, **extra):
    return AIMessage(content="Noted.", id=message_id, additional_kwargs=extra)


def _ids(messages):
    return [message.id for message in messages]


def test_the_same_moment_is_older_and_the_next_microsecond_is_new():
    messages = [_human("a", T0), _reply("b"), _human("c", T1), _reply("d")]
    assert _ids(messages_to_learn(messages, Clearing(T0, False))) == ["c", "d"]


def test_a_reply_says_when_its_message_was_accepted_and_the_conversation_is_not_changed():
    messages = [_reply("a"), _human("b", T1), _reply("c", **{ACCEPTED_AT_KEY: T2.isoformat()})]
    handed = messages_to_learn(messages, Clearing(None, False))
    assert [message.additional_kwargs.get(ACCEPTED_AT_KEY) for message in handed] == [None, T1.isoformat(), T1.isoformat()]
    assert ACCEPTED_AT_KEY not in messages[0].additional_kwargs and messages[2].additional_kwargs[ACCEPTED_AT_KEY] == T2.isoformat()


def test_without_a_database_of_the_host_everything_is_handed_over_as_it_is():
    messages = [HumanMessage(content="a", id="a"), _reply("b")]
    handed = messages_to_learn(messages, None)
    assert all(before is after for before, after in zip(messages, handed, strict=True))


def test_while_a_change_is_under_way_nothing_is_handed_over():
    assert messages_to_learn([_human("a"), _reply("b")], Clearing(None, True)) == []


def test_in_a_part_of_a_conversation_the_whole_says_what_a_reply_belongs_to():
    """The question of a long turn can stay while its replies go."""
    old, answered, asked, reply = _human("old", None), _reply("answered"), _human("asked"), _reply("reply")
    whole = [old, answered, asked, reply]
    clearing = Clearing(T0, False)
    assert _ids(messages_to_learn([old, answered, reply], clearing, conversation=whole)) == ["reply"]
    whole = [_human("new"), answered, _human("again", None), reply]
    assert _ids(messages_to_learn([whole[0], answered, reply], clearing, conversation=whole)) == ["new", "answered"]
    # Where that is not known, a reply without a message before it counts as older.
    assert messages_to_learn([reply], clearing) == []
    for unclear in (None, "twice"):
        whole = [old, _reply(unclear), asked, _reply(unclear)]
        assert messages_to_learn(whole[:2], clearing, conversation=whole) == []


def test_a_message_without_an_id_is_not_taken_for_another_one():
    old, asked = _human("old", None), _human("asked")
    assert messages_to_learn([old, _reply(None)], Clearing(T0, False), conversation=[old, asked, _reply(None)]) == []


def test_a_hidden_message_that_is_known_to_have_no_time_is_older_and_not_a_note():
    messages = [_human("new"), _human("again", None, hide_from_ui=True), _reply("reply")]
    assert _ids(messages_to_learn(messages, Clearing(T0, False))) == ["new"]


# --- saves that were on their way --------------------------------------------------------------


@pytest.mark.parametrize("cleared", [None, "helper"], ids=["everything", "one-agent"])
def test_a_save_that_waits_in_another_process_stores_nothing_and_asks_no_model(at_home, cleared):
    async def body(home):
        chat = Chat(home, agent_name="helper")
        chat.say(TEA)
        await chat.end_run()
        await home.clearings.record(ANN, cleared)  # Nobody tells this process.
        assert await home.save() is True
        assert home.model.shown == [] and await chat.remembered() == set()
        await chat.run(RUST)
        assert await chat.remembered() == {RUST}

    at_home(body)


OTHER_PROCESS = """
import asyncio, sys
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from deerflow.persistence import engine, models
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.clearings import clear_recorded

async def main(url, folder, user):
    made = create_async_engine(url)
    engine._session_factory, engine._engine_loop = async_sessionmaker(made), asyncio.get_running_loop()
    memory = DeerMem.from_config({"storage_path": folder, "retrieval_adapter": "", "host_llm": object()})
    await clear_recorded(memory, user, None, lambda: asyncio.to_thread(memory.clear_memory, user_id=user))
    await made.dispose()

asyncio.run(main(*sys.argv[1:]))
"""


@pytest.mark.parametrize("where", ["here", "another-process"])
@pytest.mark.parametrize("handed", ["after-a-run", "before-compacting"])
def test_a_save_whose_extraction_is_running_stores_nothing(at_home, url, where, handed):
    async def body(home):
        chat = Chat(home)
        chat.say(TEA)
        chat.say("And the weather?")
        invoke = home.model.invoke

        def meanwhile(messages, **options):
            home.model.invoke = invoke
            if where == "here":
                home.clear_from_a_thread()
            else:
                subprocess.run([sys.executable, "-c", OTHER_PROCESS, url[0], str(home.folder), ANN], check=True, timeout=60, env=os.environ, capture_output=True)
            return invoke(messages, **options)

        home.model.invoke = meanwhile
        await (chat.run() if handed == "after-a-run" else chat.compact())
        assert len(home.model.shown) == 1 and await chat.remembered() == set()
        home.restart()
        await chat.run(RUST)
        assert await chat.remembered() == {RUST}

    at_home(body)


def _gate(home, at, meanwhile):
    """Do something once, right after the answer number *at* of the check of a save."""
    ask, count = home.memory._config.still_to_learn, []

    def gated(*args):
        answer = ask(*args)
        count.append(answer)
        if len(count) == at:
            meanwhile()
        return answer

    home.memory._config.still_to_learn = gated
    return count


def test_a_memory_cleared_between_the_check_and_the_lock_refuses_the_save(at_home):
    async def body(home):
        chat = Chat(home)
        chat.say(TEA)
        asked = _gate(home, 2, home.clear_from_a_thread)
        await chat.run()
        assert len(asked) == 4 and asked[2] == asked[3] == [] and await chat.remembered() == set()

    at_home(body)


def test_a_memory_cleared_between_the_check_under_the_lock_and_the_store_is_emptied_afterwards(at_home):
    async def body(home):
        chat, clearing = Chat(home), []
        chat.say(TEA)
        recorded = threading.Event()

        async def look():
            while (await home.clearings.read(ANN)).cleared_at is None:
                await asyncio.sleep(0.01)
            recorded.set()

        def meanwhile():
            clearing.append(asyncio.run_coroutine_threadsafe(home.clear(), home.loop))
            asyncio.run_coroutine_threadsafe(look(), home.loop)
            assert recorded.wait(WAIT) and not clearing[0].done()

        _gate(home, 3, meanwhile)
        await chat.run()
        await asyncio.wrap_future(clearing[0])
        assert await chat.remembered() == set()
        home.restart()
        await chat.run()
        assert await chat.remembered() == set()

    at_home(body)


def test_a_save_that_holds_older_and_new_messages_still_stores_the_new_ones(at_home):
    """A hand-over can read the record just before a clearing that is dated earlier is committed."""

    async def body(home):
        chat = Chat(home)
        chat.say(TEA)
        cleared_at = datetime.now(UTC)
        chat.say(RUST)
        invoke = home.model.invoke

        def meanwhile(messages, **options):
            home.model.invoke = invoke
            with patch("deerflow.persistence.memory_clearings._now", lambda: cleared_at):
                asyncio.run_coroutine_threadsafe(home.clearings.record(ANN), home.loop).result(WAIT)
            return invoke(messages, **options)

        home.model.invoke = meanwhile
        await chat.run()
        assert len(home.model.shown) == 2 and TEA not in home.model.shown[1]
        assert await chat.remembered() == {RUST}

    at_home(body)


def test_a_save_of_new_messages_is_not_made_again_because_of_learned_ones(at_home):
    """What an earlier save stored is no part of this one, so its clearing does not refuse it."""

    async def body(home):
        chat = Chat(home)
        await chat.run(TEA)
        cleared_at = datetime.now(UTC)
        invoke = home.model.invoke

        def meanwhile(messages, **options):
            home.model.invoke = invoke
            with patch("deerflow.persistence.memory_clearings._now", lambda: cleared_at):
                asyncio.run_coroutine_threadsafe(home.clearings.record(ANN), home.loop).result(WAIT)
            return invoke(messages, **options)

        home.model.invoke = meanwhile
        await chat.run(RUST)
        assert len(home.model.shown) == 2 and await chat.remembered() == {TEA, RUST}

    at_home(body)


def test_while_a_change_is_under_way_a_save_stores_nothing_and_the_next_run_learns_it(at_home):
    async def body(home):
        chat = Chat(home)
        chat.say(TEA)
        await chat.end_run()
        token = await home.clearings.begin(ANN)
        await home.save()
        await chat.end_run()
        assert home.memory._queue.pending_count == 0 and home.model.shown == []
        await home.clearings.withdraw(token)
        await chat.run()
        assert await chat.remembered() == {TEA}
        token = await home.clearings.begin(ANN)
        chat.say(RUST)
        await home.clearings.confirm(token)
        await chat.run()
        assert await chat.remembered() == {TEA}

    at_home(body)


def test_what_a_person_or_a_tool_stores_is_not_held_against_the_clearing(at_home):
    async def body(home):
        await home.clear()
        await home.clearings.begin(ANN)
        await asyncio.to_thread(home.memory.create_fact, "Likes chess.", user_id=ANN)
        assert await home.remembered() == {"Likes chess."}

    at_home(body)


def test_a_person_or_a_tool_stores_nothing_for_a_deleted_account(at_home):
    async def body(home):
        async with home.sf() as session, session.begin():
            session.add(UserRow(id=ANN, email="ann@example.com", system_role="user", released_at=datetime.now(UTC)))
        with pytest.raises(Exception, match="Nothing more is remembered"):
            await asyncio.to_thread(home.memory.create_fact, "Likes chess.", user_id=ANN)
        assert await home.remembered() == set()

    at_home(body)


# --- when something fails ----------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["deermem", "remote"])
def test_if_the_backend_fails_the_person_is_told_and_older_messages_are_not_learned(at_home, kind):
    async def body(home):
        chat = Chat(home)
        chat.say(TEA)
        with patch.object(type(home.memory), "clear_memory", side_effect=OSError("disk")):
            with pytest.raises(HTTPException) as refused:
                await home.clear()
        assert refused.value.status_code == 500
        await chat.run(RUST)
        assert await chat.remembered() == {RUST}

    at_home(body, kind)


@pytest.mark.parametrize("cleared", [None, "helper"], ids=["everything", "one-agent"])
def test_a_memory_in_the_database_records_its_clearing_itself_and_one_that_fails_leaves_everything(at_home, cleared):
    async def body(home):
        chat = Chat(home, agent_name="helper")
        await chat.run(TEA)
        with patch.object(MemoryClearings, "record", side_effect=AssertionError("recorded twice")):
            with patch.object(DatabaseMemoryStorage, "_cleared", side_effect=OSError("gone")), pytest.raises(HTTPException) as refused:
                await home.clear(cleared)
            assert refused.value.status_code == 500 and await chat.remembered() == {TEA}
            assert await home.clearings.read(ANN, "helper") == (None, False)
            await home.clear(cleared)
        assert (await home.clearings.read(ANN, "helper")).cleared_at and await chat.remembered() == set()

    at_home(body, "database")


def test_under_a_backend_that_cannot_clear_nothing_is_recorded(at_home):
    async def body(home):
        chat = Chat(home)
        chat.say(TEA)
        with pytest.raises(HTTPException) as refused:
            await home.clear()
        assert refused.value.status_code == 501
        assert await home.clearings.read(ANN) == (None, False)
        await chat.run()
        assert await chat.remembered() == {TEA}

    at_home(body, "readonly")


def test_if_the_clearing_cannot_be_recorded_the_memory_is_kept_and_the_person_is_told(at_home):
    async def body(home):
        chat = Chat(home)
        await chat.run(TEA)
        async with home.sf() as session, session.begin():
            await session.execute(sa.text("ALTER TABLE memory_clearings RENAME TO elsewhere"))
        with pytest.raises(HTTPException) as refused:
            await home.clear()
        assert refused.value.status_code == 500 and await chat.remembered() == {TEA}

    at_home(body)


@pytest.mark.parametrize("kind", ["deermem", "remote"])
def test_when_the_record_cannot_be_read_nothing_is_learned_and_the_run_goes_on(at_home, kind, caplog):
    async def body(home):
        chat = Chat(home)
        chat.say(TEA)
        await chat.end_run()  # This save waits.

        async def rename(before, after):
            async with home.sf() as session, session.begin():
                await session.execute(sa.text(f"ALTER TABLE {before} RENAME TO {after}"))

        if kind == "remote":
            home.memory.kept.clear()
        await rename("memory_clearings", "elsewhere")
        await home.save()
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            await chat.run()
            assert [record.levelname for record in caplog.records if "handed to memory" in record.message] == ["WARNING"]
            assert len(caplog.records) == 1 and caplog.records[0].exc_info is None
        chat.say(RUST)
        chat.say("Thanks")
        kept = list(chat.messages)
        await chat.compact()
        assert home.model.shown == [] and await chat.remembered() == set()
        await rename("elsewhere", "memory_clearings")
        chat.messages = kept
        await chat.run()
        assert await chat.remembered() == {TEA, RUST}

    at_home(body, kind)


def test_a_database_that_does_not_answer_holds_a_run_up_for_a_bounded_time(at_home, monkeypatch):
    async def body(home):
        async def silent(*_args, **_kwargs):
            await asyncio.sleep(WAIT)

        monkeypatch.setattr(clearings, "_READ_SECONDS", 0.05)
        monkeypatch.setattr(MemoryClearings, "read", silent)
        chat = Chat(home)
        chat.say(TEA)
        await asyncio.wait_for(chat.end_run(), 5)
        assert home.memory._queue.pending_count == 0

    at_home(body)


def test_a_person_who_stops_waiting_stops_neither_the_record_nor_the_clearing(at_home):
    async def body(home):
        chat = Chat(home)
        await chat.run(TEA)
        renew, begun, go = MemoryClearings.renew, asyncio.Event(), asyncio.Event()

        async def slowly(*args, **options):
            begun.set()
            await go.wait()
            await renew(*args, **options)

        with patch.object(MemoryClearings, "renew", slowly):
            waiting = asyncio.create_task(home.clear())
            await begun.wait()
            waiting.cancel()
            await asyncio.sleep(0)
            go.set()
            with pytest.raises(asyncio.CancelledError):
                await waiting
        assert (await home.clearings.read(ANN)).cleared_at is not None and await chat.remembered() == set()

    at_home(body)


def test_a_save_for_a_deleted_account_is_told_so_whatever_its_id_looks_like(at_home):
    async def body(home):
        person = "ann@example.com"
        chat = Chat(home)
        chat.say(TEA)
        async with home.sf() as session, session.begin():
            session.add(UserRow(id=person, email=person, system_role="user"))
        assert len(await asyncio.to_thread(clearings.still_to_learn, person, None, chat.messages)) == 2
        await home.clearings.record(person)
        assert await asyncio.to_thread(clearings.still_to_learn, person, None, chat.messages) == []
        async with home.sf() as session, session.begin():
            (await session.get(UserRow, person)).released_at = datetime.now(UTC)
        assert await asyncio.to_thread(clearings.still_to_learn, person, None, chat.messages) is None

    at_home(body)


@pytest.mark.parametrize("handed", ["waiting", "at-the-end"])
def test_after_the_database_was_closed_nothing_is_learned(url, tmp_path, monkeypatch, handed):
    """At its end a process can still hold saves when its database is gone already."""
    home = SimpleNamespace(folder=tmp_path / "memory", model=Remembering())
    memory = Home.open(home)
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: memory)

    async def body():
        chat = Chat(home)
        chat.say(TEA)
        backend = "postgresql" if url[0].startswith("postgresql") else "sqlite"
        await engine.init_engine("postgres" if backend == "postgresql" else backend, url=url[0], sqlite_dir=str(tmp_path))
        try:
            if handed == "waiting":
                await chat.end_run()
            await MemoryClearings(engine.get_session_factory()).record(ANN)
        finally:
            await engine.close_engine()
        if handed == "at-the-end":
            await chat.end_run()
            assert memory._queue.pending_count == 0
            await asyncio.to_thread(MemoryMiddleware(memory_config=MemoryConfig(enabled=True)).after_agent, {"messages": chat.messages}, chat.runtime)
        await asyncio.to_thread(memory.shutdown_flush, WAIT)
        assert home.model.shown == []
        with pytest.raises(RuntimeError):
            await clearings.clear_recorded(memory, ANN, None, asyncio.sleep)

    asyncio.run(body())


def test_a_database_that_is_opened_again_is_asked_again(tmp_path, monkeypatch):
    home = SimpleNamespace(folder=tmp_path / "memory", model=Remembering())
    memory = Home.open(home)
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: memory)

    async def body():
        opened = {"url": f"sqlite+aiosqlite:///{tmp_path}/again.db", "sqlite_dir": str(tmp_path)}
        chat = Chat(home)
        chat.say(TEA)
        await engine.init_engine("sqlite", **opened)
        await MemoryClearings(engine.get_session_factory()).record(ANN)
        await engine.close_engine()
        await engine.init_engine("sqlite", **opened)
        try:
            chat.say(RUST)
            await chat.end_run()
            assert await asyncio.to_thread(memory._queue.flush_sync, WAIT)
            stored = await asyncio.to_thread(memory.get_memory, user_id=ANN)
            assert [fact["content"] for fact in stored["facts"]] == [RUST]
        finally:
            await engine.close_engine()

    asyncio.run(body())


def test_a_memory_that_is_turned_off_gets_nothing_at_a_compaction_and_asks_nothing(at_home, monkeypatch):
    async def body(home):
        for module in (sys.modules[HOOK_MODULE], clearings):
            monkeypatch.setattr(module, "get_memory_config", lambda: MemoryConfig(enabled=False))
        chat, asked = Chat(home), []
        sa.event.listen(home.sf.kw["bind"].sync_engine, "before_cursor_execute", lambda *_: asked.append(1))
        chat.say(TEA)
        chat.say("Thanks.")
        await chat.compact()
        assert asked == [] and await chat.remembered() == set()

    at_home(body, "remote")


def test_a_persons_memory_that_cannot_be_opened_is_still_an_error(monkeypatch):
    def broken():
        raise OSError("disk")

    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", broken)
    with pytest.raises(OSError, match="disk"):
        reach.to_learn_sync(SimpleNamespace(context={"user_id": ANN}), [], user_id=ANN, agent_name=None)


def test_without_a_database_of_the_host_a_conversation_is_learned_as_before(tmp_path, monkeypatch):
    home = SimpleNamespace(folder=tmp_path / "memory", model=Remembering())
    memory = Home.open(home)
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: memory)

    async def body():
        # Another installation of this process had one, this one says that it has none.
        monkeypatch.setattr(engine, "_closed", True)
        await engine.init_engine("memory")
        await engine.close_engine()
        chat = Chat(home)
        chat.say(TEA, stamped=False)
        await chat.end_run()
        assert await asyncio.to_thread(memory.shutdown_flush, WAIT)
        assert [fact["content"] for fact in memory.get_memory(user_id=ANN)["facts"]] == [TEA]

    asyncio.run(body())


@pytest.mark.no_auto_user
def test_the_terminal_learns_what_is_said_after_a_clearing(tmp_path, monkeypatch):
    """Its database lives on a loop of its own, and no Gateway stamps its messages."""
    config = MagicMock(models=[], database=DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path)), authorization=AuthorizationConfig(enabled=False))
    config.token_usage.enabled = False
    for module in ("deerflow.client", "deerflow.config.app_config"):
        monkeypatch.setattr(module + ".get_app_config", lambda: config)
    home = SimpleNamespace(folder=tmp_path / "memory", model=Remembering())
    memory, saver = Home.open(home), InMemorySaver()
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: memory)
    answers = GenericFakeChatModel(messages=iter([AIMessage("Noted.") for _ in range(4)]))
    agent = create_agent(answers, middleware=[MemoryMiddleware(memory_config=MemoryConfig(enabled=True))], checkpointer=saver, context_schema=dict)
    client = DeerFlowClient(checkpointer=saver)
    monkeypatch.setattr(client, "_ensure_agent", lambda *_args, **_options: (agent, None))
    loop, writer = build_persistence()
    try:
        assert writer.enabled

        def say(text, **options):
            list(client.stream(text, thread_id="terminal", **options))
            assert memory._queue.flush_sync(WAIT)
            return {fact["content"] for fact in memory.get_memory(user_id=writer.user_id)["facts"]}

        assert say(TEA) == {TEA}
        loop.run(MemoryClearings(engine.get_session_factory()).record(writer.user_id))
        memory.clear_memory(user_id=writer.user_id)
        assert say("Thanks.") == set()
        assert say(RUST, **{ACCEPTED_AT_KEY: "1999-01-01T00:00:00+00:00"}) == {RUST}
        loop.run(MemoryClearings(engine.get_session_factory()).record(writer.user_id))
        memory.clear_memory(user_id=writer.user_id)
        assert say("Bye.", **{ACCEPTED_AT_KEY: "2199-01-01T00:00:00+00:00"}) == set()
    finally:
        loop.run(engine.close_engine())
        loop.close()


# --- what it costs --------------------------------------------------------------------------------


def test_a_hand_over_asks_the_database_once_and_no_thread_waits_for_the_loop(at_home, monkeypatch):
    async def body(home):
        def refused(*_args, **_options):
            raise AssertionError("a hand-over does not wait in a thread")

        chat, asked = Chat(home, agent_name="helper"), []
        sa.event.listen(home.sf.kw["bind"].sync_engine, "before_cursor_execute", lambda _c, _u, statement, *_: asked.append(statement))
        monkeypatch.setattr(clearings, "run_on_engine_loop", refused)
        chat.say(TEA)
        await chat.end_run()
        assert len(asked) == 1
        chat.say(RUST)
        chat.say("Thanks")
        asked.clear()
        home.memory = RemoteMemory(kept={})
        await chat.compact()
        assert len(asked) == 1 and await chat.remembered() == {TEA, RUST}

    at_home(body)


def test_a_hand_over_from_another_loop_and_from_a_plain_thread_reads_the_record(at_home):
    async def body(home):
        chat = Chat(home)
        chat.say(TEA)
        await home.clear()
        chat.say(RUST)
        await asyncio.to_thread(lambda: asyncio.run(chat.end_run()))
        await home.save()
        assert await chat.remembered() == {RUST}
        await home.clear()
        chat.say(NEOVIM)
        middleware = MemoryMiddleware(memory_config=MemoryConfig(enabled=True))
        await asyncio.to_thread(middleware.after_agent, {"messages": list(chat.messages)}, chat.runtime)
        await home.save()
        assert await chat.remembered() == {NEOVIM}

    at_home(body)
