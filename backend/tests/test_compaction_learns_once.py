"""Compacting a conversation hands the memory only what it has not learned yet.

The scripted model keeps every sentence of ``FACTS`` found in its input, so a deleted fact
reappears only if its message reaches the model a second time.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
import threading
from collections import OrderedDict
from concurrent.futures import Future
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.core.updater import _SYNC_MEMORY_UPDATER_EXECUTOR
from deerflow.agents.memory.manager import takes_argument
from deerflow.agents.memory.summarization_hook import memory_flush_hook
from deerflow.agents.middlewares import memory_middleware
from deerflow.agents.middlewares.dynamic_context_middleware import _DYNAMIC_CONTEXT_REMINDER_KEY
from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
from deerflow.agents.middlewares.summarization_middleware import DeerFlowSummarizationMiddleware, SummarizationEvent
from deerflow.config.memory_config import MemoryConfig
from deerflow.config.pii_redaction_config import PiiRedactionConfig

QUEUE_MODULE = "deerflow.agents.memory.backends.deermem.deermem.core.queue"
HOOK_MODULE = "deerflow.agents.memory.summarization_hook"
TEA = "My favorite beverage is oolong tea."
RUST = "My preferred programming language is Rust."
NEOVIM = "My preferred editor is Neovim."
AUTUMN = "My favorite season is autumn."
FACTS = (TEA, RUST, NEOVIM, AUTUMN)
USER = "alice"
THREAD = "travel-plans"
REDACTED = PiiRedactionConfig(enabled=True, token_secret="only-for-this-test")


def human(text: str, message_id: str, **extra: Any) -> HumanMessage:
    return HumanMessage(content=text, id=message_id, additional_kwargs=extra)


def reply(message_id: str, text: str = "Noted.") -> AIMessage:
    return AIMessage(content=text, id=message_id)


def tool_step(number: int) -> list:
    call = {"name": "search", "args": {}, "id": f"call-{number}"}
    return [AIMessage(content="", id=f"step-{number}", tool_calls=[call]), ToolMessage(content="found", tool_call_id=f"call-{number}", id=f"result-{number}")]


class Remembering:
    """Scripted extraction model."""

    def __init__(self) -> None:
        self.shown: list[str] = []

    def invoke(self, messages: list, **_kwargs: Any) -> AIMessage:
        text = str(messages[-1].content).split("<conversation>", 1)[1].split("</conversation>", 1)[0]
        self.shown.append(text)
        # A memory in the database numbers the messages and asks in which one a fact stands.
        parts = re.split(r"\[#\w+-(\d+)\] ", text)
        messages = list(zip(map(int, parts[1::2]), parts[2::2], strict=True))
        form = {"category": "preference", "confidence": 0.95, "scope": "user", "durability": "durable", "authority": "descriptive"}
        facts = [{"content": fact, **form, **({"from": [number for number, said in messages if fact in said]} if messages else {})} for fact in FACTS if fact in text]
        return AIMessage(content=json.dumps({"user": {}, "history": {}, "newFacts": facts, "factsToRemove": []}))


class Chat:
    """One conversation with the real save after a run, the real compaction and the real memory."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch, *, agent_name: str | None = None, **hooks: Any) -> None:
        self.folder, self.agent_name, self.hooks = folder, agent_name, hooks
        self.model = Remembering()
        self.messages: list = []
        self.runtime = SimpleNamespace(context={"thread_id": THREAD, "user_id": USER, **({"agent_name": agent_name} if agent_name else {})})
        self.memory = self._open()
        self.background: list[Future] = []
        submit = _SYNC_MEMORY_UPDATER_EXECUTOR.submit
        monkeypatch.setattr(_SYNC_MEMORY_UPDATER_EXECUTOR, "submit", lambda *args, **kwargs: self.background.append(submit(*args, **kwargs)) or self.background[-1])
        monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: self.memory)
        monkeypatch.setattr(HOOK_MODULE + ".get_memory_config", lambda: MemoryConfig(enabled=True))

    def _open(self) -> DeerMem:
        return DeerMem.from_config({"storage_path": str(self.folder), "retrieval_adapter": "", "host_llm": self.model}, **self.hooks)

    def restart(self) -> None:
        for write in self.background:
            write.result(10)
        self.memory._storage.close()
        self.memory = self._open()

    def end_run(self) -> None:
        MemoryMiddleware(agent_name=self.agent_name, memory_config=MemoryConfig(enabled=True)).after_agent({"messages": list(self.messages)}, self.runtime)

    def save(self) -> None:
        assert self.memory._queue.flush_sync(10)

    def compact(self, keep: int, *, by_hand: bool = False) -> None:
        model = MagicMock()
        model.with_config.return_value = model
        model.invoke.return_value = SimpleNamespace(text="A short summary.")

        async def answer(*_args: Any, **_kwargs: Any) -> SimpleNamespace:
            return SimpleNamespace(text="A short summary.")

        model.ainvoke = answer
        middleware = DeerFlowSummarizationMiddleware(model=model, trigger=("messages", 2), keep=("messages", keep), token_counter=len, before_summarization=[memory_flush_hook])
        state = {"messages": list(self.messages)}
        if by_hand:
            result = asyncio.run(middleware.acompact_state(state, self.runtime, force=True, raise_on_failure=True))
        else:
            result = middleware.compact_state(state, self.runtime)
        assert result is not None
        self.messages = list(result.preserved_messages)

    def remembered(self) -> set[str]:
        return {fact["content"] for fact in self.memory.get_memory(agent_name=self.agent_name, user_id=USER)["facts"]}

    def forget(self, content: str) -> None:
        for fact in self.memory.get_memory(agent_name=self.agent_name, user_id=USER)["facts"]:
            if fact["content"] == content:
                self.memory.delete_fact(fact["id"], agent_name=self.agent_name, user_id=USER)
        assert content not in self.remembered()


@pytest.fixture
def chat(tmp_path, monkeypatch):
    with _no_timers():
        yield Chat(tmp_path, monkeypatch)


@contextmanager
def _no_timers():
    with patch(QUEUE_MODULE + ".threading.Timer"), patch(QUEUE_MODULE + ".time.sleep"):
        yield


@pytest.mark.parametrize("restarted", [False, True], ids=["same-process", "after-restart"])
@pytest.mark.parametrize("by_hand", [False, True], ids=["automatic", "by-hand"])
@pytest.mark.parametrize("agent_name", [None, "researcher"], ids=["main-chat", "custom-agent"])
def test_a_removed_item_stays_removed_when_the_last_learned_message_is_kept(tmp_path, monkeypatch, restarted, by_hand, agent_name):
    with _no_timers():
        chat = Chat(tmp_path, monkeypatch, agent_name=agent_name)
        chat.messages = [human(TEA, "q1"), reply("a1"), human("And the weather?", "q2"), reply("a2")]
        chat.end_run()
        chat.save()
        assert chat.remembered() == {TEA}
        chat.forget(TEA)
        if restarted:
            chat.restart()

        calls = len(chat.model.shown)
        chat.compact(keep=2, by_hand=by_hand)
        assert chat.memory._queue.pending_count == 0
        chat.save()

        assert chat.remembered() == set()
        assert len(chat.model.shown) == calls, "nothing new was in the older part, so no model is asked"


def test_a_hidden_message_that_counts_is_known_as_learned(tmp_path, monkeypatch):
    """The host says which hidden messages count; the conversation has to be read the same way."""
    with _no_timers():
        chat = Chat(tmp_path, monkeypatch, should_keep_hidden_message=lambda extra: extra.get("counts", False))
        chat.messages = [human("Which drink?", "q1"), reply("a1"), human(TEA, "answer", hide_from_ui=True, counts=True), reply("a2"), human("Go on.", "q2"), reply("a3")]
        chat.end_run()
        chat.save()
        assert chat.remembered() == {TEA}
        chat.forget(TEA)

        chat.compact(keep=2)
        chat.save()

    assert chat.remembered() == set()


@pytest.mark.parametrize("restarted", [False, True], ids=["same-process", "after-restart"])
def test_only_what_follows_the_last_learned_message_is_learned_when_that_message_goes(chat, restarted):
    chat.messages = [human(TEA, "q1"), reply("a1")]
    chat.end_run()
    chat.save()
    chat.forget(TEA)
    if restarted:
        chat.restart()

    chat.messages += [human(RUST, "q2"), reply("a2"), human("Go on.", "q3"), *tool_step(1)]
    chat.compact(keep=2)
    chat.save()

    assert chat.remembered() == {RUST}
    assert TEA not in chat.model.shown[-1]


def test_replies_after_a_learned_question_that_is_kept_are_still_learned(chat):
    """The question is put in front of the kept part, but what followed it was never learned."""
    chat.messages = [human(TEA, "q1"), reply("a1"), human("Anything else?", "q2")]
    chat.end_run()
    chat.save()
    chat.forget(TEA)

    chat.messages += [reply("a2", RUST), *tool_step(1), *tool_step(2)]
    chat.compact(keep=2)
    assert [message.id for message in chat.messages] == ["q2", "step-2", "result-2"]
    chat.save()

    assert chat.remembered() == {RUST}


def test_a_question_that_nobody_answered_yet_is_learned_when_it_goes(chat):
    """What is left to learn may be a question alone, without a reply beside it."""
    chat.messages = [human(TEA, "q1"), reply("a1")]
    chat.end_run()
    chat.save()

    chat.messages += [human(RUST, "q2"), *tool_step(1), human("Quickly please.", "q3"), *tool_step(2)]
    chat.compact(keep=2)
    chat.save()

    assert chat.remembered() == {TEA, RUST}


def test_a_conversation_that_was_never_learned_is_learned_whole(chat):
    chat.messages = [human(TEA, "q1"), reply("a1"), human(RUST, "q2"), *tool_step(1)]
    chat.compact(keep=2)
    chat.save()
    assert chat.remembered() == {TEA}
    chat.end_run()


def test_everything_is_learned_when_the_last_learned_message_is_nowhere(chat):
    """Its answer was made again, for example: nothing says how far the memory got."""
    chat.messages = [human(TEA, "q1"), reply("a1"), human(RUST, "q2"), reply("a2")]
    chat.end_run()
    chat.save()
    chat.forget(TEA)

    chat.messages = [*chat.messages[:3], reply("a2-again"), human("Go on.", "q3"), *tool_step(1)]
    chat.compact(keep=2)
    chat.save()

    assert chat.remembered() == {TEA, RUST}


def test_a_renamed_last_learned_message_leaves_nothing_out(chat):
    """The date note takes the id of the question it is put before."""
    chat.messages = [human(TEA, "q1"), reply("a1"), human(RUST, "q2")]
    chat.end_run()
    chat.save()
    note = SystemMessage(content="Today is Monday.", id="q2", additional_kwargs={"hide_from_ui": True, _DYNAMIC_CONTEXT_REMINDER_KEY: True})
    chat.messages = [*chat.messages[:2], note, human(RUST, "q2__user"), reply("a2", NEOVIM), human("Go on.", "q3"), *tool_step(1)]
    chat.compact(keep=2)
    chat.save()

    assert chat.remembered() == {TEA, RUST, NEOVIM}


@pytest.mark.parametrize("restarted", [False, True], ids=["same-process", "after-restart"])
@pytest.mark.parametrize(
    ("before", "followed_by"),
    [([], []), ([human("Hello.", "q0"), reply("a0")], [reply("a1b", RUST)])],
    ids=["nothing-new", "something-new"],
)
def test_a_learned_question_that_is_kept_is_not_learned_by_the_next_run(chat, restarted, before, followed_by):
    """A run that goes on without a new question keeps the old one, while the last learned reply goes."""
    note = SystemMessage(content="Today is Monday.", id="note", additional_kwargs={"hide_from_ui": True, _DYNAMIC_CONTEXT_REMINDER_KEY: True})
    chat.messages = [*before, human(TEA, "q1"), note, reply("a1")]
    chat.end_run()
    chat.save()
    chat.forget(TEA)

    chat.messages += [*followed_by, *tool_step(1), *tool_step(2)]
    chat.compact(keep=2)
    assert [message.id for message in chat.messages] == ["q1", "note", "step-2", "result-2"]
    chat.save()
    if restarted:
        chat.restart()
    chat.messages += [reply("a2", NEOVIM)]
    chat.end_run()
    chat.save()

    assert chat.remembered() == {NEOVIM} | ({RUST} if followed_by else set())


def test_a_compaction_does_not_wait_until_the_moved_mark_is_stored(chat):
    chat.messages = [human(TEA, "q1"), reply("a1")]
    chat.end_run()
    chat.save()
    stored = threading.Event()
    write = chat.memory._storage.set_extraction_watermark

    def slow(*args: Any, **kwargs: Any) -> None:
        assert stored.wait(10)
        write(*args, **kwargs)

    chat.memory._storage.set_extraction_watermark = slow
    chat.messages += [*tool_step(1), *tool_step(2)]
    chat.compact(keep=2)
    assert [write.done() for write in chat.background] == [False]
    stored.set()
    chat.restart()
    assert chat.memory._storage.get_extraction_watermark(THREAD, agent_name="__default__", user_id=USER) == ["id", "q1"]


def test_several_compactions_in_one_run_learn_each_message_once(chat):
    chat.messages = [human(TEA, "q1"), reply("a1")]
    chat.end_run()
    chat.save()
    chat.forget(TEA)

    chat.messages += [human(RUST, "q2"), reply("a2"), human("Go on.", "q3"), *tool_step(1)]
    chat.compact(keep=4)
    chat.messages += [human(NEOVIM, "q4"), reply("a4"), human("And on.", "q5"), *tool_step(2)]
    chat.compact(keep=4)
    chat.messages += [*tool_step(3), human(AUTUMN, "q6"), reply("a6")]
    chat.compact(keep=2)
    chat.save()
    chat.end_run()
    chat.save()

    assert chat.remembered() == {RUST, NEOVIM, AUTUMN}
    shown = "".join(chat.model.shown[1:])
    assert [shown.count(fact) for fact in (TEA, RUST, NEOVIM, AUTUMN)] == [0, 1, 1, 1]


def test_nothing_is_lost_beside_a_save_that_still_waits(chat):
    """How far that save will get is not known yet, so the older part is handed over from the last mark."""
    chat.messages = [human(TEA, "q1"), reply("a1")]
    chat.end_run()
    chat.save()
    chat.forget(TEA)
    chat.messages += [human(RUST, "q2"), reply("a2")]
    chat.end_run()

    chat.messages += [human(NEOVIM, "q3"), *tool_step(1)]
    chat.compact(keep=2)
    chat.save()

    assert chat.remembered() == {RUST}
    chat.messages.append(reply("a3"))
    chat.end_run()
    chat.save()
    assert chat.remembered() == {RUST, NEOVIM}


def test_a_mark_set_after_the_hand_over_takes_nothing_away(chat):
    """Another process may finish a later run first. It never saw the older part."""
    chat.messages = [human(TEA, "q1"), reply("a1"), human(RUST, "q2"), reply("a2"), human("Go on.", "q3")]
    chat.compact(keep=3)
    chat.memory._storage.set_extraction_watermark(THREAD, ["id", "q3"], agent_name=chat.memory._queue._items[0].agent_name, user_id=USER)
    chat.save()
    assert chat.remembered() == {TEA}


def test_a_message_without_an_id_is_always_handed_over(chat):
    chat.messages = [human(TEA, "q1"), reply("a1")]
    chat.end_run()
    chat.save()
    without_id = HumanMessage(content=RUST)
    going = [chat.messages[0], without_id, chat.messages[1]]
    chat.memory.add_nowait(THREAD, going, user_id=USER, conversation=going)
    chat.save()
    assert chat.remembered() == {TEA, RUST}


def test_looking_for_the_last_learned_message_asks_nothing_of_the_host(tmp_path, monkeypatch):
    asked: list[str | None] = []
    with _no_timers():
        chat = Chat(tmp_path, monkeypatch, may_write=lambda user_id: asked.append(user_id) or True)
        chat.messages = [human(TEA, "q1"), reply("a1"), human(RUST, "q2"), reply("a2")]
        chat.end_run()
        chat.save()
        asked.clear()
        chat.compact(keep=2)
    assert asked == []


def test_a_mark_that_is_dropped_while_it_is_looked_up_breaks_nothing(tmp_path):
    """The queue's worker may drop the oldest mark at the moment a compaction asks for it."""
    memory = DeerMem.from_config({"storage_path": str(tmp_path), "retrieval_adapter": "", "watermark_max_keys": 1})
    updater = memory._updater
    key = (THREAD, USER, "helper")
    workers: list[threading.Thread] = []

    class DroppedMeanwhile(OrderedDict):
        def __contains__(self, wanted: object) -> bool:
            found = super().__contains__(wanted)
            if not workers:
                workers.append(threading.Thread(target=updater._watermark_set, args=(("other", USER, "helper"), ("id", "x"))))
                workers[0].start()
                workers[0].join(0.5)
            return found

    updater._watermarks = DroppedMeanwhile({key: ("id", "a1")})
    assert updater._watermark_get(key) == ("id", "a1")
    workers[0].join(10)
    assert list(updater._watermarks) == [("other", USER, "helper")]


class Backend:
    """The hand-over of a backend that is not the default one."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []


class AsToday(Backend):
    def add_nowait(self, thread_id, messages, *, agent_name=None, user_id=None):
        self.calls.append({"messages": messages})


class Anything(Backend):
    def add_nowait(self, thread_id, messages, **kwargs):
        self.calls.append({"messages": messages, **kwargs})


class Named(Backend):
    def add_nowait(self, thread_id, messages, *, agent_name=None, user_id=None, conversation=None):
        self.calls.append({"messages": messages, "conversation": conversation})


def _event(going: list, kept: list, conversation: list) -> SummarizationEvent:
    runtime = SimpleNamespace(context={"thread_id": THREAD, "user_id": USER})
    return SummarizationEvent(tuple(going), tuple(kept), THREAD, None, runtime, conversation=tuple(conversation))


def _hand_over(backend: Backend, event: SummarizationEvent, monkeypatch, pii: PiiRedactionConfig | None = None) -> dict[str, Any]:
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: backend)
    monkeypatch.setattr(HOOK_MODULE + ".get_memory_config", lambda: MemoryConfig(enabled=True))
    memory_flush_hook(event, pii)
    (call,) = backend.calls
    return call


@pytest.mark.parametrize("backend", [AsToday, Anything])
def test_a_backend_that_does_not_name_the_conversation_is_called_as_before(backend, monkeypatch):
    q1, a1, q2 = human(TEA, "q1"), reply("a1"), human(RUST, "q2")
    call = _hand_over(backend(), _event([q1, a1], [q2], [q1, a1, q2]), monkeypatch)
    assert [message.id for message in call["messages"]] == ["q1", "a1"]
    assert "conversation" not in call


def test_a_backend_that_names_the_conversation_gets_it_in_its_order_and_redacted(monkeypatch):
    q1, a1 = human("Write to bob@example.com.", "q1"), reply("a1")
    call = _hand_over(Named(), _event([a1], [q1], [q1, a1]), monkeypatch, REDACTED)
    assert [message.id for message in call["conversation"]] == ["q1", "a1"]
    assert "bob@example.com" not in str(call["conversation"])


def _letters() -> dict[str, list]:
    """Older parts with personal data, each with the question between them that is kept."""
    mail = "Write to bob@example.com, please."
    call = AIMessage(content="", id="s1", tool_calls=[{"name": "send", "args": {"to": "bob@example.com"}, "id": "c1"}])
    plain = [human(mail, "q1", original_user_content=mail, deerflow_ui_locale="xx"), reply("a1", "Sent to bob@example.com."), human(mail, "q2"), call, reply("a2")]
    copied = [message.model_copy(update={"additional_kwargs": {"shared_history": {"publication_id": "copy"}}}) for message in plain[:2]]
    return {
        "own": plain,
        "copied": [*copied, *plain[2:], human(mail, "q3")],
        "without-an-id": [plain[0], HumanMessage(content=mail), *plain[1:]],
        "same-id-twice": [plain[0], human("Or to ann@example.com.", "q1"), *plain[1:]],
    }


@pytest.mark.parametrize("redaction", [None, REDACTED], ids=["plain", "redacted"])
@pytest.mark.parametrize("imported_history", [None, "copy"], ids=["own-thread", "copied-thread"])
@pytest.mark.parametrize("letters", list(_letters()))
def test_what_is_handed_over_is_the_same_with_and_without_the_order(monkeypatch, letters, imported_history, redaction):
    messages = _letters()[letters]
    kept = [message for message in messages if message.id == "q2"]
    going = [message for message in messages if message.id != "q2"]
    event = dataclasses.replace(_event(going, kept, messages), imported_history=imported_history)
    event.runtime.context["locale"] = "zh-CN"
    ordered, as_before = (_hand_over(backend, event, monkeypatch, redaction) for backend in (Named(), AsToday()))
    assert ordered["messages"] == as_before["messages"] != []
    assert ordered["conversation"]
    assert all(message.additional_kwargs["deerflow_ui_locale"] == "zh-CN" for message in ordered["messages"])
    if redaction:
        assert "@example.com" not in str(ordered)


@pytest.mark.parametrize(
    "going",
    [[human(TEA, "q1"), reply("a1")], [human(TEA, "q1")], [human(TEA, "q1"), reply("q1")]],
    ids=["with-its-reply", "question-alone", "two-share-an-id"],
)
def test_an_import_mark_only_in_the_kept_part_changes_nothing_that_is_handed_over(monkeypatch, going):
    mark = {"shared_history": {"publication_id": "copy"}}
    kept = [human("Copied.", "q0", **mark)]
    event = _event(going, kept, [*kept, *going])
    ordered, as_before = (_hand_over(backend, event, monkeypatch, REDACTED) for backend in (Named(), AsToday()))
    assert ordered["messages"] == as_before["messages"]
    assert [message.id for message in ordered["messages"]] == [message.id for message in going]


def test_nothing_of_other_people_in_a_copied_conversation_is_handed_over(monkeypatch):
    mark = {"shared_history": {"publication_id": "copy"}}
    theirs = [human(RUST, "q0", **mark), AIMessage(content=NEOVIM, id="a0", additional_kwargs=mark)]
    q1, a1, q2 = human(TEA, "q1"), reply("a1", AUTUMN), human("Go on.", "q2")
    event = dataclasses.replace(_event([*theirs, q1, a1], [q2], [*theirs, q1, a1, q2]), imported_history="copy")

    call = _hand_over(Named(), event, monkeypatch)

    assert [message.id for message in call["messages"]] == ["q1"]
    assert [message.id for message in call["conversation"]] == ["q1", "q2"]


def test_each_message_is_redacted_once(monkeypatch):
    redacted: list[str] = []

    def counted(messages: list, config: PiiRedactionConfig | None) -> list:
        redacted.extend(message.id for message in messages)
        return memory_middleware.redact_queued_messages(messages, config)

    monkeypatch.setattr(HOOK_MODULE + ".redact_queued_messages", counted)
    messages = _letters()["own"]
    _hand_over(Named(), _event([*messages[:2], *messages[3:]], [messages[2]], messages), monkeypatch, REDACTED)
    assert redacted == ["q1", "a1", "q2", "s1", "a2"]


def test_the_older_part_is_handed_over_when_the_conversation_cannot_be_prepared(monkeypatch):
    arguments: dict[str, Any] = {}
    arguments["again"] = arguments
    endless = AIMessage(content="", id="s1")
    endless.tool_calls = [{"name": "search", "args": arguments, "id": "c1"}]
    q1, a1 = human(TEA, "q1"), reply("a1")
    call = _hand_over(Named(), _event([q1, a1], [endless], [q1, a1, endless]), monkeypatch, REDACTED)
    assert [message.id for message in call["messages"]] == ["q1", "a1"]
    assert call["conversation"] is None


def test_a_backend_is_told_nothing_of_an_order_that_is_not_known(monkeypatch):
    call = _hand_over(Named(), _event([human(TEA, "q1"), reply("a1")], [], []), monkeypatch)
    assert call["conversation"] is None


def test_an_event_without_the_conversation_is_handed_over_whole(chat):
    chat.messages = [human(TEA, "q1"), reply("a1")]
    chat.end_run()
    chat.save()
    chat.forget(TEA)
    memory_flush_hook(SummarizationEvent(tuple(chat.messages), (), THREAD, None, chat.runtime))
    chat.save()
    assert chat.remembered() == {TEA}


def test_only_a_named_argument_counts_as_taken():
    assert takes_argument(Named().add_nowait, "conversation")
    assert not takes_argument(Anything().add_nowait, "conversation")
    assert not takes_argument(MagicMock(), "conversation")
    assert not takes_argument(object(), "conversation")
