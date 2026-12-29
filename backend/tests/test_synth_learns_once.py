"""A synth keeps its place in each conversation, so that only what is new is learned from it.

As in the product, no run shares its queue with another. The scripted model keeps every sentence
of ``SENTENCES`` found in its input, so a removed or cleared one reappears only if its
message reaches the model once more.
"""

import asyncio
import json
import re
import threading
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import select
from test_agent_conversations import join
from test_agent_instance_memory import setup_memory
from test_agent_instances import create
from test_agent_instances import instances as instances

from app.gateway.message_times import stamp_accepted
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.agent_instances.memory import InstanceMemory, SqlMemoryStorage
from deerflow.agents.memory import manager as manager_module
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.config import DeerMemConfig
from deerflow.agents.memory.backends.deermem.deermem.core.queue import MemoryUpdateQueue
from deerflow.agents.memory.backends.deermem.deermem.core.storage import handed_over_at
from deerflow.agents.memory.backends.deermem.deermem.core.updater import _SYNC_MEMORY_UPDATER_EXECUTOR
from deerflow.agents.memory.summarization_hook import memory_flush_hook
from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
from deerflow.agents.middlewares.summarization_middleware import SummarizationEvent
from deerflow.persistence.agent_instances import memory_marks
from deerflow.persistence.agent_instances.model import AgentMemoryMarkRow

LABELS = "Our labels are always blue."
BOXES = "Our boxes are always small."
MONDAYS = "Our parcels go out on Mondays."
SENTENCES = (LABELS, BOXES, MONDAYS)


def said(text, number, *, stamped=True):
    """A turn accepted now, as the Gateway stamps it."""
    question = HumanMessage(content=text, id=f"q{number}")
    if stamped:
        [question] = stamp_accepted({"messages": [question]}, datetime.now(UTC).isoformat())["messages"]
    return [question, AIMessage(content="Noted.", id=f"a{number}")]


class Remembering:
    def __init__(self):
        self.shown = []
        self.during = None

    def invoke(self, messages, **_kwargs):
        text = str(messages[-1].content).split("<conversation>", 1)[1].split("</conversation>", 1)[0]
        self.shown.append(text)
        during, self.during = self.during, None
        if during is not None:
            during()
        form = {"category": "context", "confidence": 0.9, "scope": "user", "durability": "durable", "authority": "descriptive"}
        # Each message begins with a marker that has its number, for a memory that asks where a text stands.
        messages = re.split(r"\[#\w+-(\d+)\] ", text)
        numbered = list(zip(map(int, messages[1::2]), messages[2::2], strict=True))
        facts = [{"content": sentence, **form, "from": [number for number, message in numbered if sentence in message]} for sentence in SENTENCES if sentence in text]
        return AIMessage(content=json.dumps({"user": {}, "history": {}, "newFacts": facts, "factsToRemove": []}))


class Synth:
    """One synth with its real runs, hand-overs and memory."""

    @classmethod
    async def start(cls, instances, tmp_path, monkeypatch, **settings):
        self = cls()
        self.agents, self.authority, self.threads, self.sf, self.memory = await setup_memory(instances)
        self.agents.memory_service = self.memory
        self.agent = await create(self.agents, custody="company", shared_with=BOB)
        self.folder, self.settings, self.model = tmp_path / "private", settings, Remembering()
        self.executions = []
        self.restart()
        monkeypatch.setattr(manager_module, "_get_host_memory_manager", lambda: self.base)
        return self

    def restart(self):
        self.memory = InstanceMemory(self.agents)
        self.agents.memory_service = self.memory
        self.base = DeerMem(backend_config={"storage_path": str(self.folder), "token_counting": "char", "debounce_seconds": 300, **self.settings})
        self.base._llm = self.model

    async def chat(self, actor=ALICE):
        return (await self.authority.create(actor=actor, instance_id=self.agent.id, creation_id=operation()))["thread_id"]

    async def turn(self, thread_id, actor=ALICE):
        """A run of the conversation: what its hand-overs take."""
        execution = await self.authority.execution(actor=actor, thread_id=thread_id)
        self.executions.append(execution)
        return SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: execution, "thread_id": thread_id, "user_id": actor.subject_id})

    async def hand_over(self, thread_id, messages, actor=ALICE):
        runtime = await self.turn(thread_id, actor)
        await MemoryMiddleware(agent_name="analyst").aafter_agent({"messages": messages}, runtime)
        return await asyncio.to_thread(self.memory.manager, runtime.context[AGENT_EXECUTION_CONTEXT_KEY], self.base)

    async def save(self, manager):
        await asyncio.to_thread(manager.shutdown_flush, 10)

    async def run(self, thread_id, messages, actor=ALICE):
        await self.save(await self.hand_over(thread_id, messages, actor))

    def shown(self):
        """Which sentences each call of the model since the last question was shown."""
        shown, self.model.shown = self.model.shown, []
        return [[sentence for sentence in SENTENCES if sentence in text] for text in shown]

    async def owner(self):
        return self.base.with_storage(await self.memory.bind(actor=ALICE, instance_id=self.agent.id, management_write=True))

    async def facts(self):
        owner = await self.owner()
        return (await asyncio.to_thread(owner.get_memory, agent_name="analyst", user_id="alice"))["facts"]

    async def forget_fact(self, sentence):
        fact_id = next(fact["id"] for fact in await self.facts() if fact["content"] == sentence)
        owner = await self.owner()
        await asyncio.to_thread(owner.delete_fact, fact_id, agent_name="analyst", user_id="alice")

    async def marks(self):
        async with self.sf() as session:
            rows = await session.scalars(select(AgentMemoryMarkRow).order_by(AgentMemoryMarkRow.thread_id))
            return {row.thread_id: row.mark for row in rows}


@pytest.mark.asyncio
async def test_a_later_run_shows_only_what_is_new_also_after_a_restart(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    await synth.run(chat, said(LABELS, 1))
    await synth.run(chat, said(LABELS, 1) + said(BOXES, 2))
    synth.restart()
    await synth.run(chat, said(LABELS, 1) + said(BOXES, 2) + said(MONDAYS, 3))
    assert synth.shown() == [[LABELS], [BOXES], [MONDAYS]]
    assert await synth.marks() == {chat: ["id", "a3"]}


@pytest.mark.asyncio
async def test_a_save_that_finishes_after_a_later_one_leaves_its_mark(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    older = await synth.hand_over(chat, said(LABELS, 1))
    later = await synth.hand_over(chat, said(LABELS, 1) + said(BOXES, 2))
    await synth.save(later)
    await synth.save(older)
    assert await synth.marks() == {chat: ["id", "a2"]}
    synth.shown()
    await synth.run(chat, said(LABELS, 1) + said(BOXES, 2) + said(MONDAYS, 3))
    assert synth.shown() == [[MONDAYS]]


@pytest.mark.asyncio
async def test_a_regenerated_answer_sets_a_new_mark(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    question = HumanMessage(content=LABELS, id="q1")
    await synth.run(chat, [question, AIMessage(content="Noted.", id="first")])
    await synth.run(chat, [question, AIMessage(content="Fine.", id="again")])
    await synth.run(chat, [question, AIMessage(content="Fine.", id="again"), *said(BOXES, 2)])
    assert synth.shown() == [[LABELS], [LABELS], [BOXES]]


@pytest.mark.asyncio
async def test_clearing_leaves_the_mark_so_what_was_learned_stays_cleared(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    await synth.run(chat, said(LABELS, 1))
    owner = await synth.owner()
    await asyncio.to_thread(owner.clear_memory, agent_name="analyst", user_id="alice")
    await synth.run(chat, said(LABELS, 1) + said(BOXES, 2))
    assert synth.shown() == [[LABELS], [BOXES]]
    assert [fact["content"] for fact in await synth.facts()] == [BOXES]


@pytest.mark.asyncio
async def test_a_save_refused_after_a_clearing_sets_no_mark_and_the_next_run_brings_it(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    owner = await synth.owner()
    synth.model.during = lambda: owner.clear_memory(agent_name="analyst", user_id="alice")
    await synth.run(chat, said(LABELS, 1))
    assert await synth.marks() == {}
    await synth.run(chat, said(LABELS, 1) + said(BOXES, 2))
    assert synth.shown() == [[LABELS], [LABELS, BOXES]]
    assert sorted(fact["content"] for fact in await synth.facts()) == sorted([LABELS, BOXES])


@pytest.mark.asyncio
async def test_a_save_made_again_after_a_revision_conflict_sets_its_mark(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    owner = await synth.owner()
    synth.model.during = lambda: owner.create_fact(MONDAYS, agent_name="analyst", user_id="alice")
    await synth.run(chat, said(LABELS, 1))
    assert sorted(fact["content"] for fact in await synth.facts()) == sorted([LABELS, MONDAYS])
    assert await synth.marks() == {chat: ["id", "a1"]}


@pytest.mark.asyncio
async def test_the_next_person_in_a_conversation_shows_only_what_is_new(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat(BOB)
    await join(synth.sf, {"thread_id": chat}, ALICE)
    await synth.run(chat, said(LABELS, 1), actor=BOB)
    await synth.run(chat, said(LABELS, 1) + said(BOXES, 2))
    assert synth.shown() == [[LABELS], [BOXES]]


@pytest.mark.asyncio
async def test_no_mark_is_kept_without_the_admission_of_that_conversation(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat, other = await synth.chat(), await synth.chat()
    runtime = await synth.turn(chat)
    bound = await synth.memory.bind(actor=ALICE, instance_id=synth.agent.id, execution=runtime.context[AGENT_EXECUTION_CONTEXT_KEY])
    managing = await synth.memory.bind(actor=ALICE, instance_id=synth.agent.id, management_write=True)
    for storage, thread_id in ((bound, other), (managing, chat)):
        await asyncio.to_thread(storage.set_extraction_watermark, thread_id, ["id", "a1"], agent_name="analyst")
        assert await asyncio.to_thread(storage.get_extraction_watermark, thread_id, agent_name="analyst") is None
    await asyncio.to_thread(bound.set_extraction_watermark, chat, None, agent_name="analyst")
    assert await synth.marks() == {}
    # A caller that names no time of a hand-over is ordered by the time of its call.
    bound.configure(synth.base._config)
    await asyncio.to_thread(bound.set_extraction_watermark, chat, ["id", "a1"], agent_name="analyst")
    assert await synth.marks() == {chat: ["id", "a1"]}
    # Nor is one that another run wrote read without it.
    await synth.run(other, said(LABELS, 1))
    for storage in (bound, managing):
        assert await asyncio.to_thread(storage.get_extraction_watermark, other, agent_name="analyst") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("gone", ["conversation", "access", "epoch"])
async def test_no_mark_is_written_once_the_admission_is_gone(instances, tmp_path, monkeypatch, gone):
    from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow

    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat(BOB)
    runtime = await synth.turn(chat, BOB)
    bound = await synth.memory.bind(actor=BOB, instance_id=synth.agent.id, execution=runtime.context[AGENT_EXECUTION_CONTEXT_KEY])
    if gone == "conversation":
        await synth.threads.delete(chat, user_id="bob")
    elif gone == "epoch":
        owner = await synth.owner()
        await asyncio.to_thread(owner.clear_memory, agent_name="analyst", user_id="alice")
    else:
        async with synth.sf() as session, session.begin():
            await session.delete(await session.get(AgentInstanceGrantRow, (synth.agent.id, "bob")))
    with pytest.raises(AgentDenied):
        await asyncio.to_thread(bound.set_extraction_watermark, chat, ["id", "a1"], agent_name="analyst")
    assert await synth.marks() == {}


@pytest.mark.asyncio
async def test_the_size_and_the_number_of_marks_are_limited(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch, watermark_max_keys=2)
    chats = [await synth.chat() for _ in range(3)]
    for chat in chats:
        await synth.run(chat, said(LABELS, 1))
    assert sorted(await synth.marks()) == sorted(chats[1:])
    long = "x" * 2000
    await synth.run(chats[2], [HumanMessage(content=BOXES, id="q2"), AIMessage(content="Noted.", id=long)])
    assert (await synth.marks())[chats[2]] == ["id", "a1"]


@pytest.mark.asyncio
async def test_no_limit_on_the_number_of_marks_when_the_setting_says_so(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch, watermark_max_keys=0)
    for _ in range(2):
        await synth.run(await synth.chat(), said(LABELS, 1))
    assert len(await synth.marks()) == 2


@pytest.mark.asyncio
async def test_the_limit_counts_each_synth_by_itself(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch, watermark_max_keys=2)
    first = await synth.chat()
    await synth.run(first, said(LABELS, 1))
    analyst, synth.agent = synth.agent, await create(synth.agents, custody="company", shared_with=BOB)
    busy = [await synth.chat(), await synth.chat()]
    for chat in busy:
        await synth.run(chat, said(LABELS, 1))
    synth.agent = analyst
    second = await synth.chat()
    await synth.run(second, said(LABELS, 1))
    assert sorted(await synth.marks()) == sorted([first, second, *busy])


@pytest.mark.asyncio
async def test_dropping_a_synths_oldest_places_leaves_another_synths_of_the_same_name(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    other = await create(synth.agents, custody="company", shared_with=BOB)
    early, late = datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC)
    async with synth.sf() as session, session.begin():
        await memory_marks.keep_mark(session, synth.agent.id, "t1", ["id", "a"], early)
        await memory_marks.keep_mark(session, synth.agent.id, "t2", ["id", "b"], late)
        await memory_marks.keep_mark(session, other.id, "t1", ["id", "c"], early)
        await memory_marks.drop_oldest_marks(session, synth.agent.id, 1)
    async with synth.sf() as session:
        assert await memory_marks.read_mark(session, synth.agent.id, "t1") is None
        assert await memory_marks.read_mark(session, other.id, "t1") == ["id", "c"]


def test_the_queue_names_the_time_of_a_hand_over_only_while_it_saves_it():
    seen = []
    updater = SimpleNamespace(update_memory=lambda **_save: seen.append(handed_over_at.get()) or True)
    queue = MemoryUpdateQueue(DeerMemConfig(debounce_seconds=300), updater)
    queue.add("t1", said(LABELS, 1))
    queue._process_queue(due_only=False)
    assert seen[0] is not None
    assert handed_over_at.get() is None


def compaction(runtime, going, staying, conversation):
    return SummarizationEvent(thread_id=runtime.context["thread_id"], agent_name="analyst", runtime=runtime, messages_to_summarize=tuple(going), preserved_messages=tuple(staying), conversation=tuple(conversation))


async def compact(synth, chat, going, staying, conversation):
    runtime = await synth.turn(chat)
    await asyncio.to_thread(memory_flush_hook, compaction(runtime, going, staying, conversation))
    await synth.save(await asyncio.to_thread(synth.memory.manager, runtime.context[AGENT_EXECUTION_CONTEXT_KEY], synth.base))


@pytest.mark.asyncio
@pytest.mark.parametrize("mark_lies", ["in the part kept", "in the part that goes"])
async def test_compaction_does_not_bring_back_a_removed_item(instances, tmp_path, monkeypatch, mark_lies):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    history = said(LABELS, 1) + said(BOXES, 2)
    await synth.run(chat, history)
    await synth.forget_fact(LABELS)
    synth.shown()
    if mark_lies == "in the part kept":
        await compact(synth, chat, history[:2], history[2:], history)
    else:
        new = HumanMessage(content=MONDAYS, id="q3")
        await compact(synth, chat, history, [new], [*history, new])
    assert synth.shown() == []
    assert [fact["content"] for fact in await synth.facts()] == [BOXES]


@pytest.mark.asyncio
async def test_a_mark_moved_back_by_compaction_is_ordered_by_its_hand_over(instances, tmp_path, monkeypatch):
    synth = await Synth.start(instances, tmp_path, monkeypatch)
    chat = await synth.chat()
    history = said(LABELS, 1) + said(BOXES, 2)
    await synth.run(chat, history)

    written, keep = threading.Event(), SqlMemoryStorage.set_extraction_watermark

    def noticed(storage, thread_id, watermark, **scope):
        try:
            keep(storage, thread_id, watermark, **scope)
        finally:
            if watermark == ["id", "a1"]:
                written.set()

    monkeypatch.setattr(SqlMemoryStorage, "set_extraction_watermark", noticed)
    release = threading.Event()
    held = [threading.Event() for _ in range(_SYNC_MEMORY_UPDATER_EXECUTOR._max_workers)]

    def hold(entered):
        entered.set()
        assert release.wait(20)

    blockers = [_SYNC_MEMORY_UPDATER_EXECUTOR.submit(hold, entered) for entered in held]
    try:
        for entered in held:
            assert await asyncio.to_thread(entered.wait, 10)
        # The marked answer goes and the first turn stays, so the mark moves back to it, later.
        runtime = await synth.turn(chat)
        await asyncio.to_thread(memory_flush_hook, compaction(runtime, history[2:], history[:2], history))
        await synth.run(chat, history[:2] + said(MONDAYS, 3))
        assert await synth.marks() == {chat: ["id", "a3"]}
    finally:
        release.set()
    for blocker in blockers:
        blocker.result(10)
    assert await asyncio.to_thread(written.wait, 10)
    assert await synth.marks() == {chat: ["id", "a3"]}


@pytest.mark.asyncio
async def test_a_synth_is_not_asked_for_what_holds_for_a_while_and_stores_none(instances, tmp_path, monkeypatch):
    class Busy:
        prompt = ""

        def invoke(self, messages, **_kwargs):
            self.prompt = "\n".join(str(message.content) for message in messages)
            fact = {"content": "Alice is preparing the fair", "category": "context", "confidence": 0.9, "scope": "user", "durability": "temporary", "authority": "descriptive", "from": [1]}
            return AIMessage(content=json.dumps({"newFacts": [fact]}))

    synth = await Synth.start(instances, tmp_path, monkeypatch)
    model = synth.base._llm = Busy()
    await synth.run(await synth.chat(), said("I am preparing the fair.", 1))
    assert "<conversation>" in model.prompt and "for a short time" not in model.prompt
    assert await synth.facts() == []
