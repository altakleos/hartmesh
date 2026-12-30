"""The copy of the memory in a conversation: it stays while it holds, and is made anew once something in it does not."""

import asyncio
import json
import threading
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph.message import add_messages
from sqlalchemy import event, func, insert, select, update
from test_agent_conversations import join
from test_agent_instances import instances as instances
from test_person_memory_names import DEFAULT, INVENTED
from test_synth_memory_names import NAMES
from test_synth_memory_names import pottery as pottery

from deerflow.agent_instances.hidden_context import without_hidden_context
from deerflow.agent_instances.memory import InstanceMemory
from deerflow.agents.memory import clearings, copies, database_storage
from deerflow.agents.memory.backends.deermem.deermem.core.choose import OTHERS_TOO
from deerflow.agents.memory.database_pool import MemoryPool, MemoryUnavailable
from deerflow.agents.memory.manager import MemoryReadError, memory_execution_scope
from deerflow.agents.middlewares import dynamic_context_middleware as middleware_module
from deerflow.agents.middlewares.dynamic_context_middleware import DynamicContextMiddleware, _held_copy, _note_holder
from deerflow.agents.middlewares.system_message_coalescing_middleware import SystemMessageCoalescingMiddleware
from deerflow.config import app_config
from deerflow.persistence import memory_items, memory_uses
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.memory_items import MemoryItemRow, PersonMemoryMarkRow, same_text
from deerflow.persistence.user.model import UserRow
from deerflow.utils.thinking import SHOWN_THINKING_KEY, THINKING_GONE_KEY

pytestmark = pytest.mark.asyncio

KILN, SHELF, APRON = "The kiln is fired on Mondays", "The top shelf is for glazed pots", "Aprons hang behind the door"
LONG_AGO = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
NOTE = middleware_module._MEMORY_NOTE_KEY


def row_of(synth, id_, text, **values):
    return {
        "instance_id": synth.id,
        "user_id": "",
        "agent_name": "",
        "id": id_,
        "text": text,
        "same": same_text(text),
        "category": "context",
        "confidence": 0.5,
        "revision": 1,
        "made_at": LONG_AGO,
        "used_at": LONG_AGO,
        "data": {"createdAt": "2026-01-05T08:00:00Z"},
        "expires_at": None,
        **values,
    }


def thoughtful(text, id_):
    """An answer as Claude gives it, with its signed thinking."""
    return AIMessage(id=id_, content=[{"type": "thinking", "thinking": f"I know that {KILN}.", "signature": "c2ln"}, {"type": "text", "text": text}])


class Conversation:
    """One conversation, run by run: what ``before_agent`` changes is merged as the graph does it."""

    def __init__(self, shop, person=ALICE, *, thread=None, synth=True, agent_name=None):
        self.shop, self.person, self.thread, self.synth, self.agent_name = shop, person, thread, synth, agent_name
        self.messages, self.changes, self.middleware, self.number = [], None, None, 0

    async def runtime(self, person):
        if not self.synth:
            return SimpleNamespace(context={"user_id": person.subject_id}), None
        if self.thread is None:
            chat = await self.shop.authority.create(actor=self.person, instance_id=self.shop.synth.id, creation_id=operation())
            self.thread = chat["thread_id"]
        runtime = await self.shop.run_in(self.thread, person)
        return runtime, self.shop.executions[-1]

    async def start(self, text="Good morning", person=None, *, message=None):
        """Start a run with a message and return what the start changed."""
        person = person or self.person
        self.number, number = self.number + 1, self.number
        stamps = {"sender_id": person.subject_id, "sender_name": NAMES[person.subject_id]} if self.synth else {}
        if text is not None:
            self.messages = add_messages(self.messages, [message or HumanMessage(content=text, id=f"q{number}", additional_kwargs=stamps)])
        runtime, execution = await self.runtime(person)
        self.middleware = DynamicContextMiddleware(self.agent_name, app_config=app_config.get_app_config())
        with memory_execution_scope(execution):
            self.changes = await self.middleware.abefore_agent({"messages": self.messages}, runtime)
        if self.changes:
            self.messages = add_messages(self.messages, self.changes["messages"])
        return self.changes

    def answer(self, *messages):
        self.messages = add_messages(self.messages, list(messages) or [thoughtful("Noted.", f"a{len(self.messages)}")])

    async def turn(self, text="Good morning", person=None):
        await self.start(text, person)
        self.answer()
        return self

    @property
    def copy(self):
        held = _held_copy(self.messages)
        return held[1].content if held else None

    @property
    def note(self):
        holder = _note_holder(self.messages)
        return holder.additional_kwargs.get(NOTE) if holder else None

    def thinking(self):
        return [message.id for message in self.messages if isinstance(message, AIMessage) and "signature" in json.dumps(message.content)]


@pytest_asyncio.fixture
async def shop(pottery):
    async def make(texts=(KILN, SHELF, APRON), **settings):
        await pottery.use(DEFAULT, **settings)
        await rows(pottery, *(row_of(pottery.synth, f"f{number}", text) for number, text in enumerate(texts)))
        return pottery

    yield make
    # A use that is still being noted when the loop ends would keep the one thread from the next case.
    async with asyncio.timeout(30):
        while memory_uses.NOTES._writing:
            await asyncio.sleep(0.02)


async def rows(shop, *values):
    await shop.agents.memory_service.bind(actor=ALICE, instance_id=shop.synth.id, management_write=True)
    if values:
        async with shop.sf() as session, session.begin():
            await session.execute(insert(MemoryItemRow), list(values))


async def owner(shop, name, *args, **options):
    storage = await shop.agents.memory_service.bind(actor=ALICE, instance_id=shop.synth.id, management_write=True)
    manager = shop.backend().with_storage(storage)
    return await asyncio.to_thread(getattr(manager, name), *args, **options, agent_name="analyst", user_id="alice")


async def items(shop):
    async with shop.sf() as session:
        return {row.id: row for row in await session.scalars(select(MemoryItemRow).where(MemoryItemRow.instance_id == shop.synth.id))}


async def memory_row(shop):
    async with shop.sf() as session:
        return await session.get(AgentMemoryRow, shop.synth.id)


async def set_item(shop, id_, **values):
    if "text" in values:
        # As every write of a text: with its own words or none.
        values = {"words": "", "cutter": "", **values}
    async with shop.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.id == id_).values(**values))


# ── The copy still holds ───────────────────────────────────────────────────


async def test_an_unchanged_copy_stays_byte_for_byte_and_nothing_is_written(shop):
    shop = await shop()
    chat = await Conversation(shop).turn()
    assert KILN in chat.copy and SHELF in chat.copy and APRON in chat.copy
    before = [message.model_dump() for message in chat.messages]
    assert await chat.start("And now something about parking") is None
    assert [message.model_dump() for message in chat.messages[:-1]] == before and chat.thinking()


@pytest.mark.parametrize("change", ["learned", "another item", "category", "used"])
async def test_what_the_copy_does_not_say_wrongly_is_no_reason_for_a_new_one(shop, change):
    shop = await shop([KILN, SHELF, *(f"Jar {number} stands in row {number} and holds salt" for number in range(300))], max_injection_tokens=400, max_facts=500)
    chat = await Conversation(shop).turn("When is the kiln fired?")
    held = {id_ for _, id_, *_ in chat.note["items"]}
    other = next(id_ for id_ in await items(shop) if id_ not in held)
    before = await memory_row(shop)
    if change == "learned":
        await owner(shop, "create_fact", "The clay is delivered on Fridays")
    elif change == "another item":
        await owner(shop, "delete_fact", other)
    elif change == "category":
        await owner(shop, "update_fact", "f0", None, "goal", 0.9)
    else:
        await asyncio.to_thread(shop.agents.memory_service.note_given, shop.executions[-1], {"f0": LONG_AGO})
        await until(lambda: used(shop, "f0"))
        assert (await memory_row(shop)).revision == before.revision
    assert len(held) < 300 and await chat.start("When is the kiln fired?") is None


async def used(shop, id_):
    return (await items(shop))[id_].used_at > LONG_AGO


async def until(asked, limit=10):
    async with asyncio.timeout(limit):
        while not await asked():
            await asyncio.sleep(0.02)


# ── A new copy ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("change", ["corrected", "deleted", "cleared", "imported"])
async def test_every_open_conversation_gets_a_new_copy_with_its_next_run(shop, change):
    shop = await shop()
    open_ones = [await Conversation(shop).turn(), await Conversation(shop, BOB).turn(), await Conversation(shop).turn()]
    # The last is from before there were notes.
    old = open_ones[2]
    old.messages = [message.model_copy(update={"additional_kwargs": {key: value for key, value in message.additional_kwargs.items() if key != NOTE}}) for message in old.messages]
    if change == "corrected":
        await owner(shop, "update_fact", "f0", "The kiln is fired on Thursdays")
    elif change == "deleted":
        await owner(shop, "delete_fact", "f0")
    elif change == "cleared":
        await owner(shop, "clear_memory")
    else:
        await owner(shop, "import_memory", {"facts": [{"id": "new", "content": "The kiln is fired on Thursdays", "category": "context", "confidence": 0.5}]})
    for chat in open_ones:
        place = _held_copy(chat.messages)
        assert KILN in chat.copy and chat.thinking()
        await chat.start("Something about parking")
        assert KILN not in (chat.copy or "") and ("Thursdays" in (chat.copy or "")) == (change in ("corrected", "imported"))
        assert (SHELF in (chat.copy or "")) == (change in ("corrected", "deleted"))
        assert chat.copy is None if change == "cleared" else (_held_copy(chat.messages)[0], _held_copy(chat.messages)[1].id) == (place[0], place[1].id)
        assert KILN not in json.dumps([message.model_dump() for message in chat.messages], default=str), "nor in what the model thought"
        chat.answer()
        assert await chat.start("Something about parking") is None, "once"


async def test_a_short_lived_item_goes_when_its_time_is_over(shop):
    shop = await shop([SHELF])
    await rows(shop, row_of(shop.synth, "short", KILN, expires_at=datetime.now(UTC) + timedelta(hours=1)))
    chat = await Conversation(shop).turn()
    assert KILN in chat.copy
    await set_item(shop, "short", expires_at=datetime.now(UTC) - timedelta(seconds=1))
    await chat.start()
    assert KILN not in chat.copy and SHELF in chat.copy


async def test_a_corrected_item_is_there_after_a_message_about_something_else(shop):
    """A large memory: without the old copy nothing would lead to the item."""
    shop = await shop([KILN, *(f"Jar {number} stands in row {number} and holds salt" for number in range(300))], max_injection_tokens=400)
    chat = await Conversation(shop).turn("When is the kiln fired?")
    before = {id_ for _, id_, *_ in chat.note["items"]}
    await owner(shop, "update_fact", "f0", "The kiln is fired on Thursdays")
    # What everybody else used since stands before all of it.
    async with shop.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.id.not_in(before)).values(used_at=datetime.now(UTC)))
    await chat.start("Where may I park?")
    assert chat.note["items"][0][1] == "f0" and "Thursdays" in chat.copy
    assert len(before & {id_ for _, id_, *_ in chat.note["items"]}) >= len(before) - 1


async def test_an_item_that_went_into_another_one_is_followed_there(shop):
    shop = await shop([KILN, *(f"Jar {number} stands in row {number} and holds salt" for number in range(300))], max_injection_tokens=400)
    chat = await Conversation(shop).turn("When is the kiln fired?")
    now = "The kiln is fired twice a week"
    await owner(shop, "delete_fact", "f0")
    await rows(shop, row_of(shop.synth, "both", now, earlier=[{"text": KILN, "same": same_text(KILN), "origin": None, "changed": "2026-02-01"}]))
    await chat.start("Where may I park?")
    assert chat.note["items"][0][1] == "both" and now in chat.copy


async def test_a_correction_says_what_was_wrong(shop):
    shop = await shop([])
    await rows(shop, row_of(shop.synth, "c", KILN, category="correction", data={"createdAt": "2026-01-05T08:00:00Z", "sourceError": "It is <never> fired"}), row_of(shop.synth, "n", SHELF, data={"sourceError": "no correction"}))
    chat = await Conversation(shop).turn()
    assert f"{KILN} (avoid: It is &lt;never&gt; fired)" in chat.copy and "no correction" not in chat.copy
    assert await chat.start() is None


@pytest.mark.parametrize("change", ["category", "another", "gone", "added"])
async def test_what_a_correction_says_was_wrong_is_compared_too(shop, change):
    shop = await shop([SHELF])
    said = {"sourceError": "It is never fired"}
    await rows(shop, row_of(shop.synth, "c", KILN, category="correction", data={} if change == "added" else said))
    chat = await Conversation(shop).turn()
    assert ("(avoid: It is never fired)" in chat.copy) == (change != "added")
    now = {"category": {"category": "context"}, "another": {"data": {"sourceError": "It is fired daily"}}, "gone": {"data": {}}, "added": {"data": said}}
    await set_item(shop, "c", **now[change])
    await chat.start()
    new = await Conversation(shop).turn()
    assert chat.copy == new.copy and KILN in chat.copy
    assert ("(avoid: It is never fired)" in chat.copy) == (change == "added") and ("daily" in chat.copy) == (change == "another")
    chat.answer()
    assert await chat.start() is None


async def test_a_correction_with_what_was_wrong_is_followed_into_another_item(shop):
    shop = await shop([f"Jar {number} stands in row {number} and holds salt" for number in range(300)], max_injection_tokens=400)
    await rows(shop, row_of(shop.synth, "c", KILN, category="correction", data={"sourceError": "It is never fired"}))
    chat = await Conversation(shop).turn("When is the kiln fired?")
    now = "The kiln is fired twice a week"
    await owner(shop, "delete_fact", "c")
    await rows(shop, row_of(shop.synth, "both", now, earlier=[{"text": KILN, "same": same_text(KILN), "origin": None, "changed": "2026-02-01"}]))
    await chat.start("Where may I park?")
    assert chat.note["items"][0][1] == "both" and now in chat.copy


async def test_a_changed_correction_comes_first_in_the_new_copy(shop):
    """A large memory: once it is no correction any more, nothing else leads to it."""
    shop = await shop([f"Jar {number} stands in row {number} and holds salt" for number in range(300)], max_injection_tokens=400)
    await rows(shop, row_of(shop.synth, "c", KILN, category="correction", data={"sourceError": "It is never fired"}))
    chat = await Conversation(shop).turn("Where may I park?")
    await set_item(shop, "c", category="context", used_at=LONG_AGO)
    await chat.start("Where may I park?")
    assert chat.note["items"][0][1] == "c" and "avoid" not in chat.copy


# ── Who writes ─────────────────────────────────────────────────────────────


async def test_somebody_who_joins_a_small_memory_changes_only_the_note(shop):
    shop = await shop()
    chat = await Conversation(shop).turn()
    await join(shop.sf, {"thread_id": chat.thread}, BOB)
    # The new text would say this, and it is no reason for one.
    await owner(shop, "update_fact", "f1", None, "goal", 0.9)
    before = chat.copy
    changes = await chat.start("Hello", BOB)
    assert [type(message) for message in changes["messages"]] == [SystemMessage] and changes["messages"][0].content == chat.messages[0].content
    assert chat.copy == before and [name for _, name in chat.note["writers"]] == ["Alicia Soto", "Bob"] and chat.thinking()
    chat.answer()
    assert await chat.start("Hello", BOB) is None and await chat.start("Hello", ALICE) is None


async def test_somebody_who_joins_brings_what_names_them(shop):
    shop = await shop([f"Jar {number} stands in row {number} and holds salt" for number in range(300)], max_injection_tokens=400)
    await rows(shop, row_of(shop.synth, "bobs", "Bob is allergic to walnuts", used_at=LONG_AGO - timedelta(days=30)))
    chat = await Conversation(shop).turn("Which jar holds salt?")
    assert "walnuts" not in chat.copy
    await join(shop.sf, {"thread_id": chat.thread}, BOB)
    await chat.start("Which jar holds salt?", BOB)
    assert "walnuts" in chat.copy


async def test_the_first_copy_has_what_names_whoever_writes(shop):
    shop = await shop([f"Jar {number} stands in row {number} and holds salt" for number in range(300)], max_injection_tokens=400)
    await rows(shop, row_of(shop.synth, "hers", "Alicia is allergic to walnuts", used_at=LONG_AGO - timedelta(days=30)))
    chat = await Conversation(shop).turn("Which jar holds salt?")
    assert "walnuts" in chat.copy


async def test_only_what_a_person_sent_names_a_writer(shop):
    stamps = {"sender_id": "x", "sender_name": "Ximena"}
    messages = [
        HumanMessage(content="a", additional_kwargs={"sender_id": "a", "sender_name": "Ana"}),
        HumanMessage(content="b", additional_kwargs={**stamps, "sender_kind": "host"}),
        HumanMessage(content="c", additional_kwargs={**stamps, "sender_kind": "stranger"}),
        HumanMessage(content="d", additional_kwargs={"sender_id": "d", "sender_name": "Dora", "sender_kind": "person"}),
        AIMessage(content="e", additional_kwargs=stamps),
        HumanMessage(content="f", additional_kwargs={"sender_id": "a", "sender_name": "Ana"}),
    ]
    assert list(copies._writers(messages).items()) == [("d", "Dora"), ("a", "Ana")]


# ── Thinking ───────────────────────────────────────────────────────────────


async def test_every_later_answer_of_a_turn_is_marked_and_an_open_tool_loop_is_left_alone(shop):
    shop = await shop()
    chat = Conversation(shop)
    await chat.start()
    call = {"name": "look", "args": {}, "type": "tool_call"}
    chat.answer(
        AIMessage(id="s1", content=[{"type": "thinking", "thinking": "Hm", "signature": "s"}], tool_calls=[{**call, "id": "1"}]),
        ToolMessage("ok", tool_call_id="1", id="t1"),
        AIMessage(id="s2", content="", tool_calls=[{**call, "id": "2"}]),
        ToolMessage("ok", tool_call_id="2", id="t2"),
        AIMessage(id="s3", content="Done."),
    )
    await chat.start("Next")
    chat.answer(AIMessage(id="u1", content="Without thinking."))
    await owner(shop, "delete_fact", "f0")
    await chat.start("Next")
    marked = {message.id for message in chat.messages if message.additional_kwargs.get(THINKING_GONE_KEY)}
    assert marked == {"s1", "s2", "s3"}, "and not the answer of a turn without thinking"
    chat.answer(AIMessage(id="r1", content=[{"type": "thinking", "thinking": "Hm", "signature": "s"}], tool_calls=[{**call, "id": "3"}]), ToolMessage("ok", tool_call_id="3", id="t3"))
    await owner(shop, "delete_fact", "f1")
    await chat.start(None)
    assert chat.thinking() == ["r1"] and SHELF not in chat.copy, "a run that goes on inside its loop"


async def test_thinking_stays_readable_for_a_person_alone_and_for_nobody_in_a_synths_conversation(shop):
    shop = await shop()
    chat = await Conversation(shop).turn()
    await owner(shop, "delete_fact", "f0")
    await chat.start()
    assert not any(SHOWN_THINKING_KEY in message.additional_kwargs for message in chat.messages)
    mine = await with_person_memory(shop)
    await clear(shop)
    await mine.start()
    assert [KILN in message.additional_kwargs.get(SHOWN_THINKING_KEY, "") for message in mine.messages if isinstance(message, AIMessage)] == [True]


# ── What cannot be read ────────────────────────────────────────────────────


@pytest.mark.parametrize("fails", ["look", "read"])
async def test_a_memory_that_cannot_be_read_ends_no_run_and_leaves_nothing_deleted_and_comes_back(shop, monkeypatch, fails):
    shop = await shop()
    chat = await Conversation(shop).turn()
    await owner(shop, "delete_fact", "f0")
    name = "look_at_copy" if fails == "look" else "admit"

    def broken(*_args, **_options):
        raise OSError("The database is away")

    with monkeypatch.context() as patched:
        patched.setattr(InstanceMemory, name, broken)
        await chat.start()
        assert chat.copy is None and chat.note["missing"] and not chat.thinking()
        chat.answer()
        assert await chat.start() is None, "nothing more to write while it is away"
        chat.answer()
    kept = [message.model_dump() for message in chat.messages]
    await chat.start("Where do the aprons hang?")
    assert SHELF in chat.copy and KILN not in chat.copy and not chat.note.get("missing")
    assert [message.model_dump() for message in chat.messages[: len(kept)]] == kept, "it stands before the new message, after everything the model was given"
    assert [message.id for message in chat.messages[-3:]] == ["q3", "q3__memory", "q3__user"]


async def test_the_first_copy_that_could_not_be_read_comes_with_the_next_run(shop, monkeypatch):
    shop = await shop()
    chat = Conversation(shop)
    with monkeypatch.context() as patched:
        patched.setattr(InstanceMemory, "admit", lambda *_args, **_options: (_ for _ in ()).throw(OSError("away")))
        await chat.start()
    assert chat.copy is None and chat.note["missing"]
    chat.answer()
    await chat.start()
    assert KILN in chat.copy


async def test_a_look_that_takes_too_long_leaves_the_copy_out(shop, monkeypatch):
    shop = await shop()
    chat = await Conversation(shop).turn()
    await owner(shop, "delete_fact", "f0")
    go = threading.Event()
    with monkeypatch.context() as patched:
        patched.setattr(middleware_module, "_INJECT_TIMEOUT_SECONDS", 0.2)
        patched.setattr(InstanceMemory, "look_at_copy", lambda *_args: go.wait(20) and (1, []))
        try:
            await chat.start()
        finally:
            go.set()
    assert chat.copy is None and chat.note["missing"] and not chat.thinking()


async def test_where_a_run_needs_its_memory_a_failed_look_ends_it(shop, monkeypatch):
    shop = await shop()
    chat = await Conversation(shop).turn()
    monkeypatch.setattr(InstanceMemory, "look_at_copy", lambda *_args: (_ for _ in ()).throw(OSError("away")))
    monkeypatch.setattr(DynamicContextMiddleware, "_read_failures_are_fatal", lambda *_args, **_options: True)
    with pytest.raises(MemoryReadError):
        await chat.start()


@pytest.mark.parametrize("turns", [1, 2])
async def test_a_resumed_run_without_a_new_message_waits_with_a_missing_copy(shop, turns):
    shop = await shop([])
    chat = Conversation(shop)
    for _ in range(turns):
        await chat.turn()
    assert chat.copy is None
    await owner(shop, "import_memory", {"facts": [{"id": "n", "content": SHELF, "category": "context", "confidence": 0.5}]})
    before = [message.id for message in chat.messages]
    assert await chat.start(None) is None
    assert [message.id for message in chat.messages] == before and chat.copy is None
    await chat.start()
    assert SHELF in chat.copy


# ── Around it ──────────────────────────────────────────────────────────────


async def test_the_new_day_and_a_new_copy_come_together(shop, monkeypatch):
    shop = await shop()
    chat = await Conversation(shop).turn()
    await owner(shop, "delete_fact", "f0")
    monkeypatch.setattr(middleware_module, "_format_current_date", lambda: "2031-02-03, Monday")
    await chat.start()
    assert KILN not in chat.copy and "2031-02-03" in chat.messages[-2].content and chat.messages[-1].id.endswith("__user")
    assert sum(str(message.id).endswith("__memory") for message in chat.messages) == 1
    chat.answer()
    assert await chat.start() is None


async def test_what_is_given_counts_as_used_once_a_day(shop):
    shop = await shop([KILN, *(f"Jar {number} stands in row {number}" for number in range(200))], max_injection_tokens=300)
    chat = await Conversation(shop).turn("When is the kiln fired?")
    await until(lambda: used(shop, "f0"))
    given = {id_ for _, id_, _, counts in chat.note["items"] if not counts}
    stored = await items(shop)
    assert given and all(stored[id_].used_at == LONG_AGO for id_ in given), "what only filled the room was not asked for"
    before = await memory_row(shop)
    await set_item(shop, "f0", used_at=LONG_AGO)
    assert await chat.start("When is the kiln fired?") is None
    await until(lambda: used(shop, "f0"))
    stored = await items(shop)
    assert (await memory_row(shop)).revision == before.revision and all(stored[id_].used_at == LONG_AGO for id_ in given)


async def test_in_tool_mode_a_synth_is_given_no_copy(shop, pottery):
    shop = await shop()
    chat = await Conversation(shop).turn()
    memory = pottery.agents.memory_service
    await pottery.use(DEFAULT, mode="tool")
    assert pottery.agents.memory_service is not memory
    await chat.start()
    assert chat.copy is None
    chat.answer()
    assert await chat.start() is None
    await pottery.use(DEFAULT)
    chat.answer()
    await chat.start()
    assert KILN in chat.copy


async def test_with_the_injection_switched_off_a_copy_that_no_longer_holds_goes_and_none_comes(shop, pottery):
    shop = await shop()
    chat = await Conversation(shop).turn()
    off = app_config.get_app_config().model_copy(deep=True)
    off.memory.injection_enabled = False
    pottery.monkeypatch.setattr(app_config, "_app_config", off)
    assert await chat.start() is None
    chat.answer()
    await owner(shop, "delete_fact", "f0")
    await chat.start()
    assert chat.copy is None and not chat.thinking()
    fresh = Conversation(shop)
    await fresh.start()
    assert fresh.copy is None and fresh.note is None
    fresh.answer()
    pottery.monkeypatch.setattr(InstanceMemory, "look_at_copy", lambda *_args: pytest.fail("There is nothing to look at"))
    assert await fresh.start() is None


async def test_a_copy_that_was_taken_out_while_the_memory_was_off_comes_back(shop):
    shop = await shop()
    chat = await Conversation(shop).turn()
    chat.messages = [message for message in chat.messages if not message.id.endswith("__memory")]
    await chat.start()
    assert KILN in chat.copy


async def test_what_stands_last_in_a_long_message_finds_an_item_too(shop):
    shop = await shop([KILN, *(f"Jar {number} stands in row {number} and holds salt" for number in range(300))], max_injection_tokens=400)
    await set_item(shop, "f0", used_at=LONG_AGO - timedelta(days=9))
    chat = await Conversation(shop).turn(f"{'Lorem ipsum dolor ' * 200} When is the kiln fired?")
    assert KILN in chat.copy


async def test_the_note_reaches_no_model_and_no_reader(shop):
    shop = await shop()
    asked = []

    class Model(BaseChatModel):
        @property
        def _llm_type(self):
            return "stand-in"

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            asked.append(messages)
            return ChatResult(generations=[ChatGeneration(message=thoughtful("Noted.", None))])

    chat = Conversation(shop)
    config = {"configurable": {"thread_id": "one"}}
    saver = InMemorySaver()

    async def run(text):
        runtime, execution = await chat.runtime(ALICE)
        graph = create_agent(Model(), tools=[], middleware=[DynamicContextMiddleware(app_config=app_config.get_app_config()), SystemMessageCoalescingMiddleware()], system_prompt="Help.", checkpointer=saver, context_schema=dict)
        with memory_execution_scope(execution):
            return await graph.ainvoke({"messages": [HumanMessage(text)]}, config, context=runtime.context)

    await run("Good morning")
    await run("Good morning")
    first, second = (["".join(str(message.content)) for message in messages] for messages in asked)
    assert second[: len(first)] == first and KILN in str(first)
    await owner(shop, "delete_fact", "f0")
    state = await run("Good morning")
    texts = " ".join(str(message.content) for message in asked[-1])
    assert KILN not in texts and SHELF in texts and not any(word in texts for word in ("Alicia", NOTE, '"items"'))
    assert NOTE in str(state["messages"][0].additional_kwargs)
    shown = without_hidden_context([message.model_dump() for message in state["messages"]])
    assert NOTE not in str(shown) and SHELF not in str(shown)


# ── Races ──────────────────────────────────────────────────────────────────


async def between_look_and_read(shop, monkeypatch, chat, change):
    """Let *change* happen after the copy was compared and before the items for the new one are read."""
    loop, original = asyncio.get_running_loop(), copies.ConversationCopy.before_reading

    def stopped(self):
        asyncio.run_coroutine_threadsafe(change(), loop).result(20)
        return original(self)

    with monkeypatch.context() as patched:
        patched.setattr(copies.ConversationCopy, "before_reading", stopped)
        await chat.start()


async def test_an_item_changes_between_the_look_and_the_new_copy(shop, monkeypatch):
    shop = await shop()
    chat = await Conversation(shop).turn()
    await owner(shop, "delete_fact", "f0")
    await between_look_and_read(shop, monkeypatch, chat, lambda: owner(shop, "update_fact", "f1", "The top shelf is empty"))
    assert "is empty" in chat.copy and SHELF not in chat.copy
    chat.answer()
    assert await chat.start() is None, "text and note are of one moment"


@pytest.mark.parametrize("change", ["clear", "import"])
async def test_the_memory_is_replaced_between_the_look_and_the_new_copy(shop, monkeypatch, change):
    shop = await shop()
    chat = await Conversation(shop).turn()
    await owner(shop, "delete_fact", "f0")
    replaced = (lambda: owner(shop, "clear_memory")) if change == "clear" else (lambda: owner(shop, "import_memory", {"facts": [{"id": "n", "content": "New", "category": "context", "confidence": 0.5}]}))
    await between_look_and_read(shop, monkeypatch, chat, replaced)
    assert SHELF not in (chat.copy or "") and APRON not in (chat.copy or "")
    chat.answer()
    assert await chat.start() is None


async def test_an_item_is_deleted_right_after_the_text_was_read(shop, monkeypatch):
    """The run has begun, so it answers with what there was. The next one does not."""
    shop = await shop()
    chat = Conversation(shop)
    loop, original = asyncio.get_running_loop(), copies.ConversationCopy.read

    def stopped(self, *args):
        text = original(self, *args)
        asyncio.run_coroutine_threadsafe(owner(shop, "delete_fact", "f0"), loop).result(20)
        return text

    with monkeypatch.context() as patched:
        patched.setattr(copies.ConversationCopy, "read", stopped)
        await chat.start()
    chat.answer()
    await chat.start()
    assert KILN not in chat.copy


async def test_an_item_is_dropped_while_its_use_is_counted(shop):
    shop = await shop()
    chat = await Conversation(shop).turn()
    async with shop.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.id != "f0").values(used_at=datetime.now(UTC)))
    await owner(shop, "delete_fact", "f0")
    await asyncio.to_thread(shop.agents.memory_service.note_use, chat.shop.executions[-1], {"f0"}, datetime.now(UTC), always=False)
    assert set(await items(shop)) == {"f1", "f2"}


async def test_a_branch_made_while_an_item_is_deleted_gets_a_new_copy_of_its_own(shop):
    shop = await shop()
    chat = await Conversation(shop).turn()
    branch = Conversation(shop)
    branch.messages = list(chat.messages)
    await owner(shop, "delete_fact", "f0")
    await branch.start()
    assert KILN not in branch.copy and KILN in chat.copy
    await chat.start()
    assert KILN not in chat.copy


async def test_somebody_joins_while_a_run_goes(shop):
    shop = await shop([f"Jar {number} stands in row {number} and holds salt" for number in range(300)], max_injection_tokens=400)
    await rows(shop, row_of(shop.synth, "bobs", "Bob is allergic to walnuts", used_at=LONG_AGO - timedelta(days=30)))
    chat = Conversation(shop)
    await chat.start("Which jar holds salt?")
    await join(shop.sf, {"thread_id": chat.thread}, BOB)
    # The message waits until the run has ended.
    chat.answer()
    assert "walnuts" not in chat.copy
    await chat.start("Me too", BOB)
    assert "walnuts" in chat.copy


# ── A person's memory, and a synth's in a service ──────────────────────────


async def person_memory(shop, name, *args, agent_name=None, **options):
    return await asyncio.to_thread(getattr(shop.backend(), name), *args, agent_name=agent_name, user_id="alice", **options)


async def with_person_memory(shop, agent_name=None):
    await person_memory(shop, "create_fact", KILN, agent_name=agent_name)
    return await Conversation(shop, synth=False, agent_name=agent_name).turn()


async def clear(shop, agent_name=None):
    manager = shop.backend()

    async def ask():
        return await asyncio.to_thread(manager.clear_memory, user_id="alice", agent_name=agent_name)

    await clearings.clear_recorded(manager, "alice", agent_name, ask)


async def test_a_persons_copy_is_renewed_by_a_clearing_alone(shop, monkeypatch):
    shop = await shop()
    chat, helper = await with_person_memory(shop), await with_person_memory(shop, "helper")
    assert KILN in chat.copy and KILN in helper.copy
    await person_memory(shop, "create_fact", SHELF)
    assert await chat.start() is None and SHELF not in chat.copy
    chat.answer()
    await clear(shop, "helper")
    assert await chat.start() is None, "another agent's memory"
    chat.answer()
    await helper.start()
    assert helper.copy is None and not helper.thinking()
    await clear(shop)
    await chat.start()
    assert chat.copy is None and not chat.thinking()
    chat.answer()
    monkeypatch.setattr(copies, "_SETTLED_AFTER", timedelta(0))
    await chat.start()
    chat.answer()
    assert await chat.start() is None


async def test_a_clearing_that_is_not_done_yet_is_looked_at_again(shop, monkeypatch):
    """The record of a clearing comes before the memory is empty."""
    shop = await shop()
    chat = await with_person_memory(shop)
    before = chat.copy
    await clearings.MemoryClearings(shop.sf).record("alice")
    changes = await chat.start()
    assert chat.copy == before and [type(message) for message in changes["messages"]] == [SystemMessage]
    chat.answer()
    await person_memory(shop, "clear_memory")
    await chat.start()
    assert chat.copy is None


async def test_an_old_conversation_of_a_person_is_only_noted_unless_something_was_cleared(shop):
    shop = await shop()
    chat, other = await with_person_memory(shop), await Conversation(shop, synth=False).turn()
    for one in (chat, other):
        one.messages = [message.model_copy(update={"additional_kwargs": {key: value for key, value in message.additional_kwargs.items() if key != NOTE}}) for message in one.messages]
    before = chat.copy
    await person_memory(shop, "create_fact", SHELF)
    await chat.start()
    assert chat.copy == before and chat.note and chat.thinking()
    chat.answer()
    assert await chat.start() is None
    await clear(shop)
    await other.start()
    assert other.copy is None


async def test_a_persons_copy_whose_clearings_cannot_be_read_is_left_out(shop, monkeypatch):
    shop = await shop()
    chat = await with_person_memory(shop)
    with monkeypatch.context() as patched:
        patched.setattr(copies, "clearing_for_copy", lambda *_args, **_options: (_ for _ in ()).throw(OSError("away")))
        await chat.start()
        assert chat.copy is None
        chat.answer()
    await chat.start()
    assert KILN in chat.copy


async def test_without_a_database_a_persons_copy_stays_as_it_was_made(shop, monkeypatch):
    shop = await shop()
    monkeypatch.setattr("deerflow.persistence.engine._session_factory", None)
    chat = await with_person_memory(shop)
    assert chat.copy and chat.note is None and await chat.start() is None


async def test_a_synths_memory_in_a_service_is_renewed_by_a_clearing_alone(pottery):
    await pottery.use(INVENTED)
    await pottery.tell(KILN)
    chat = await Conversation(pottery).turn()
    assert KILN in chat.copy
    await pottery.tell(SHELF)
    assert await chat.start() is None
    chat.answer()
    await pottery.clear()
    await chat.start()
    assert KILN not in (chat.copy or "")
    chat.answer()
    assert await chat.start() is None


@pytest.mark.parametrize("whose", ["synth", "person"])
async def test_a_backend_that_says_nothing_in_place_of_an_error_is_asked_again(pottery, monkeypatch, whose):
    from _named_memory_backend import NamedMemoryBackend

    from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem

    monkeypatch.setattr(copies, "_SETTLED_AFTER", timedelta(0))
    if whose == "synth":
        await pottery.use(INVENTED)
        await pottery.tell(KILN)
        chat, owner = await Conversation(pottery).turn(), NamedMemoryBackend
        await pottery.clear()
        await pottery.tell(SHELF)
    else:
        await pottery.use(DEFAULT)
        chat, owner = await with_person_memory(pottery), DeerMem
        await clear(pottery)
        await person_memory(pottery, "create_fact", SHELF)
    assert KILN in chat.copy
    with monkeypatch.context() as away:
        away.setattr(owner, "get_context", lambda *_args, **_options: "")
        for _ in range(2):
            await chat.start()
            assert chat.copy is None and chat.note["missing"] is True
            chat.answer()
    await chat.start()
    assert SHELF in chat.copy and "missing" not in chat.note
    chat.answer()
    assert await chat.start() is None


async def test_a_new_conversation_with_an_empty_memory_is_not_asked_about_again(pottery, monkeypatch):
    await pottery.use(DEFAULT)
    chat = await Conversation(pottery, synth=False).turn()
    assert chat.copy is None and "missing" not in chat.note
    monkeypatch.setattr(copies.ConversationCopy, "read", lambda *_args: pytest.fail("Nothing says that there is more"))
    assert await chat.start() is None


# ── A person's memory in rows ──────────────────────────────────────────────


@pytest_asyncio.fixture
async def people(pottery, monkeypatch):
    """People's memories in the database, as they are once they have been moved."""
    async with pottery.database.begin() as connection:
        await connection.run_sync(PersonMemoryMarkRow.__table__.create, checkfirst=True)
        url = pottery.database.url.set(drivername="sqlite")
        if connection.dialect.name == "postgresql":
            schema = await connection.scalar(select(func.current_schema()))
            url = url.set(drivername="postgresql+psycopg", query={"options": f"-c search_path={schema}"})
    pools = []

    def make(config):
        pools.append(MemoryPool(url.render_as_string(hide_password=False)))
        return database_storage.DatabaseMemoryStorage(config, pools[-1])

    monkeypatch.setattr(database_storage, "storage_hook", lambda _memory: {"make_storage": make})

    async def use(texts=(KILN, SHELF, APRON), agent_name=None, **settings):
        await pottery.use(DEFAULT, **settings)
        ids = [(await person_memory(pottery, "create_fact", text, agent_name=agent_name))[1] for text in texts]
        return pottery, ids

    yield use
    async with asyncio.timeout(30):
        while memory_uses.NOTES._writing:
            await asyncio.sleep(0.02)
    for pool in pools:
        await asyncio.to_thread(pool.close)


async def turn_of(shop, text="Good morning", agent_name=None):
    return await Conversation(shop, synth=False, agent_name=agent_name).turn(text)


async def test_a_persons_item_that_ran_out_is_no_longer_in_an_open_conversation(people):
    shop, ids = await people()

    async def ends(when):
        async with shop.sf() as session, session.begin():
            await session.execute(update(MemoryItemRow).where(MemoryItemRow.id == ids[0]).values(expires_at=when))

    await ends(datetime.now(UTC) + timedelta(hours=1))
    chat = await turn_of(shop)
    assert KILN in chat.copy
    await ends(datetime.now(UTC) - timedelta(seconds=1))
    await chat.start()
    assert KILN not in chat.copy and SHELF in chat.copy


@pytest.mark.parametrize("agent_name", [None, "helper"])
@pytest.mark.parametrize("change", ["corrected", "deleted", "cleared", "imported", "all cleared"])
async def test_a_persons_items_are_followed_as_a_synths(people, change, agent_name):
    shop, ids = await people(agent_name=agent_name)
    chat = await turn_of(shop, agent_name=agent_name)
    assert KILN in chat.copy and SHELF in chat.copy
    assert chat.note["names"] == [agent_name or "", OTHERS_TOO] and {id_ for _, id_, *_ in chat.note["items"]} == set(ids)
    assert not any(text in json.dumps(chat.note) for text in (KILN, SHELF, APRON))
    await person_memory(shop, "create_fact", "The clay is delivered on Fridays", agent_name=agent_name)
    assert await chat.start() is None, "learned since"
    chat.answer()
    scope = {"agent_name": agent_name}
    if change == "corrected":
        await person_memory(shop, "update_fact", ids[0], "The kiln is fired on Thursdays", **scope)
    elif change == "deleted":
        await person_memory(shop, "delete_fact", ids[0], **scope)
    elif change == "imported":
        await person_memory(shop, "import_memory", {"facts": [{"id": "new", "content": "The kiln is fired on Thursdays", "category": "context", "confidence": 0.5}]}, **scope)
    else:
        await clear(shop, agent_name if change == "cleared" else None)
    # Without a name everything of this person's is cleared.
    await chat.start()
    assert KILN not in (chat.copy or "") and ("Thursdays" in (chat.copy or "")) == (change in ("corrected", "imported"))
    assert (SHELF in (chat.copy or "")) == (change in ("corrected", "deleted")) and not chat.thinking()
    chat.answer()
    assert await chat.start() is None, "once"


async def test_what_a_persons_correction_says_was_wrong_is_compared_too(people, monkeypatch):
    shop, ids = await people([KILN, SHELF])
    async with shop.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.id == ids[0]).values(category="correction", data={"sourceError": "It is never fired"}))
    chat = await turn_of(shop)
    assert f"{KILN} (avoid: It is never fired)" in chat.copy
    with monkeypatch.context() as unread:
        unread.setattr(copies.ConversationCopy, "read", lambda *_args: pytest.fail("It is what it was"))
        assert await chat.start() is None
    await person_memory(shop, "update_fact", ids[0], None, "context")
    await chat.start()
    assert KILN in chat.copy and "avoid" not in chat.copy


async def test_a_clearing_between_the_two_reads_of_a_persons_memory_is_found_by_the_next_look(people, monkeypatch):
    shop, _ids = await people()
    real, done = database_storage.memory_items.to_choose, []

    def with_clearing(memory, **options):
        if not done:
            done.append(1)
            shop.backend().clear_memory(user_id="alice")
            shop.backend().create_fact("The clay is delivered on Fridays", user_id="alice")
        return real(memory, **options)

    monkeypatch.setattr(database_storage.memory_items, "to_choose", with_clearing)
    chat = await turn_of(shop)
    assert done and KILN not in chat.copy and "Fridays" in chat.copy
    before = chat.note
    await chat.start()
    assert chat.note != before and "Fridays" in chat.copy


async def test_what_a_person_is_given_counts_as_used_once_a_day(people, monkeypatch):
    shop, ids = await people([KILN])

    async def last_used():
        async with shop.sf() as session:
            return (await session.scalars(select(MemoryItemRow.used_at).where(MemoryItemRow.id == ids[0]))).one()

    async def is_used():
        return await last_used() > LONG_AGO

    for again in (False, True):
        async with shop.sf() as session, session.begin():
            await session.execute(update(MemoryItemRow).values(used_at=LONG_AGO))
        if not again:
            chat = await Conversation(shop, synth=False).turn("When is the kiln fired?")
        else:
            assert await chat.start("When is the kiln fired?") is None
        await until(is_used)
        chat.answer()
    monkeypatch.setattr(memory_uses.NOTES, "put", lambda _write: pytest.fail("It was used today"))
    assert await chat.start("When is the kiln fired?") is None and "missing" not in chat.note


async def test_a_persons_rows_that_cannot_be_read_are_left_out_and_come_back(people, monkeypatch):
    shop, _ids = await people()
    chat = await turn_of(shop)
    with monkeypatch.context() as away:
        away.setattr(MemoryPool, "read", lambda *_args: (_ for _ in ()).throw(MemoryUnavailable("away")))
        await chat.start()
        assert chat.copy is None and chat.note["missing"] is True and not chat.thinking()
        chat.answer()
    await chat.start()
    assert KILN in chat.copy and "missing" not in chat.note


async def test_a_copy_from_before_a_persons_memory_was_moved_is_made_anew(people, monkeypatch):
    shop, _ids = await people()
    with monkeypatch.context() as before:
        before.setattr(database_storage, "storage_hook", lambda _memory: {})
        await shop.use(DEFAULT)
        await person_memory(shop, "create_fact", "Only in the files")
        chat = await turn_of(shop)
        assert "Only in the files" in chat.copy
    await shop.use(DEFAULT)
    await chat.start()
    assert KILN in chat.copy and "Only in the files" not in chat.copy
    chat.answer()
    assert await chat.start() is None


async def test_a_persons_copy_of_rows_stays_when_the_mode_changes(people):
    shop, _ids = await people()
    chat = await turn_of(shop)
    for mode in ("tool", "middleware"):
        await shop.use(DEFAULT, mode=mode)
        assert await chat.start() is None and KILN in chat.copy
        chat.answer()


async def test_a_deleted_account_gives_no_run_its_rows(people):
    shop, _ids = await people()
    chat = await turn_of(shop)
    async with shop.sf() as session, session.begin():
        await session.execute(update(UserRow).where(UserRow.id == "alice").values(released_at=datetime.now(UTC)))
    await chat.start()
    assert chat.copy is None and (await turn_of(shop)).copy is None


# ── What a start costs ─────────────────────────────────────────────────────


async def test_an_unchanged_copy_is_looked_at_by_one_statement(shop, monkeypatch):
    shop = await shop()
    chat, mine = await Conversation(shop).turn("When is the kiln fired?"), await with_person_memory(shop)
    assert any(counts for *_, counts in chat.note["items"])
    async with shop.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).values(used_at=datetime.now(UTC)))
    monkeypatch.setattr(memory_uses.NOTES, "put", lambda _write: pytest.fail("Used within the day"))
    statements = []

    def noted(_connection, _cursor, statement, *_rest):
        statements.append(statement)

    for one in (chat, mine):
        one.messages = add_messages(one.messages, [HumanMessage(content="Hello", id="next")])
        runtime, execution = await one.runtime(ALICE)
        middleware = DynamicContextMiddleware(app_config=app_config.get_app_config())
        event.listen(shop.database.sync_engine, "after_cursor_execute", noted)
        try:
            with memory_execution_scope(execution):
                assert await middleware.abefore_agent({"messages": one.messages}, runtime) is None
        finally:
            event.remove(shop.database.sync_engine, "after_cursor_execute", noted)
        assert len(statements) == 1, statements
        statements.clear()


async def test_a_full_memory_is_read_in_parts_beside_the_loop(shop, monkeypatch):
    shop = await shop([f"Jar {number} stands in row {number} and holds salt" for number in range(1200)], max_injection_tokens=400)
    parts, loop = [], threading.get_ident()
    original = memory_items.to_choose
    monkeypatch.setattr(memory_items, "to_choose", lambda *args, **options: (parts.append(options), original(*args, **options))[1])
    seen = []
    from deerflow.agents.memory.backends.deermem import deer_mem

    monkeypatch.setattr(deer_mem, "rank_by_words", lambda *args, _rank=deer_mem.rank_by_words, **options: (seen.append(threading.get_ident()), _rank(*args, **options))[1])
    started = time.monotonic()
    chat = await Conversation(shop).turn("Which jar holds salt?")
    assert parts == [{"earlier": False, "beside": None, "model": None}]
    assert seen and loop not in seen and chat.copy and time.monotonic() - started < 60
