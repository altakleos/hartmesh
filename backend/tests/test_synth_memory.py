"""One memory for a synth: used for everyone with access, read and changed only by its owner."""

import asyncio
import importlib
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import select
from support.run_config import run_config
from test_agent_conversation_http import app_for
from test_agent_conversations import join
from test_agent_instance_memory import backend, stored_memory
from test_agent_instances import create
from test_agent_instances import instances as instances

from deerflow.agent_instances.contract import AgentDenied, DefinitionSnapshot
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.agents.lead_agent.prompt import SYNTH_MEMORY_INTRODUCTION, _get_memory_context
from deerflow.agents.memory import manager as manager_module
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.agents.memory.backends.deermem.deermem.core.prompt import SYNTH_BRIEF_INSTRUCTION, SYNTH_NAMES_INSTRUCTION
from deerflow.agents.memory.manager import memory_execution_scope
from deerflow.config import app_config, memory_config
from deerflow.config.app_config import AppConfig
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentDefinitionRevisionRow, AgentInstanceRow, AgentMemoryRow
from deerflow.persistence.memory_items import MemoryItemRow, MemoryItemVectorRow

PERMISSIONS = ["agents:read", "agents:write", "memory:read", "memory:write"]
FACT = {"content": "Ana prefers short reports", "category": "preference", "confidence": 0.9, "scope": "user", "durability": "durable", "authority": "descriptive"}


@pytest.fixture(autouse=True)
def memory_enabled_for_synth_tests(monkeypatch):
    """Pin the memory backend independently of preceding shard cases."""
    config = AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}})
    monkeypatch.setattr(app_config, "_app_config", config)
    monkeypatch.setattr(app_config, "_app_config_is_custom", True)
    monkeypatch.setattr(memory_config, "_memory_config", config.memory)


def stamped(text, sender, name):
    return HumanMessage(content=text, additional_kwargs={"sender_id": sender, "sender_name": name})


class Model:
    """A stub model: the step's prompts are recorded, and it answers with one fact and a summary of the speaker."""

    def __init__(self):
        self.prompts = []

    def invoke(self, prompt, config=None):
        self.prompts.append(prompt)
        summary = {"summary": "A profile of whoever spoke", "shouldUpdate": True, "scope": "user", "authority": "descriptive"}
        return SimpleNamespace(content=json.dumps({"user": {"workContext": summary}, "history": {}, "newFacts": [FACT], "factsToRemove": []}))


def system_texts(model):
    return [next(message.content for message in prompt if message.type == "system") for prompt in model.prompts]


def person(agents, authority, threads, monkeypatch, actor, tmp_path):
    """One person's requests to the memory routes: the signed-in person is global to a test, so it is set for each request."""
    from deerflow.agent_instances.contract import Refusal

    def app():
        from app.gateway.refusals import refusal_handler

        monkeypatch.setattr("deerflow.agents.memory.manager._get_host_memory_manager", lambda: backend(tmp_path))
        built = app_for(agents, authority, threads, monkeypatch, actor=actor, permissions=PERMISSIONS)
        built.add_exception_handler(Refusal, refusal_handler)
        return built

    async def ask(method, path, **options):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app(), raise_app_exceptions=False), base_url="http://test", cookies={"access_token": "fixture"}) as client:
            return await client.request(method, path, **options)

    return ask


async def synth_with(instances, **create_options):
    from test_agent_conversations import conversations

    agents, authority, threads, sf = await conversations(instances)
    async with sf.kw["bind"].begin() as connection:
        for row in (AgentMemoryRow, MemoryItemRow, MemoryItemVectorRow):
            await connection.run_sync(row.__table__.create, checkfirst=True)
    from deerflow.agent_instances.memory import InstanceMemory

    memory = InstanceMemory(agents)
    agents.memory_service = memory
    agent = await create(agents, shared_with=BOB, **create_options)
    return agents, authority, threads, sf, memory, agent


async def run_for(authority, actor, agent):
    chat = await authority.create(actor=actor, instance_id=agent.id, creation_id=operation())
    return chat, await authority.execution(actor=actor, thread_id=chat["thread_id"])


@pytest.mark.asyncio
async def test_a_fact_learned_in_anas_conversation_reaches_a_run_answering_ben_and_the_owners_run_too(instances, tmp_path, monkeypatch):
    agents, authority, threads, sf, memory, agent = await synth_with(instances)
    base = backend(tmp_path)
    base._llm = Model()
    monkeypatch.setattr(manager_module, "_get_host_memory_manager", lambda: base)
    ana_chat, ana_run = await run_for(authority, ALICE, agent)
    ben_chat, ben_run = await run_for(authority, BOB, agent)
    learner = await asyncio.to_thread(memory.manager, ana_run, base)
    messages = [stamped("Please keep reports short.", "alice", "Ana"), AIMessage(content="I will keep them short.")]
    assert await asyncio.to_thread(learner._updater.update_memory, messages, thread_id=ana_chat["thread_id"], agent_name="analyst", user_id="alice")
    config = AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}})
    for run in (ben_run, ana_run):
        with memory_execution_scope(run):
            context = await asyncio.to_thread(_get_memory_context, "forged", app_config=config, user_id="forged")
        assert SYNTH_MEMORY_INTRODUCTION in context and FACT["content"] in context
        assert context.startswith("<memory>\n" + SYNTH_MEMORY_INTRODUCTION)


CLAIMS = [
    {"origin": {"kind": "person", "at": "2026-02-01T08:00:00Z", "by": {"id": "bob", "name": "Ben"}}, "heldSince": "2026-02-01T08:00:00Z"},
    *({name: odd} for name in ("origin", "origins", "earlier", "heldSince") for odd in (None, 7, "Odd", [], [7], {}, {"kind": "odd"}, True)),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("way", ["upgrade", "import", "save", "change"])
async def test_what_a_fact_says_of_its_own_origin_counts_for_nothing(instances, tmp_path, monkeypatch, way):
    """Its owner reads and changes the memory whatever an old document, a file or a client put there."""
    agents, authority, threads, sf, memory, agent = await synth_with(instances)
    owner = person(agents, authority, threads, monkeypatch, ALICE, tmp_path)
    path = f"/api/agent-instances/{agent.id}/memory"
    storage = await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True)
    facts = [{"id": f"f{number}", "content": f"Jar {number}", "category": "context", "confidence": 0.5, "revision": 1, "shelf": number, **claim} for number, claim in enumerate(CLAIMS)]
    if way == "upgrade":
        move = importlib.import_module("deerflow.persistence.migrations.versions.0105_synth_memories_in_rows")._move
        async with sf.kw["bind"].begin() as connection:
            assert await connection.run_sync(move, agent.id, json.dumps({"revision": 3, "facts": facts}), datetime.now(UTC)) == len(facts)
    elif way == "import":
        assert (await owner("POST", path + "/import", json={"document": {"facts": facts}})).status_code == 200
    elif way == "save":
        assert await asyncio.to_thread(storage.save, {"facts": facts}, "analyst")
    else:
        await asyncio.to_thread(storage.apply_changes, {"upserts": facts}, agent_name="analyst", expected_manifest_revision=0)
    async with sf() as session:
        rows = (await session.scalars(select(MemoryItemRow).order_by(MemoryItemRow.n))).all()
    assert [row.data["shelf"] for row in rows] == list(range(len(facts)))
    # What the host itself says of a file is that this owner imported it.
    kept = [{name: row.data[name] for name in ("origin", "origins", "earlier", "heldSince") if name in row.data} for row in rows]
    assert [{**said, "origin": said["origin"]["kind"]} if said else said for said in kept] == [{"origin": "import"} if way == "import" else {}] * len(rows)
    assert not any(row.earlier for row in rows) and "Ben" not in json.dumps(kept)
    read = await owner("GET", path)
    assert read.status_code == 200 and [fact["content"] for fact in read.json()["facts"]] == [fact["content"] for fact in facts]
    assert (await owner("PATCH", path + "/facts/f3", json={"content": "Jar of nails"})).status_code == 200


@pytest.mark.asyncio
async def test_a_run_cannot_replace_the_whole_memory(instances, tmp_path):
    agents, authority, _threads, _sf, memory, agent = await synth_with(instances)
    owner = backend(tmp_path).with_storage(await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True))
    await asyncio.to_thread(owner.create_fact, "Lemons come on Tuesdays", agent_name="analyst", user_id="alice")
    _chat, run = await run_for(authority, ALICE, agent)
    of_run = await asyncio.to_thread(memory.manager, run, backend(tmp_path))
    with pytest.raises(AgentDenied, match="management"):
        await asyncio.to_thread(of_run.import_memory, {"facts": []}, agent_name="analyst", user_id="alice")
    kept = await asyncio.to_thread(owner.get_memory, agent_name="analyst", user_id="alice")
    assert [fact["content"] for fact in kept["facts"]] == ["Lemons come on Tuesdays"]


@pytest.mark.asyncio
async def test_with_the_switch_off_the_synth_neither_learns_nor_uses_its_memory_and_keeps_it(instances, tmp_path, monkeypatch):
    from deerflow.agent_instances.memory import execution_memory_enabled, get_instance_memory_manager
    from deerflow.config.memory_config import MemoryConfig

    off = DefinitionSnapshot.capture(owner_id="alice", config={"name": "analyst", "skills": [], "mcp_plugins": [], "memory_enabled": False}, soul="Help.")
    agents, authority, threads, sf, memory, agent = await synth_with(instances, snapshot=off)
    owner = person(agents, authority, threads, monkeypatch, ALICE, tmp_path)
    kept = await owner("POST", f"/api/agent-instances/{agent.id}/memory/facts", json={"content": "Kept for later"})
    assert kept.status_code == 201, kept.text
    chat, run = await run_for(authority, BOB, agent)
    assert not execution_memory_enabled(run, MemoryConfig())
    with pytest.raises(AgentDenied, match="disabled"):
        await memory.bind(actor=BOB, instance_id=agent.id, execution=run)
    with pytest.raises(NotImplementedError):
        get_instance_memory_manager(run, lambda: backend(tmp_path))
    read = await owner("GET", f"/api/agent-instances/{agent.id}/memory")
    assert [fact["content"] for fact in read.json()["facts"]] == ["Kept for later"]


@pytest.mark.asyncio
async def test_the_memory_routes_answer_only_the_owner_and_ownerless_on_a_synth_without_one(instances, tmp_path, monkeypatch):
    from datetime import UTC, datetime

    agents, authority, threads, sf, memory, agent = await synth_with(instances)
    stranger = await create(agents)
    owner, shared = (person(agents, authority, threads, monkeypatch, who, tmp_path) for who in (ALICE, BOB))
    base = f"/api/agent-instances/{agent.id}/memory"
    requests = [
        ("GET", base, {}),
        ("GET", base + "/export", {}),
        ("DELETE", base, {}),
        ("POST", base + "/import", {"json": {"document": {"facts": []}}}),
        ("POST", base + "/facts", {"json": {"content": "Fact"}}),
        ("PATCH", base + "/facts/x", {"json": {"content": "Fact"}}),
        ("DELETE", base + "/facts/x", {}),
    ]
    for method, path, options in requests:
        denied = await shared(method, path, **options)
        assert (denied.status_code, denied.json()["reason"], denied.json()["owner_id"]) == (403, "not-owner", "alice"), (method, path, denied.text)
        unseen = await shared(method, path.replace(agent.id, stranger.id), **options)
        assert (unseen.status_code, unseen.json()) == (404, {"detail": "This synth is not available.", "reason": "unavailable"}), (method, path)
    assert (await owner("GET", base)).status_code == 200
    async with sf() as session, session.begin():
        row = await session.get(AgentInstanceRow, agent.id)
        row.owner_id, row.previous_owner_id, row.ownerless_reason, row.ownerless_since = None, "alice", "account-off", datetime.now(UTC)
    for method, path, options in requests:
        refused = await shared(method, path, **options)
        assert (refused.status_code, refused.json()["reason"]) == (409, "ownerless"), (method, path, refused.text)


@pytest.mark.asyncio
@pytest.mark.parametrize("way", ["import", "save", "change", "change-with-a-fact", "learning-step", "old-page"])
async def test_no_summary_comes_into_a_synths_memory_whoever_sends_one(instances, tmp_path, monkeypatch, way):
    """A file of an earlier release, a whole save, a change that carries one, a step whose model wrote one, and a page of before."""
    agents, authority, threads, sf, memory, agent = await synth_with(instances)
    owner = person(agents, authority, threads, monkeypatch, ALICE, tmp_path)
    path = f"/api/agent-instances/{agent.id}/memory"
    assert (await owner("POST", path + "/facts", json={"content": "Kept fact"})).status_code == 201
    base, before = backend(tmp_path), (await owner("GET", path)).json()
    summary = {"summary": "A profile of whoever spoke", "updatedAt": "2026-01-01T00:00:00Z"}
    written = {"user": {"workContext": summary}, "history": {"recentMonths": summary}}
    storage = await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True)
    if way == "import":
        assert (await owner("POST", path + "/import", json={"document": {**before, **written}})).status_code == 200
    elif way == "save":
        assert await asyncio.to_thread(storage.save, {**await asyncio.to_thread(storage.load, "analyst"), **written}, "analyst")
    elif way.startswith("change"):
        facts = {"upserts": [{"id": "new", "content": "Another fact"}]} if way == "change-with-a-fact" else {}
        await asyncio.to_thread(storage.apply_changes, {**facts, "summaries": written}, agent_name="analyst", expected_manifest_revision=before["revision"])
    elif way == "learning-step":
        base._llm = Model()
        chat, run = await run_for(authority, ALICE, agent)
        learner = await asyncio.to_thread(memory.manager, run, base)
        messages = [stamped("Please keep reports short.", "alice", "Ana"), AIMessage(content="I will keep them short.")]
        assert await asyncio.to_thread(learner._updater.update_memory, messages, thread_id=chat["thread_id"], agent_name="analyst", user_id="alice")
    else:
        assert (await owner("DELETE", path + "/profile")).status_code in (404, 405)
    shown = [(await owner("GET", path + route)).json() for route in ("", "/export")]
    assert "Kept fact" in [fact["content"] for fact in shown[0]["facts"]]
    assert not [part for document in shown for section in ("user", "history") for part in document[section].values() if part["summary"]]
    assert "whoever spoke" not in json.dumps(shown)


@pytest.mark.asyncio
async def test_a_run_of_a_synth_carries_no_summary_text_whoever_it_answers(instances, tmp_path, monkeypatch):
    """Whatever the storage gives: the prompt leaves summaries out by itself."""
    from deerflow.agent_instances.memory import SqlMemoryStorage

    agents, authority, threads, sf, memory, agent = await synth_with(instances)
    owner = person(agents, authority, threads, monkeypatch, ALICE, tmp_path)
    assert (await owner("POST", f"/api/agent-instances/{agent.id}/memory/facts", json={"content": "Kept fact"})).status_code == 201
    load = SqlMemoryStorage.load

    def with_a_summary(storage, *args, **scope):
        return {**load(storage, *args, **scope), "user": {"workContext": {"summary": "Works on the pricing team", "updatedAt": "2026-01-01T00:00:00Z"}}}

    monkeypatch.setattr(SqlMemoryStorage, "load", with_a_summary)
    base = backend(tmp_path)
    monkeypatch.setattr(manager_module, "_get_host_memory_manager", lambda: base)
    config = AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}})
    for actor in (ALICE, BOB):
        _chat, run = await run_for(authority, actor, agent)
        with memory_execution_scope(run):
            context = await asyncio.to_thread(_get_memory_context, None, app_config=config, user_id=actor.subject_id)
        assert "Kept fact" in context
        assert "User Context" not in context and "pricing team" not in context


async def conversation_with_two_people(authority, sf, agent):
    chat, run = await run_for(authority, BOB, agent)
    await join(sf, chat, ALICE)
    return chat


@pytest.mark.asyncio
@pytest.mark.parametrize("brief", ["Help the sales team. Keep prices to yourself.", ""], ids=["with-a-brief", "without-a-brief"])
async def test_the_step_after_a_run_and_the_flush_before_summarizing_are_told_the_synths_brief(instances, tmp_path, monkeypatch, brief):
    from deerflow.agents.memory.summarization_hook import memory_flush_hook
    from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
    from deerflow.agents.middlewares.summarization_middleware import SummarizationEvent

    snapshot = DefinitionSnapshot.capture(owner_id="alice", config={"name": "analyst", "skills": [], "mcp_plugins": []}, soul=brief)
    agents, authority, threads, sf, memory, agent = await synth_with(instances, snapshot=snapshot)
    base = backend(tmp_path)
    model = Model()
    base._llm = model
    monkeypatch.setattr(manager_module, "_get_host_memory_manager", lambda: base)
    chat = await conversation_with_two_people(authority, sf, agent)
    run = await authority.execution(actor=BOB, thread_id=chat["thread_id"])
    assert run.participants == 2
    messages = [stamped("Please keep reports short.", "alice", "Ana"), AIMessage(content="I will keep them short."), stamped("And put the date on top.", "bob", "Ben"), AIMessage(content="Date on top.")]
    runtime = SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: run, "thread_id": chat["thread_id"], "user_id": "bob"})
    await MemoryMiddleware(agent_name="analyst").aafter_agent({"messages": messages}, runtime)
    manager = await asyncio.to_thread(memory.manager, run, base)
    assert await asyncio.to_thread(manager.shutdown_flush, 10)
    event = SummarizationEvent(thread_id=chat["thread_id"], agent_name="analyst", runtime=runtime, messages_to_summarize=tuple(messages[:2]), preserved_messages=())
    await asyncio.to_thread(memory_flush_hook, event)
    await asyncio.to_thread(manager.shutdown_flush, 10)
    assert len(model.prompts) == 2
    for system in system_texts(model):
        assert system.endswith(SYNTH_NAMES_INSTRUCTION + ("\n\n" + SYNTH_BRIEF_INSTRUCTION + "\n" + brief if brief else ""))
    conversation = [next(message.content for message in prompt if message.type == "human") for prompt in model.prompts]
    assert 'Person {"name": "Ana"}: Please keep reports short.' in conversation[0] and 'Person {"name": "Ben"}: And put the date on top.' in conversation[0]
    assert "\nUser:" not in conversation[0] and "User: " not in conversation[1]


@pytest.mark.asyncio
async def test_a_memory_write_queued_before_the_owner_changed_the_brief_is_refused_and_writes_nothing(instances, tmp_path, monkeypatch):
    agents, authority, threads, sf, memory, agent = await synth_with(instances)
    base = backend(tmp_path)
    base._llm = Model()
    monkeypatch.setattr(manager_module, "_get_host_memory_manager", lambda: base)
    chat, run = await run_for(authority, BOB, agent)
    queued = await asyncio.to_thread(memory.manager, run, base)
    # The owner adopts a new brief: the synth's revision and generation move on.
    changed = DefinitionSnapshot.capture(owner_id="alice", config=run.definition.config, soul="A brief the owner wrote after the run was admitted.")
    async with sf() as session, session.begin():
        session.add(AgentDefinitionRevisionRow(revision=changed.revision, owner_id=changed.owner_id, config=changed.config, soul=changed.soul))
        await session.flush()
        row = await session.get(AgentInstanceRow, agent.id)
        row.generation += 1
        row.definition_revision = changed.revision
    messages = [stamped("Please keep reports short.", "bob", "Ben"), AIMessage(content="I will keep them short.")]
    assert not await asyncio.to_thread(queued._updater.update_memory, messages, thread_id=chat["thread_id"], agent_name="analyst", user_id="bob")
    assert (await stored_memory(sf, agent.id))["facts"] == []


@pytest.mark.asyncio
async def test_the_owners_own_edits_build_a_manager_with_no_brief_and_write_what_the_owner_sent(instances, tmp_path, monkeypatch):
    agents, authority, threads, sf, memory, agent = await synth_with(instances, snapshot=DefinitionSnapshot.capture(owner_id="alice", config={"name": "analyst", "skills": [], "mcp_plugins": []}, soul="Keep prices to yourself."))
    bound = []
    original = DeerMem.with_storage

    def recording(self, storage, **options):
        bound.append(options)
        return original(self, storage, **options)

    monkeypatch.setattr(DeerMem, "with_storage", recording)
    owner = person(agents, authority, threads, monkeypatch, ALICE, tmp_path)
    path = f"/api/agent-instances/{agent.id}/memory"
    assert (await owner("POST", path + "/facts", json={"content": "The owner's own note", "confidence": 0.8})).status_code == 201
    assert (await owner("POST", path + "/import", json={"document": {"facts": [{"content": "Imported by the owner", "id": "fact_imported"}]}})).status_code == 200
    assert bound == [{}, {}]
    facts = (await owner("GET", path)).json()["facts"]
    assert [fact["content"] for fact in facts] == ["Imported by the owner"]


@pytest.mark.asyncio
async def test_a_fact_says_how_the_synth_came_to_know_it_and_never_which_conversation(instances, tmp_path, monkeypatch):
    from test_agent_access_answers import _tables

    from deerflow.agent_instances.work import AgentWork
    from deerflow.agent_instances.work_contract import DelegateWork

    snapshot = DefinitionSnapshot.capture(owner_id="alice", config={"name": "analyst", "skills": [], "mcp_plugins": [], "work_policy": {"enabled": True}}, soul="Help.")
    agents, authority, threads, sf, memory, agent = await synth_with(instances, snapshot=snapshot)
    await _tables(sf)
    owner = person(agents, authority, threads, monkeypatch, ALICE, tmp_path)
    path = f"/api/agent-instances/{agent.id}/memory"
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    work_chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    work = await AgentWork(agents).delegate(actor=ALICE, instance_id=agent.id, request=DelegateWork(operation_id=operation(), objective="Review", success_criteria="Reviewed"))
    async with sf() as session, session.begin():
        binding = await session.get(AgentConversationRow, work_chat["thread_id"])
        binding.kind, binding.work_id = "assignment", work["id"]
    facts = [
        {"id": "fact_chat", "content": "From a conversation", "source": chat["thread_id"]},
        {"id": "fact_work", "content": "From an assignment", "source": work_chat["thread_id"]},
        {"id": "fact_hand", "content": "Written by hand", "source": "manual"},
    ]
    storage = await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True)
    assert await asyncio.to_thread(storage.save, {"facts": facts}, "analyst")
    for route in ("", "/export"):
        shown = (await owner("GET", path + route)).json()
        assert {fact["id"]: fact["source"] for fact in shown["facts"]} == {"fact_chat": "conversation", "fact_work": "assignment", "fact_hand": "manual"}
        assert chat["thread_id"] not in json.dumps(shown) and work_chat["thread_id"] not in json.dumps(shown)


@pytest.mark.asyncio
async def test_an_import_ignores_thread_ids_and_brings_no_summary(instances, tmp_path, monkeypatch):
    agents, authority, threads, sf, memory, agent = await synth_with(instances)
    owner = person(agents, authority, threads, monkeypatch, ALICE, tmp_path)
    path = f"/api/agent-instances/{agent.id}/memory"
    document = {
        "facts": [{"id": "fact_a", "content": "Imported fact", "source": "some-thread-id"}, {"id": "fact_b", "content": "Round trip", "source": "conversation"}],
        "user": {"workContext": {"summary": "A summary the import must not write"}},
        "history": {"recentMonths": {"summary": "Another one"}},
    }
    assert (await owner("POST", path + "/import", json={"document": document})).status_code == 200
    shown = (await owner("GET", path)).json()
    assert {fact["id"]: fact["source"] for fact in shown["facts"]} == {"fact_a": "manual", "fact_b": "manual"}
    assert shown["user"]["workContext"].get("summary", "") == "" and shown["history"]["recentMonths"].get("summary", "") == ""
    assert {fact["source"]["threadId"] for fact in (await stored_memory(sf, agent.id))["facts"]} == {None}


@pytest.mark.asyncio
async def test_the_run_counts_every_person_who_was_ever_in_the_conversation(instances):
    from test_agent_conversations import conversations

    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, shared_with=BOB)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    assert (await authority.execution(actor=ALICE, thread_id=chat["thread_id"])).participants == 1
    await join(sf, chat, BOB)
    await join(sf, chat, BOB, left=True)
    assert (await authority.execution(actor=ALICE, thread_id=chat["thread_id"])).participants == 2
    async with sf() as session:
        assert len((await session.scalars(select(AgentConversationParticipantRow).where(AgentConversationParticipantRow.thread_id == chat["thread_id"]))).all()) == 2


@pytest.mark.asyncio
async def test_the_marker_the_gateway_sets_itself_leaves_the_memory_out_of_a_real_synth_conversation(instances, monkeypatch):
    """No test header here: ``admit_request`` finds the synth's thread and the participant, and the route answers what the person may read."""
    from unittest.mock import AsyncMock

    from test_agent_conversations import conversations

    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, shared_with=BOB)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    secret = "<memory>Ben's salary is secret.</memory>"
    thread_id = chat["thread_id"]

    async def page(actor):
        app = app_for(agents, authority, threads, monkeypatch, actor=actor)
        app.state.feedback_repo = AsyncMock(list_by_run_ids=AsyncMock(return_value={}), list_by_thread_grouped=AsyncMock(return_value={}))
        rows = [
            ("llm.human.input", {"type": "human", "id": "m1__user", "content": "Hello", "additional_kwargs": {}}),
            ("llm.human.input", {"type": "human", "id": "m1__memory", "content": secret, "additional_kwargs": {"hide_from_ui": True, "dynamic_context_reminder": True}}),
            ("llm.ai.response", {"type": "ai", "id": "a1", "content": "Hi", "additional_kwargs": {}}),
        ]
        if not await app.state.run_event_store.list_events(thread_id, "run-1"):
            for event_type, content in rows:
                await app.state.run_event_store.put(thread_id=thread_id, run_id="run-1", event_type=event_type, category="message", content=content, metadata={"caller": "lead_agent"})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test", cookies={"access_token": "fixture"}) as client:
            return await client.get(f"/api/threads/{thread_id}/messages/page?limit=10")

    reads = await page(ALICE)
    assert reads.status_code == 200, reads.text
    assert [row["content"]["id"] for row in reads.json()["data"]] == ["m1__user", "a1"] and secret not in reads.text
    # Somebody with access to the synth who is not in the conversation is told it is not there, never its content.
    outsider = await page(BOB)
    assert (outsider.status_code, outsider.json()["reason"]) == (404, "unavailable")


@pytest.mark.asyncio
async def test_a_run_streamed_without_a_thread_in_its_address_never_streams_the_synths_memory(instances, monkeypatch):
    """``POST /api/runs/stream`` names its thread in the body, so no thread gate marks the request: starting the run does."""
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.store.memory import InMemoryStore
    from test_agent_conversations import conversations

    from app.gateway import services
    from deerflow.agent_instances import runtime
    from deerflow.config.app_config import reset_app_config, set_app_config
    from deerflow.runtime.runs import worker
    from deerflow.runtime.stream_bridge.memory import MemoryStreamBridge
    from deerflow.runtime.user_context import reset_current_user, set_current_user

    agents, authority, threads, sf = await conversations(instances)
    agent = await create(agents, shared_with=BOB)
    chat = await authority.create(actor=BOB, instance_id=agent.id, creation_id=operation())
    app = app_for(agents, authority, threads, monkeypatch, actor=BOB)
    app.state.stream_bridge = MemoryStreamBridge()
    app.state.checkpointer, app.state.store = InMemorySaver(), InMemoryStore()
    app.state.run_events_config, app.state.scheduled_task_service, app.state.checkpoint_channel_mode = None, None, "full"
    config = run_config()
    monkeypatch.setattr("app.gateway.deps.get_config", lambda: config)
    provider = SimpleNamespace(app_config=config, skill_revision="e" * 64, close=lambda: None)

    async def prepare(execution, **kwargs):
        return provider

    async def no_scan(*args, **kwargs):
        return None

    class Graph:
        async def aget_state(self, config):
            return SimpleNamespace(config={}, values={}, metadata={}, next=())

        async def astream(self, graph_input, config=None, **kwargs):
            memory = HumanMessage(content="<memory>Ana's salary is secret.</memory>", id="m1__memory", additional_kwargs={"hide_from_ui": True, "dynamic_context_reminder": True})
            yield {"messages": [memory, HumanMessage(content="work", id="m1__user"), AIMessage(content="Work complete", id="a1")]}

    monkeypatch.setattr(runtime, "prepare_environment", prepare)
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *_: lambda **kwargs: Graph())
    monkeypatch.setattr(worker, "capture_output_snapshot", no_scan)
    monkeypatch.setattr(worker, "capture_workspace_snapshot", no_scan)
    set_app_config(config)
    token = set_current_user(SimpleNamespace(id="bob", system_role="user", role="user"))
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
            body = {"input": {"messages": [{"role": "user", "content": "work"}]}, "config": {"configurable": {"thread_id": chat["thread_id"]}}}
            answer = await asyncio.wait_for(client.post("/api/runs/stream", json=body), 60)
    finally:
        reset_current_user(token)
        reset_app_config()
    assert answer.status_code == 200, answer.text
    assert "event: values" in answer.text and "Work complete" in answer.text
    assert "salary is secret" not in answer.text and "m1__memory" not in answer.text
