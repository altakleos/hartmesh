"""Searching a person's own memories together with those of the instances they own.

A small boatyard: Alice asks her main chat and her agent for the tides, and the
instance "Boathouse", which Bob works with too. "Kestrel" is a boat. DeerMem's
part runs on files alone, the host's part on SQLite and on PostgreSQL.
"""

import asyncio
import itertools
import json
import logging
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from types import SimpleNamespace

import _storage_spaces_test_support
import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import create_async_engine
from test_agent_instance_memory import setup_memory, stored_memory
from test_agent_instances import create, definition, make_instances, owned_by, pending_creation
from test_agent_instances import instances as instances
from test_memory_manager_interface import _MinimalBackend

from deerflow.agent_instances import memory_search
from deerflow.agent_instances.contract import AgentDenied, DefinitionSnapshot
from deerflow.agent_instances.memory import SqlMemoryStorage
from deerflow.agent_instances.memory_search import MemorySearchRefused, search_memories
from deerflow.agents.memory import InstanceMemoryName, MemoryCorruptionError, PersonMemoryName
from deerflow.agents.memory import manager as manager_module
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.core.relevance import build_idf, lexical_relevance, order_facts_for_query, rank_matching_facts, tokenize
from deerflow.agents.memory.backends.deermem.deermem.core.storage import FileMemoryStorage, MemoryStorageCorruption
from deerflow.agents.memory.manager import MemoryManager, memory_execution_scope
from deerflow.config import agents_api_config, memory_config
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence import memory_uses
from deerflow.persistence.agent_instances.model import AgentInstanceRow, AgentMemoryRow
from deerflow.persistence.engine import SQLITE_CONNECT_ARGS
from deerflow.persistence.memory_items import MemoryItemRow
from deerflow.persistence.spaces.files import SpaceFileOperationRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.spaces.contract import PrincipalRef, SpaceConflict
from deerflow.spaces.principals import HostPrincipalResolver
from deerflow.spaces.service import SpaceOperationPending
from deerflow.utils import file_io

QUESTION = "Kestrel varnish причал"
MAIN, TIDES = PersonMemoryName("alice"), PersonMemoryName("alice", "tides")


def fact(key, content, confidence=0.5, *, category="context", source=None):
    return {"id": key, "content": content, "confidence": confidence, "category": category, "source": source or f"thread-of-{key}"}


ITEMS = {
    "main": [
        fact("m1", "Varnish tins are under the stairs", 0.9),
        fact("m2", "Varnish the oars in April", 0.4),
        fact("m3", "Varnish the mast in October", 0.4),
        fact("m4", "Лодочная станция закрыта зимой", 1.0),
        fact("m5", "The gate sticks when it rains", 0.9),
    ],
    "tides": [fact("t1", "Moor Kestrel at the north ramp"), fact("t2", "Kestrel floats off at half tide"), fact("t3", "Tow Kestrel behind the launch", 0.2)],
    "boathouse": [fact("h1", "Kestrel needs new varnish every spring", 0.3), fact("h2", "Старый причал скользкий после дождя", 0.3), fact("h3", "Ключи лежат в синем ящике", 1.0)],
}
RANKED = ["h2", "h1", "m1", "t1", "t2", "m2", "m3", "t3"]


def deermem(tmp_path, **settings):
    return DeerMem(backend_config={"storage_path": str(tmp_path / "private"), "token_counting": "char", "debounce_seconds": 300, **settings})


def keep(manager, agent_name, facts, *, user_id="alice"):
    manager.import_memory({"facts": facts}, agent_name=agent_name, user_id=user_id)


def ids(results):
    return [result["id"] for result in results]


def files(tmp_path):
    return {str(path): path.read_bytes() for path in (tmp_path / "private").rglob("*") if path.is_file() and path.suffix in (".md", ".json")}


# ── The contract and the default backend, without a host ──────────────────


def test_every_backend_but_deermem_and_mem0_keeps_the_default_that_raises():
    with pytest.raises(NotImplementedError, match="search_memories not supported by _MinimalBackend"):
        _MinimalBackend().search_memories("q", [MAIN])
    others = {name: backend for name, backend in manager_module._scan_backends().items() if name not in ("deermem", "mem0")}
    assert {"noop", "honcho", "openviking"} <= set(others)
    assert all(backend.search_memories is MemoryManager.search_memories for backend in others.values())


def test_spellings_of_the_same_bucket_are_merged_under_the_one_given_first(tmp_path):
    manager = deermem(tmp_path)
    keep(manager, "tides", ITEMS["tides"])
    keep(manager, None, ITEMS["main"])
    upper, main_bucket = PersonMemoryName("alice", "Tides"), PersonMemoryName("alice", "__default__")
    for first, second, kept in ((upper, TIDES, ["t1", "t2", "t3"]), (TIDES, upper, ["t1", "t2", "t3"]), (MAIN, main_bucket, ["m1", "m2", "m3"]), (main_bucket, MAIN, ["m1", "m2", "m3"])):
        results = manager.search_memories(QUESTION, [first, second], 10)
        assert ids(results) == kept
        assert all(result["memory"] is first for result in results)


def test_items_left_under_the_earlier_name_of_the_main_chat_come_once(tmp_path):
    earlier = PersonMemoryName("alice", "lead-agent")
    for number, order in enumerate(((earlier, MAIN), (MAIN, earlier))):
        manager = deermem(tmp_path / str(number))
        keep(manager, None, [fact("m1", "Varnish tins are under the stairs")])
        keep(manager, "lead-agent", [fact("l1", "Kestrel sank once")])
        left = tmp_path / str(number) / "private" / "users" / "alice" / "agents" / "lead-agent"
        assert list(left.glob("facts/**/*.md"))
        # Alone it is read where it is, and is in the cache when the main chat's memory takes the items in.
        assert ids(manager.search_memories(QUESTION, [earlier])) == ["l1"]
        for _ in range(2):
            results = manager.search_memories(QUESTION, list(order))
            assert [(result["id"], result["memory"]) for result in results] == [("l1", MAIN), ("m1", MAIN)]
        assert manager.search_memories(QUESTION, [earlier]) == []


def test_an_agent_that_is_really_called_lead_agent_keeps_its_items(tmp_path):
    manager, earlier = deermem(tmp_path), PersonMemoryName("alice", "lead-agent")
    keep(manager, None, [fact("m1", "Varnish tins are under the stairs")])
    keep(manager, "lead-agent", [fact("m1", "Kestrel sank once")])
    (tmp_path / "private" / "users" / "alice" / "agents" / "lead-agent" / "config.yaml").write_text("name: lead-agent\n", encoding="utf-8")
    assert {(result["id"], result["memory"]) for result in manager.search_memories(QUESTION, [earlier, MAIN])} == {("m1", MAIN), ("m1", earlier)}


@pytest.mark.parametrize("settings", [{"fact_eviction_policy": "hybrid-v1"}, {"fact_eviction_shadow_enabled": True}])
def test_a_persons_memories_and_their_use_stay_as_they_are(tmp_path, settings):
    manager = deermem(tmp_path, **settings)
    keep(manager, "tides", ITEMS["tides"])
    # The search of one memory does record a use, so that this test can tell.
    assert manager.search("Kestrel", agent_name="tides", user_id="alice")
    before, used = files(tmp_path), manager._storage.get_fact_usage(agent_name="tides", user_id="alice")
    assert used and manager.search_memories("Kestrel", [TIDES])
    assert (files(tmp_path), manager._storage.get_fact_usage(agent_name="tides", user_id="alice")) == (before, used)


def test_what_other_memories_and_other_categories_hold_does_not_move_the_answer(tmp_path):
    manager = deermem(tmp_path)
    keep(manager, None, ITEMS["main"])
    keep(manager, "tides", ITEMS["tides"])
    names = [MAIN, TIDES]
    before = manager.search_memories(QUESTION, names, 10, category="context")
    assert ids(before) == ["m1", "t1", "t2", "m2", "m3", "t3"]
    crowd = [fact(f"x{number}", f"Kestrel went out on trip {number}") for number in range(30)]
    keep(manager, "other", crowd)
    keep(manager, None, crowd, user_id="bob")
    assert manager.search_memories(QUESTION, names, 10, category="context") == before
    keep(manager, "tides", ITEMS["tides"] + [{**item, "category": "goal"} for item in crowd])
    changed = manager.search_memories(QUESTION, names, 10, category="context")
    assert [(item["id"], item["memory"]) for item in changed] == [(item["id"], item["memory"]) for item in before]
    # Without the filter those items count, for the order as well.
    assert ids(manager.search_memories(QUESTION, names, 100))[: len(before)] != ids(before)


def test_the_answer_is_the_same_under_every_setting_for_retrieval(tmp_path, monkeypatch):
    keep(deermem(tmp_path), None, ITEMS["main"])
    keep(deermem(tmp_path), "tides", ITEMS["tides"])
    asked = []
    for settings in ({}, {"retrieval_relevance_enabled": True, "retrieval_relevance_weight": 0.1, "retrieval_diversity_weight": 1.0}, {"retrieval_adapter": ""}, {"storage_class": "markdown"}):
        manager = deermem(tmp_path, **settings)
        monkeypatch.setattr(manager._storage, "search_facts", lambda *a, **k: pytest.fail("the index was asked"))
        monkeypatch.setattr(manager._storage, "rebuild_index", lambda *a, **k: pytest.fail("the index was built"))
        asked.append(manager.search_memories(QUESTION, [MAIN, TIDES], 10))
    assert asked[0] and all(answer == asked[0] for answer in asked)


def test_a_result_is_the_item_search_returns_and_the_name_of_its_memory(tmp_path):
    manager = deermem(tmp_path)
    keep(manager, "tides", [fact("t1", "Moor Kestrel at the north ramp", source="thread-7")])
    [found] = manager.search("Kestrel", agent_name="tides", user_id="alice")
    assert manager.search_memories("Kestrel", [TIDES]) == [{**found, "memory": TIDES}]
    assert found["source"] == "thread-7"


def test_two_peoples_memories_under_one_agent_name_are_two(tmp_path):
    manager, bobs = deermem(tmp_path), PersonMemoryName("bob", "tides")
    keep(manager, "tides", [fact("t1", "Kestrel leaks")])
    keep(manager, "tides", [fact("t2", "Kestrel leaks")], user_id="bob")
    assert [(result["id"], result["memory"]) for result in manager.search_memories("Kestrel", [bobs, TIDES])] == [("t1", TIDES), ("t2", bobs)]


class LooseStorage(FileMemoryStorage):
    """A deployment's own ``storage_class``, which hands facts out as somebody wrote them."""

    def load(self, agent_name=None, *, user_id=None):
        if user_id == "bob":
            return {}
        facts = [fact("c1", None), fact("c2", ["Kestrel"]), fact("c3", "Kestrel leaks", "high"), fact("c4", "Kestrel leaks", None), fact("c5", "Kestrel leaks", 0.1), fact("c6", "Kestrel leaks", "0.6")]
        return {"facts": facts}


def test_facts_a_storage_did_not_check_are_skipped_or_come_last(tmp_path):
    manager = deermem(tmp_path, storage_class=f"{__name__}.LooseStorage")
    assert ids(manager.search_memories("Kestrel", [MAIN, PersonMemoryName("bob")], 10)) == ["c6", "c5", "c3", "c4"]


def test_nothing_to_ask_reads_nothing(tmp_path, monkeypatch):
    manager = deermem(tmp_path)
    monkeypatch.setattr(DeerMem, "get_memory", lambda *a, **k: pytest.fail("a memory was read"))
    assert manager.search_memories(QUESTION, []) == manager.search_memories("  ", [MAIN]) == manager.search_memories(QUESTION, [MAIN], 0) == []
    with pytest.raises(TypeError):
        manager.search_memories(QUESTION, ["alice"])


def test_a_memory_that_cannot_be_read_fails_the_whole_question(tmp_path):
    manager = deermem(tmp_path)
    keep(manager, "tides", ITEMS["tides"])
    (tmp_path / "private" / "users" / "alice" / "agents" / "tides" / "facts" / "broken.md").write_text("no front matter", encoding="utf-8")
    manager = deermem(tmp_path)
    for names in ([MAIN, TIDES], [TIDES, MAIN]):
        with pytest.raises(MemoryCorruptionError):
            manager.search_memories(QUESTION, names)


# ── The host function ─────────────────────────────────────────────────────


@pytest.fixture
def spy(monkeypatch):
    """The names each question reached the backend with."""
    asked, original = [], DeerMem.search_memories

    def search(self, query, memories, *args, **kwargs):
        asked.append(list(memories))
        return original(self, query, memories, *args, **kwargs)

    monkeypatch.setattr(DeerMem, "search_memories", search)
    return asked


async def installation(instances, tmp_path, monkeypatch, **settings):
    """Alice's two memories and her instance's, on one installation. The memory of the installation is switched off."""
    agents, authority, _threads, sf, memory = await setup_memory(instances)
    agents.memory_service = memory
    base = deermem(tmp_path, **settings)
    monkeypatch.setattr(manager_module, "_get_host_memory_manager", lambda: base)
    monkeypatch.setattr(memory_config, "_memory_config", MemoryConfig(enabled=False))
    monkeypatch.setattr(agents_api_config, "_agents_api_config", agents_api_config.get_agents_api_config().model_copy(update={"enabled": True}))
    keep(base, None, ITEMS["main"])
    keep(base, "tides", ITEMS["tides"])

    async def learn(agent, facts):
        storage = await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True)
        document = await asyncio.to_thread(storage.load, storage.scope.agent_name, user_id="alice")
        await asyncio.to_thread(storage.save, {**document, "facts": facts}, storage.scope.agent_name, user_id="alice")

    async def ask(names, query=QUESTION, top_k=10, *, actor=ALICE, **options):
        return await asyncio.wait_for(search_memories(agents, query, names, top_k, actor=actor, **options), 20)

    agent = await create(agents, name="Boathouse", shared_with=BOB)
    await learn(agent, ITEMS["boathouse"])
    return SimpleNamespace(agents=agents, authority=authority, sf=sf, memory=memory, base=base, learn=learn, ask=ask, agent=agent, boathouse=InstanceMemoryName(agent.id))


async def change(host, agent, **values):
    async with host.sf() as session, session.begin():
        row = await session.get(AgentInstanceRow, agent.id)
        for name, value in values.items():
            setattr(row, name, value)


async def stored(host, agent):
    async with host.sf() as session:
        used = (await session.execute(select(MemoryItemRow.id, MemoryItemRow.used_at).where(MemoryItemRow.instance_id == agent.id))).all()
        return (await session.get(AgentMemoryRow, agent.id)).epoch, await stored_memory(host.sf, agent.id), {id_: at for id_, at in used}


async def refused(host, names, **options):
    """Refused with the one answer, which carries no other."""
    with pytest.raises(MemorySearchRefused) as caught:
        await host.ask(names, **options)
    assert str(caught.value) == "These memories cannot be searched"
    assert caught.value.__cause__ is None and caught.value.__context__ is None


@pytest.mark.asyncio
async def test_one_list_is_ranked_across_a_persons_memories_and_an_instances(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch)
    names = [MAIN, TIDES, host.boathouse]
    answer = await host.ask(names)
    assert ids(answer) == RANKED
    of = {"m": MAIN, "t": TIDES, "h": host.boathouse}
    assert all(result["memory"] == of[result["id"][0]] for result in answer)
    # The order is that of relevance over all items, and no other one that suggests itself.
    everything = [item for items in ITEMS.values() for item in items]
    weights = build_idf([tokenize(item["content"]) for item in everything])
    relevance = {item["id"]: lexical_relevance(QUESTION, item["content"], idf=weights) for item in everything}
    assert {key for key, value in relevance.items() if value == 0} == {"m4", "m5", "h3"}
    by_itself = {}
    for items in ITEMS.values():
        own = build_idf([tokenize(item["content"]) for item in items])
        by_itself |= {item["id"]: lexical_relevance(QUESTION, item["content"], idf=own) for item in items}
    confidence = {item["id"]: item["confidence"] for item in everything}
    assert [relevance[key] for key in RANKED] == sorted((relevance[key] for key in RANKED), reverse=True)
    assert [by_itself[key] for key in RANKED] != sorted((by_itself[key] for key in RANKED), reverse=True)
    blended = [item["id"] for item in order_facts_for_query(everything, QUESTION, idf=weights) if relevance[item["id"]]]
    assert blended != RANKED
    # Two items that are equal in both keep their order, and no order of the names changes anything.
    assert (relevance["t1"], confidence["t1"]) == (relevance["t2"], confidence["t2"])
    for order in itertools.permutations(names):
        assert await host.ask(list(order)) == answer
    for limit in (1, 4):
        assert await host.ask(names, top_k=limit) == answer[:limit]


@pytest.mark.asyncio
async def test_only_a_persons_own_memory_says_which_conversation_an_item_came_from(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch)
    # The instance's own store has it.
    assert (await stored(host, host.agent))[1]["facts"][0]["source"]["threadId"] == "thread-of-h1"
    keep(host.base, "tides", [fact("h1", "Kestrel floats off at half tide")])
    answer = await host.ask([TIDES, host.boathouse])
    assert {(result["id"], result["memory"], result.get("source")) for result in answer} == {("h1", TIDES, "thread-of-h1"), ("h1", host.boathouse, None), ("h2", host.boathouse, None)}
    assert all("source" not in result for result in answer if result["memory"] == host.boathouse)
    assert "thread-of" not in json.dumps([{**result, "memory": ""} for result in answer if result["memory"] == host.boathouse])


@pytest.mark.asyncio
async def test_a_reader_also_gives_the_whole_memory_as_a_run_may_see_it(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch)
    monkeypatch.setattr(DeerMem, "search_memories", lambda _self, _query, names, *_args, instance_readers, **_options: [instance_readers[names[0].instance_id]()])
    [document] = await host.ask([host.boathouse])
    assert [(fact["id"], fact["content"]) for fact in document["facts"]] == [(item["id"], item["content"]) for item in ITEMS["boathouse"]]
    assert all("source" not in fact for fact in document["facts"])


@pytest.mark.asyncio
async def test_equal_items_come_by_memory_and_id_however_they_are_stored(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch)
    keep(host.base, "tides", [fact("c1", "Kestrel leaks")])
    await host.learn(host.agent, [fact("d1", "Kestrel leaks"), fact("b1", "Kestrel leaks")])
    assert [item["id"] for item in (await stored(host, host.agent))[1]["facts"]] == ["d1", "b1"]
    assert ids(await host.ask([TIDES, host.boathouse])) == ["b1", "d1", "c1"]


async def _not_a_name(host, monkeypatch):
    return "alice"


async def _somebody_elses(host, monkeypatch):
    return PersonMemoryName("bob")


async def _shared_with_the_asker(host, monkeypatch):
    other = await create(host.agents, name="Ferry", shared_with=BOB)
    await owned_by(host.agents, other, BOB)
    return InstanceMemoryName(other.id)


async def _no_longer_theirs(host, monkeypatch):
    other = await create(host.agents, name="Ferry", shared_with=BOB)
    await owned_by(host.agents, other, BOB, keep_access=False)
    return InstanceMemoryName(other.id)


async def _without_an_owner(host, monkeypatch):
    other = await create(host.agents, name="Ferry", shared_with=ALICE)
    await change(host, other, owner_id=None, previous_owner_id="bob", ownerless_reason="account-off", ownerless_since=datetime.now(UTC))
    return InstanceMemoryName(other.id)


async def _deleted(host, monkeypatch):
    other = await create(host.agents, name="Ferry")
    await change(host, other, status="deleted")
    return InstanceMemoryName(other.id)


async def _never_was(host, monkeypatch):
    return InstanceMemoryName(operation())


async def _no_id(host, monkeypatch):
    return InstanceMemoryName("Boathouse\x00")


async def _an_id_with_something_behind_it(host, monkeypatch):
    return InstanceMemoryName("a" * 32 + "\x00")


async def _no_id_the_database_can_be_asked_for(host, monkeypatch):
    return InstanceMemoryName("\ud800" * 32)


async def _no_text_as_id(host, monkeypatch):
    return InstanceMemoryName(7)


async def _gone_from_the_storages_directory(host, monkeypatch):
    async def nobody(reference):
        return None

    monkeypatch.setattr(host.agents.files.registry, "_resolver", HostPrincipalResolver(human=nobody))
    return host.boathouse


async def _another_backend_configured(host, monkeypatch):
    monkeypatch.setattr(memory_config, "_memory_config", MemoryConfig(manager_class="noop"))
    return host.boathouse


async def _another_backend_in_use(host, monkeypatch):
    other = manager_module._resolve_manager_class("noop")(backend_config={})
    monkeypatch.setattr(manager_module, "_get_host_memory_manager", lambda: other)
    return host.boathouse


async def _a_relative_of_deermem_in_use(host, monkeypatch):
    class Relative(DeerMem):
        pass

    other = Relative(backend_config=host.base.backend_config)
    monkeypatch.setattr(manager_module, "_get_host_memory_manager", lambda: other)
    return host.boathouse


async def _other_storage_settings(host, monkeypatch):
    monkeypatch.setattr(memory_config, "_memory_config", MemoryConfig(backend_config={"retrieval_adapter": "acme.search:Index"}))
    return host.boathouse


async def _other_storage_in_use(host, monkeypatch):
    monkeypatch.setattr(host.base._config, "storage_class", "acme.store.Store")
    return host.boathouse


async def _management_switched_off(host, monkeypatch):
    monkeypatch.setattr(agents_api_config, "_agents_api_config", agents_api_config.get_agents_api_config().model_copy(update={"enabled": False}))
    return host.boathouse


NOT_THEIRS = {
    "not a name": _not_a_name,
    "somebody else's memory": _somebody_elses,
    "an instance of another person": _shared_with_the_asker,
    "an instance that was theirs": _no_longer_theirs,
    "an instance without an owner": _without_an_owner,
    "a deleted instance": _deleted,
    "an instance that never was": _never_was,
    "no id of an instance": _no_id,
    "an id with something behind it": _an_id_with_something_behind_it,
    "an id no database takes": _no_id_the_database_can_be_asked_for,
    "an id that is no text": _no_text_as_id,
    "an instance whose storage no longer knows the person": _gone_from_the_storages_directory,
    "another backend configured": _another_backend_configured,
    "another backend in use": _another_backend_in_use,
    "a backend derived from DeerMem in use": _a_relative_of_deermem_in_use,
    "settings that keep no instance's memory": _other_storage_settings,
    "a backend in use that keeps none": _other_storage_in_use,
    "management switched off": _management_switched_off,
    **{f"the agent name {name!r}": (lambda name: lambda host, monkeypatch: asyncio.sleep(0, PersonMemoryName("alice", name)))(name) for name in ("", "a/b", "tides\n", "__other__", 7)},
}


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", NOT_THEIRS)
async def test_one_memory_that_is_not_the_askers_refuses_the_whole_question(instances, tmp_path, monkeypatch, spy, caplog, reason):
    host = await installation(instances, tmp_path, monkeypatch)
    name = await NOT_THEIRS[reason](host, monkeypatch)
    statements = []
    event.listen(host.sf.kw["bind"].sync_engine, "before_cursor_execute", lambda _c, _cursor, statement, *_: statements.append(statement))
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="deerflow"):
        for names in ([MAIN, host.boathouse, name], [name, host.boathouse, MAIN], [name]):
            for query, limit in ((QUESTION, 10), ("", 10), (QUESTION, 0)):
                await refused(host, names, query=query, top_k=limit)
    assert spy == []
    # Neither the instance refused nor the one that would have passed is locked. SQLite has no such lock, but its admission takes the writer's place.
    assert not [statement for statement in statements if "FOR UPDATE" in statement or "BEGIN IMMEDIATE" in statement]
    told = [record.getMessage() for record in caplog.records if record.name == memory_search.logger.name]
    assert len(told) == 9 and len(set(told)) == 1 and all(record.exc_info is None for record in caplog.records)
    for word in ("Kestrel", "varnish", "Boathouse", "Ferry", "alice", "bob", host.agent.id):
        assert word not in caplog.text


@pytest.mark.asyncio
async def test_strangers_instances_and_nobody_are_refused_whatever_they_name(instances, tmp_path, monkeypatch, spy):
    host = await installation(instances, tmp_path, monkeypatch)
    for actor in (PrincipalRef("human", "mallory"), host.agent.principal, None):
        for names in ([], [MAIN], [PersonMemoryName("mallory")]):
            await refused(host, names, actor=actor)
    assert spy == []


@pytest.mark.asyncio
async def test_an_instance_that_is_still_being_set_up_is_refused(instances, tmp_path, monkeypatch, spy):
    host = await installation(instances, tmp_path, monkeypatch)
    for with_home in (False, True):
        unfinished = await pending_creation(host.agents, with_home=with_home)
        await refused(host, [InstanceMemoryName(unfinished.id)])
    assert spy == []


@pytest.mark.asyncio
async def test_a_suspended_instance_and_one_with_its_memory_switched_off_are_searched(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch)
    off = DefinitionSnapshot.capture(owner_id="alice", config={"name": "analyst", "skills": [], "mcp_plugins": [], "memory_enabled": False}, soul="Help.")
    silent = await create(host.agents, name="Silent", snapshot=off)
    await host.learn(silent, [fact("s1", "Kestrel likes silence")])
    await change(host, host.agent, status="suspended")
    # ``installation`` has ``memory.enabled`` off.
    assert not memory_config.get_memory_config().enabled
    answer = await host.ask([host.boathouse, InstanceMemoryName(silent.id)])
    assert set(ids(answer)) == {"h1", "h2", "s1"}


@pytest.mark.asyncio
async def test_an_unused_agent_name_is_accepted_and_adds_nothing(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch)
    assert await host.ask([MAIN, PersonMemoryName("alice", "Never-Used"), TIDES, host.boathouse]) == await host.ask([MAIN, TIDES, host.boathouse])


@pytest.mark.asyncio
async def test_the_main_chat_named_with_and_without_its_bucket_counts_once(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch)
    bucket = PersonMemoryName("alice", "__default__")
    once = await host.ask([MAIN, TIDES, host.boathouse])
    for first, second in ((MAIN, bucket), (bucket, MAIN)):
        answer = await host.ask([first, TIDES, second, host.boathouse])
        assert ids(answer) == RANKED
        assert [{**result, "memory": MAIN} if result["memory"] == first else result for result in answer] == once
        assert second not in [result["memory"] for result in answer]


@pytest.mark.asyncio
async def test_nothing_to_ask_answers_empty_after_the_checks(instances, tmp_path, monkeypatch, spy):
    host = await installation(instances, tmp_path, monkeypatch)
    assert await host.ask([]) == []
    for query, limit in (("", 5), (" \n", 5), (None, 5), (QUESTION, 0), (QUESTION, -1)):
        assert await host.ask([MAIN, host.boathouse], query, limit) == []
    assert spy == []


@pytest.mark.asyncio
async def test_only_the_beginning_of_a_long_question_is_looked_for(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch)
    asked = []
    monkeypatch.setattr(DeerMem, "search_memories", lambda _self, query, *_args, **_options: asked.append(query) or [])
    long = "Kestrel " + "a" * 3_000
    assert await host.ask([host.boathouse], " " * 3_000 + long) == []
    assert asked == [long[:2_000]]


@pytest.mark.asyncio
@pytest.mark.parametrize("twice", ["person", "instance"])
async def test_a_memory_named_twice_is_counted_once(instances, tmp_path, monkeypatch, twice):
    host = await installation(instances, tmp_path, monkeypatch)
    boat, paint = [fact("k1", "Kestrel leaks", 0.9)], [fact("v1", "Varnish ordered", 0.5)]
    keep(host.base, "tides", boat if twice == "person" else paint)
    await host.learn(host.agent, paint if twice == "person" else boat)
    name = TIDES if twice == "person" else host.boathouse
    doubled = rank_matching_facts([(0, boat[0]), (1, boat[0]), (2, paint[0])], QUESTION)
    assert ids(doubled)[0] == "v1", "counted twice, the boat's name would weigh less and come second"
    once = await host.ask([TIDES, host.boathouse])
    assert ids(once) == ["k1", "v1"]
    for names in ([name, TIDES, host.boathouse], [TIDES, host.boathouse, name], [host.boathouse, TIDES, name, name]):
        assert await host.ask(names) == once


@pytest.mark.asyncio
@pytest.mark.parametrize("settings", [{"fact_eviction_policy": "hybrid-v1"}, {"fact_eviction_shadow_enabled": True}])
async def test_an_instances_memory_and_its_use_stay_as_they_are(instances, tmp_path, monkeypatch, settings):
    host = await installation(instances, tmp_path, monkeypatch, **settings)
    storage = await host.memory.bind(actor=ALICE, instance_id=host.agent.id, management_write=True)
    learned = (await stored(host, host.agent))[2]["h1"]
    # The search of one memory does record a use, so that this test can tell.
    notes = []
    monkeypatch.setattr(memory_uses.NOTES, "put", notes.append)
    one = host.base.with_storage(storage)
    assert "h1" in ids(await asyncio.to_thread(one.search, "Kestrel", agent_name="analyst", user_id="alice"))
    await asyncio.to_thread(notes.pop())
    before, kept = await stored(host, host.agent), files(tmp_path)
    assert before[2]["h1"] > learned
    assert ids(await host.ask([MAIN, host.boathouse])) and notes == []
    assert (await stored(host, host.agent), files(tmp_path)) == (before, kept)


@pytest.mark.asyncio
async def test_facts_of_an_instance_left_out_of_the_list_have_no_weight(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch, retrieval_relevance_enabled=True)
    names = [MAIN, TIDES, host.boathouse]
    before = await host.ask(names)
    assert ids(before) == RANKED
    other = await create(host.agents, name="Ferry")
    await host.learn(other, [fact(f"x{number}", f"Kestrel went out on trip {number}") for number in range(30)])
    assert await host.ask(names) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("between", ["another owner", "a new generation", "the service closes"])
async def test_a_read_that_the_host_refuses_after_the_check_refuses_the_question(instances, tmp_path, monkeypatch, between):
    host = await installation(instances, tmp_path, monkeypatch)
    loop, original = asyncio.get_running_loop(), DeerMem.search_memories

    async def happen():
        if between == "another owner":
            await owned_by(host.agents, host.agent, BOB)
        elif between == "a new generation":
            await change(host, host.agent, generation=host.agent.generation + 1)
        else:
            host.memory._closed = True

    def search(self, *args, **kwargs):
        asyncio.run_coroutine_threadsafe(happen(), loop).result(10)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(DeerMem, "search_memories", search)
    await refused(host, [MAIN, host.boathouse])


async def _unfinished_backup(host, agent):
    async with host.sf() as session, session.begin():
        home = await session.get(SpaceRow, agent.home_id)
        session.add(SpaceFileOperationRow(space_id=home.id, operation_id=operation(), actor_kind="human", actor_id="alice", generation=home.generation, phase="pending", request={"action": "backup"}))


async def _damage(host, agent):
    async with host.sf() as session, session.begin():
        (await session.get(AgentMemoryRow, agent.id)).revision = -1


@pytest.mark.asyncio
@pytest.mark.parametrize(("break_it", "failure"), [(_unfinished_backup, SpaceOperationPending), (_damage, RuntimeError)])
async def test_an_owned_instance_that_cannot_be_read_fails_the_question_unless_a_name_is_refused(instances, tmp_path, monkeypatch, spy, break_it, failure):
    host = await installation(instances, tmp_path, monkeypatch)
    await break_it(host, host.agent)
    for names in ([MAIN, host.boathouse], [host.boathouse, MAIN]):
        with pytest.raises(failure) as caught:
            await host.ask(names)
        assert not isinstance(caught.value, AgentDenied)
    for name in (PersonMemoryName("bob"), InstanceMemoryName(operation())):
        await refused(host, [host.boathouse, name])
        await refused(host, [name, host.boathouse])
    assert spy == []


@pytest.mark.asyncio
async def test_of_two_failures_the_same_one_is_told_in_every_order(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch)
    other = await create(host.agents, name="Ferry")
    await _unfinished_backup(host, host.agent)
    await change_home(host, other)
    names = [host.boathouse, InstanceMemoryName(other.id)]
    told = []
    for order in (names, names[::-1]):
        with pytest.raises(SpaceConflict) as caught:
            await host.ask(order)
        told.append(type(caught.value))
    assert told[0] is told[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("refused_one", ["the first read", "the second read"])
async def test_of_a_refusal_and_a_failure_in_the_reads_the_same_one_is_told_in_every_order(instances, tmp_path, monkeypatch, refused_one):
    host = await installation(instances, tmp_path, monkeypatch)
    other = await create(host.agents, name="Ferry")
    by_id = sorted((host.agent.id, other.id))
    told_no = by_id[0 if refused_one == "the first read" else 1]

    def load(self, *args, **kwargs):
        raise AgentDenied("Changed since the check") if self.scope.instance.id == told_no else MemoryStorageCorruption("Damaged since the check")

    monkeypatch.setattr(SqlMemoryStorage, "to_rank", load)
    for order in (by_id, by_id[::-1]):
        with pytest.raises(MemorySearchRefused if refused_one == "the first read" else MemoryCorruptionError):
            await host.ask([InstanceMemoryName(instance_id) for instance_id in order])


@pytest.mark.asyncio
async def test_instances_are_checked_in_one_order_so_that_the_same_failure_is_told(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch)
    looked_at, some = [], [operation() for _ in range(12)]

    async def require_owner(session, instance_id, *args, **kwargs):
        looked_at.append(instance_id)
        raise OSError(instance_id)

    monkeypatch.setattr(memory_search, "require_owner", require_owner)
    for order in (some, some[::-1]):
        looked_at.clear()
        with pytest.raises(OSError, match=min(some)):
            await host.ask([InstanceMemoryName(instance_id) for instance_id in order])
        assert looked_at == sorted(some)


async def change_home(host, agent):
    """Its storage changes between the check's read of it and the admission."""
    registry, original = host.agents.files.registry, host.agents.files.registry.get

    async def get(**options):
        space = await original(**options)
        if options["space_id"] == agent.home_id:
            return SimpleNamespace(**{**vars(space), "generation": space.generation + 1})
        return space

    registry.get = get


@pytest.mark.asyncio
async def test_a_failing_check_of_one_name_leaves_the_refusal_of_a_later_one(instances, tmp_path, monkeypatch, spy):
    host = await installation(instances, tmp_path, monkeypatch)
    original = memory_search.require_owner

    async def require_owner(session, instance_id, *args, **kwargs):
        if instance_id == host.agent.id:
            raise OSError("the database went away")
        return await original(session, instance_id, *args, **kwargs)

    monkeypatch.setattr(memory_search, "require_owner", require_owner)
    with pytest.raises(OSError, match="went away") as caught:
        await host.ask([host.boathouse, MAIN])
    assert not isinstance(caught.value, AgentDenied)
    for number in range(2):
        await refused(host, [host.boathouse, InstanceMemoryName(str(number) * 32), InstanceMemoryName("f" * 32)])
    # Refused only by the host's admission, which is asked although another name failed.
    closing = await create(host.agents, name="Ferry")
    monkeypatch.setattr(host.memory, "_closed", True)
    await refused(host, [host.boathouse, InstanceMemoryName(closing.id)])
    assert spy == []


@pytest.mark.asyncio
async def test_a_persons_memory_that_cannot_be_read_fails_the_question(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch)
    (tmp_path / "private" / "users" / "alice" / "memory.json").write_text("{", encoding="utf-8")
    for names in ([MAIN, host.boathouse], [host.boathouse, MAIN]):
        with pytest.raises(MemoryCorruptionError):
            await host.ask(names)


@pytest.mark.asyncio
async def test_inside_a_run_of_an_instance_it_answers_as_outside(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch)
    twin = PersonMemoryName("bob", definition().config["name"])
    keep(host.base, twin.agent_name, [fact("n1", "Kestrel was Bob's first boat", source="thread-of-bob")], user_id="bob")
    outside = await host.ask([twin], actor=BOB)
    assert [(result["id"], result["source"]) for result in outside] == [("n1", "thread-of-bob")]
    monkeypatch.setattr(memory_config, "_memory_config", MemoryConfig())
    chat = await host.authority.create(actor=BOB, instance_id=host.agent.id, creation_id=operation())
    execution = await host.authority.execution(actor=BOB, thread_id=chat["thread_id"])
    with memory_execution_scope(execution):
        # What the run itself remembers with is the instance's memory, under the same names.
        bound = await asyncio.to_thread(manager_module.get_memory_manager)
        assert ids((await asyncio.to_thread(bound.get_memory, agent_name=twin.agent_name, user_id="bob"))["facts"]) == ["h1", "h2", "h3"]
        assert await host.ask([twin], actor=BOB) == outside
        await refused(host, [twin, host.boathouse], actor=BOB)


@pytest.mark.asyncio
async def test_a_file_pool_of_a_single_thread_does_not_deadlock_many_searches(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch)
    human = host.agents.directory.human

    async def lookup(reference):
        await file_io.run_file_io(lambda: None)
        return await human(reference)

    monkeypatch.setattr(host.agents.directory, "human", lookup)
    monkeypatch.setattr(host.agents.files.registry._resolver, "_human", lookup)
    pool = ThreadPoolExecutor(1)
    monkeypatch.setattr(file_io, "_FILE_IO_EXECUTOR", pool)
    try:
        assert ids(await host.ask([MAIN, TIDES, host.boathouse])) == RANKED
        answers = await asyncio.wait_for(asyncio.gather(*(host.ask([MAIN, TIDES, host.boathouse]) for _ in range(12))), 60)
    finally:
        # Without waiting: a pool that is stuck would hold this loop, which it waits for.
        pool.shutdown(wait=False, cancel_futures=True)
    assert [ids(answer) for answer in answers] == [RANKED] * 12


@pytest.mark.asyncio
async def test_a_cancelled_question_leaves_at_once_and_holds_no_later_one(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch)
    asked, release, original = [], threading.Event(), DeerMem.search_memories

    def search(self, query, *args, **kwargs):
        asked.append(query)
        assert release.wait(20)
        return original(self, query, *args, **kwargs)

    monkeypatch.setattr(DeerMem, "search_memories", search)
    threads = memory_search._SEARCHES._max_workers
    running = [asyncio.create_task(host.ask([MAIN], f"Kestrel {number}")) for number in range(threads)]
    try:
        async with asyncio.timeout(10):
            while len(asked) < threads:
                await asyncio.sleep(0.01)
        waiting = [asyncio.create_task(host.ask([MAIN], "never asked")) for _ in range(3)]
        await asyncio.sleep(0.1)
        for task in running + waiting:
            task.cancel()
        done = await asyncio.wait_for(asyncio.gather(*running, *waiting, return_exceptions=True), 5)
        assert all(isinstance(result, asyncio.CancelledError) for result in done)
    finally:
        release.set()
    assert ids(await host.ask([MAIN, TIDES, host.boathouse])) == RANKED
    assert "never asked" not in asked


@pytest.mark.asyncio
@pytest.mark.parametrize("step", ["the person", "the owner", "the admission"])
async def test_a_question_cancelled_during_a_check_waits_for_that_check_and_no_other(instances, tmp_path, monkeypatch, spy, step):
    host = await installation(instances, tmp_path, monkeypatch)
    place, name = {"the person": (host.agents, "_human"), "the owner": (memory_search, "require_owner"), "the admission": (host.memory, "bind")}[step]
    original, entered, release, ended = getattr(place, name), asyncio.Event(), asyncio.Event(), []

    async def held(*args, **kwargs):
        entered.set()
        try:
            await release.wait()
            return await original(*args, **kwargs)
        finally:
            ended.append(name)

    with monkeypatch.context() as patched:
        patched.setattr(place, name, held)
        question = asyncio.create_task(host.ask([MAIN, host.boathouse]))
        try:
            await asyncio.wait_for(entered.wait(), 10)
            question.cancel()
            await asyncio.sleep(0.05)
            assert not question.done() and not ended
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(question, 10)
    assert ended == [name] and spy == []


@pytest_asyncio.fixture(params=["sqlite"])
async def production_sqlite(tmp_path, request, monkeypatch):
    """``instances`` on the connections the Gateway opens: its connection class, and WAL."""
    monkeypatch.setattr(_storage_spaces_test_support, "create_async_engine", lambda url: create_async_engine(url, connect_args=SQLITE_CONNECT_ARGS))
    async for made in make_instances(tmp_path, request, monkeypatch):
        async with made[2].kw["bind"].connect() as connection:
            assert (await connection.execute(text("PRAGMA journal_mode=WAL"))).scalar() == "wal"
        yield made


@pytest.mark.asyncio
async def test_questions_cancelled_at_any_moment_lose_no_connection(production_sqlite, tmp_path, monkeypatch):
    host = await installation(production_sqlite, tmp_path, monkeypatch)
    pool, names, moments = host.sf.kw["bind"].sync_engine.pool, [MAIN, host.boathouse], random.Random(7)
    started = time.monotonic()
    for _ in range(5):
        await host.ask(names)
    length = (time.monotonic() - started) / 5
    for number in range(400):
        question = asyncio.create_task(host.ask(names))
        await asyncio.sleep(moments.random() * length)
        question.cancel()
        await asyncio.gather(question, return_exceptions=True)
        # A read that was running ends on its own thread.
        deadline = time.monotonic() + 10
        while pool.checkedout() and time.monotonic() < deadline:
            await asyncio.sleep(0.002)
        assert pool.checkedout() == 0, f"question {number} lost a connection"


@pytest.mark.asyncio
@pytest.mark.parametrize("instances", ["sqlite"], indirect=True)
async def test_another_backend_answers_not_supported_and_keeps_no_instances_memory(instances, tmp_path, monkeypatch):
    host = await installation(instances, tmp_path, monkeypatch)
    monkeypatch.setattr(memory_config, "_memory_config", MemoryConfig(manager_class="noop"))
    other = manager_module._resolve_manager_class("noop")(backend_config={})
    monkeypatch.setattr(manager_module, "_get_host_memory_manager", lambda: other)
    with pytest.raises(NotImplementedError):
        await host.ask([MAIN])
    await refused(host, [MAIN, host.boathouse])


@pytest.mark.asyncio
async def test_an_installation_without_the_instances_service_does_not_even_check_the_actor():
    for names in ([], [PersonMemoryName("bob")]):
        with pytest.raises(NotImplementedError):
            await search_memories(None, QUESTION, names, actor=None)


@pytest.mark.asyncio
@pytest.mark.parametrize("instances", ["sqlite"], indirect=True)
@pytest.mark.parametrize("part", ["settings", "backend"])
async def test_the_owners_route_asks_the_settings_and_the_backend_in_use(instances, tmp_path, monkeypatch, part):
    import httpx
    from test_agent_conversation_http import app_for

    host = await installation(instances, tmp_path, monkeypatch)
    monkeypatch.setattr("deerflow.agents.memory.manager._get_host_memory_manager", lambda: host.base)
    app = app_for(host.agents, host.authority, None, monkeypatch, actor=ALICE, permissions=["agents:read", "memory:read"])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        path = f"/api/agent-instances/{host.agent.id}/memory"
        assert (await client.get(path)).status_code == 200
        await (_other_storage_settings if part == "settings" else _other_storage_in_use)(host, monkeypatch)
        answer = await client.get(path)
    assert (answer.status_code, answer.json()) == (501, {"detail": "The configured memory backend has no qualified instance scope"})
