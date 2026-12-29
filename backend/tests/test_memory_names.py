"""Memories by name: the numbers, ``bind``, ``remove`` and ``memory_text``."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from itertools import product

import pytest
from _named_memory_backend import NamedMemoryBackend
from langchain_core.messages import AIMessage, HumanMessage

from deerflow.agents.memory import MemoryManager, MemoryManagerError, MemoryNotRemoved, get_memory_manager, reset_memory_manager
from deerflow.agents.memory.manager import InstanceMemoryName, PersonInstanceMemoryName, PersonMemoryName, _scan_backends
from deerflow.agents.memory.names import memory_text
from deerflow.config.memory_config import MemoryConfig, get_memory_config, set_memory_config

BOT = "0123456789abcdef" * 2
MAIN = PersonMemoryName("alice")
HELPER = PersonMemoryName("alice", "helper")
QUOTES = InstanceMemoryName(BOT)


def said(*texts):
    return [HumanMessage(content=text) for text in texts]


@pytest.mark.parametrize(
    ("name", "text"),
    [
        (PersonMemoryName("alice"), "alice"),
        (PersonMemoryName("alice", number=0), "alice"),
        (PersonMemoryName("alice", "__default__"), "alice"),
        (PersonMemoryName("alice", number=1), "alice.main.1"),
        (PersonMemoryName("alice", "__default__", 12), "alice.main.12"),
        (PersonMemoryName("A_1-b", "Data-Analyst"), "A_1-b.agent.data-analyst.0"),
        (PersonMemoryName("alice", "helper", 3), "alice.agent.helper.3"),
        (InstanceMemoryName(BOT), f"{BOT}.bot.1"),
        (InstanceMemoryName(BOT, 1), f"{BOT}.bot.1"),
        (InstanceMemoryName(BOT, 7), f"{BOT}.bot.7"),
        (PersonInstanceMemoryName("alice", BOT), f"alice.with.{BOT}.0"),
        (PersonInstanceMemoryName("A_1-b", BOT, 4), f"A_1-b.with.{BOT}.4"),
    ],
)
def test_the_text_of_a_name(name, text):
    assert memory_text(name) == text


class _Disguised(str):
    """A string that shows itself as something that is not allowed."""

    def __format__(self, spec):
        return "*"

    def __str__(self):
        return "*"

    def __eq__(self, other):
        return False

    __hash__ = str.__hash__

    def lower(self):
        return "*"


def test_a_subclass_of_str_gives_the_text_of_the_string_it_holds():
    assert memory_text(PersonMemoryName(_Disguised("alice"), _Disguised("Helper"))) == "alice.agent.helper.0"
    assert memory_text(PersonMemoryName(_Disguised("alice"), _Disguised("__default__"))) == "alice"
    assert memory_text(InstanceMemoryName(_Disguised(BOT))) == f"{BOT}.bot.1"


def test_no_two_memories_have_one_text():
    # Account ids and agent names that look like the other parts of a text.
    accounts = ["a", "A", "main", "agent", "bot", "with", "default", "__default__", "0", "1", "-", "_", "a-main-1", "a_agent_x_0", "lead-agent", BOT]
    agents = [None, "__default__", "a", "A", "main", "agent", "bot", "with", "default", "0", "1", "-", "lead-agent", BOT]
    numbers = [None, 0, 1, 2, 10, 11, 100]
    memories: dict[str, set[tuple]] = {}
    for account, agent, number in product(accounts, agents, numbers):
        where = "main" if agent in (None, "__default__") else ("agent", agent.lower())
        memories.setdefault(memory_text(PersonMemoryName(account, agent, number)), set()).add((account, where, number or 0))
    for number in (None, 1, 2, 10, 11, 100):
        memories.setdefault(memory_text(InstanceMemoryName(BOT, number)), set()).add((BOT, "instance", number or 1))
    for account, number in product(accounts, numbers):
        memories.setdefault(memory_text(PersonInstanceMemoryName(account, BOT, number)), set()).add((account, ("with", BOT), number or 0))
    assert all(len(meant) == 1 for meant in memories.values()), {text: meant for text, meant in memories.items() if len(meant) > 1}
    assert len({next(iter(meant)) for meant in memories.values()}) == len(memories)
    # A first name of a main chat is the account's id; no other text is an account's id.
    assert {text for text, meant in memories.items() if "." not in text} == set(accounts)
    assert not {"", "*"} & set(memories)


@pytest.mark.parametrize(
    "name",
    [
        *(PersonMemoryName(value) for value in ("", "*", ".", "..", "a.b", "a b", "alice\n", "\nalice", "a/b", "é", None, 7, b"alice")),
        *(PersonMemoryName("alice", value) for value in ("", "*", ".", "a.b", "a_b", "__DEFAULT__", "helper\n", "é", 7)),
        *(PersonMemoryName("alice", agent, number) for agent in (None, "helper") for number in (-1, True, False, 1.0, "1")),
        *(InstanceMemoryName(value) for value in ("", "*", "a.b", BOT[:-1], BOT + "0", BOT + "\n", BOT.upper(), "g" * 32, None)),
        *(InstanceMemoryName(BOT, number) for number in (0, -1, True, 1.0, "1")),
        *(PersonInstanceMemoryName(value, BOT) for value in ("", "a.b", None)),
        *(PersonInstanceMemoryName("alice", value) for value in ("", "helper", BOT.upper(), None)),
        *(PersonInstanceMemoryName("alice", BOT, number) for number in (-1, True, "1")),
        None,
        "alice",
        ("alice", None),
    ],
    ids=repr,
)
def test_what_is_not_clearly_a_name_is_refused(name):
    with pytest.raises(ValueError):
        memory_text(name)


def test_names_without_a_number_compare_and_hash_as_before():
    assert PersonMemoryName("alice") == PersonMemoryName("alice", None, None)
    assert len({PersonMemoryName("alice"), PersonMemoryName("alice", number=None), InstanceMemoryName(BOT), InstanceMemoryName(BOT, None)}) == 2
    assert PersonMemoryName("alice", number=1) != PersonMemoryName("alice")
    assert InstanceMemoryName(BOT, 2) != InstanceMemoryName(BOT)


class _Plain(MemoryManager):
    """A backend that knows nothing of names."""

    def add(self, thread_id, messages, *, agent_name=None, user_id=None, trace_id=None):
        pass

    def get_context(self, user_id, *, agent_name=None, thread_id=None, query=None):
        return ""

    @classmethod
    def from_config(cls, backend_config, *, mode="middleware", **host_hooks):
        return cls(backend_config=backend_config, mode=mode)


class _OnlyBinds(_Plain):
    def bind(self, *, write, read):
        return self


class _OnlyRemoves(_Plain):
    def remove(self, names):
        pass


def test_of_the_bundled_backends_mem0_alone_takes_names():
    bundled = _scan_backends()
    assert bundled.pop("mem0").takes_names()
    backends = [*bundled.values(), _Plain]
    assert len(backends) > 3
    assert not any(backend.takes_names() for backend in backends)
    manager = _Plain()
    with pytest.raises(NotImplementedError, match="bind not supported by _Plain"):
        manager.bind(write=None, read=[MAIN])
    with pytest.raises(NotImplementedError, match="remove not supported by _Plain"):
        manager.remove([MAIN])


@pytest.mark.parametrize("backend", [_OnlyBinds, _OnlyRemoves])
def test_a_backend_with_one_of_the_two_calls_is_not_built(backend):
    assert not backend.takes_names()
    with pytest.raises(ValueError, match="the two together"):
        backend()


def test_the_error_names_what_is_left():
    error = MemoryNotRemoved([MAIN, QUOTES])
    assert isinstance(error, MemoryManagerError)
    assert error.names == (MAIN, QUOTES)


# ── The invented backend that later tests use ──────────────────────────────


@pytest.fixture
def backend():
    before = get_memory_config()
    reset_memory_manager()
    set_memory_config(MemoryConfig(manager_class="_named_memory_backend:NamedMemoryBackend"))
    yield get_memory_manager()
    set_memory_config(before)
    reset_memory_manager()


def test_the_invented_backend_takes_names(backend):
    assert isinstance(backend, NamedMemoryBackend)
    assert type(backend).takes_names()


def test_a_bound_manager_uses_the_names_it_was_given(backend):
    helper = backend.bind(write=HELPER, read=[HELPER])
    helper.add("t1", [*said("tide table"), AIMessage(content="noted")], user_id="bob", agent_name="other")
    main = backend.bind(write=MAIN, read=[MAIN, HELPER])
    asyncio.run(main.aadd("t2", said("lighthouse"), user_id="bob"))

    assert backend.store.texts("alice.agent.helper.0") == ["tide table", "noted"]
    assert backend.store.texts("alice") == ["lighthouse"]
    assert set(backend.store.kept) == {"alice", "alice.agent.helper.0"}
    assert main.get_context("bob", agent_name="other") == "lighthouse\ntide table\nnoted"
    assert helper.get_context("bob") == "tide table\nnoted"
    assert [fact["content"] for fact in main.search("tide", user_id="bob")] == ["tide table"]
    assert len(main.get_memory(user_id="bob")["facts"]) == 3
    assert all(bound for _, bound, _ in backend.store.calls)
    for read in ([], [MAIN, PersonMemoryName("alice", number=0)]):
        with pytest.raises(ValueError):
            backend.bind(write=MAIN, read=read)


def test_a_bound_manager_neither_clears_nor_reloads_and_exports_what_it_reads(backend):
    backend.bind(write=HELPER, read=[HELPER]).add("t", said("tide table"))
    backend.bind(write=MAIN, read=[MAIN]).add("t", said("lighthouse"))
    kept = {text: list(records) for text, records in backend.store.kept.items()}
    bound = backend.bind(write=HELPER, read=[HELPER])

    for call in (bound.clear_memory, bound.delete_memory, bound.reload_memory):
        with pytest.raises(NotImplementedError):
            call(user_id="alice")
    assert backend.store.kept == kept
    assert bound.export_memory(user_id="alice") == bound.get_memory()
    assert [fact["content"] for fact in bound.export_memory(user_id="alice")["facts"]] == ["tide table"]


def test_a_manager_bound_for_reading_only_refuses_a_write(backend):
    reader = backend.bind(write=None, read=[QUOTES])
    for write in (lambda: reader.add("t", said("x")), lambda: reader.add_nowait("t", said("x")), lambda: asyncio.run(reader.aadd("t", said("x")))):
        with pytest.raises(MemoryManagerError, match="reading only"):
            write()
    assert backend.store.kept == {}


def test_a_bound_manager_is_not_asked_what_concerns_the_backend(backend):
    bound = backend.bind(write=MAIN, read=[MAIN])
    for ask in (bound.close, bound.warm, lambda: bound.shutdown_flush(1), lambda: bound.forget_thread("t"), lambda: bound.cancel_by_agent(), lambda: bound.remove([MAIN])):
        with pytest.raises(MemoryManagerError, match="asked of the backend"):
            ask()
    assert backend.warm() and backend.forget_thread("t")


def test_what_was_handed_over_is_stored_late_under_its_earlier_name(backend):
    backend.store.hold = True
    backend.bind(write=QUOTES, read=[QUOTES]).add("t", said("old order"))
    backend.remove([QUOTES])
    assert backend.store.kept == {}

    backend.store.store_late()
    assert backend.store.texts(f"{BOT}.bot.1") == ["old order"]
    cleared = InstanceMemoryName(BOT, 2)
    assert backend.bind(write=cleared, read=[cleared]).get_context(None) == ""

    backend.remove([QUOTES])
    backend.remove([QUOTES])
    assert backend.store.kept == {}


def test_a_refused_removal_leaves_those_names_and_removes_the_others(backend):
    for name in (MAIN, HELPER, QUOTES):
        backend.bind(write=name, read=[name]).add("t", said("kept"))
    backend.store.refuse(MAIN, QUOTES)
    with pytest.raises(MemoryNotRemoved) as refused:
        backend.remove([MAIN, HELPER, QUOTES])
    assert refused.value.names == (MAIN, QUOTES)
    assert set(backend.store.kept) == {"alice", f"{BOT}.bot.1"}

    backend.store.refused.clear()
    backend.store.refuse_all = True
    with pytest.raises(MemoryNotRemoved):
        backend.remove([MAIN])
    backend.store.refuse_all = False
    backend.remove([MAIN, QUOTES])
    assert backend.store.kept == {}


@dataclass(frozen=True)
class _GroupName:
    """A kind of name the backend has never heard of."""

    user_id: str
    agent_name: str | None = None
    number: int | None = None


def test_a_kind_of_name_the_backend_does_not_know_is_refused(backend):
    backend.bind(write=MAIN, read=[MAIN]).add("t", said("lighthouse"))
    group = _GroupName("alice")
    for write, read in ((group, [MAIN]), (None, [group]), (MAIN, [MAIN, group])):
        with pytest.raises(ValueError):
            backend.bind(write=write, read=read)
    with pytest.raises(MemoryNotRemoved) as refused:
        backend.remove([group, MAIN])
    assert refused.value.names == (group,)
    assert backend.store.kept == {}
