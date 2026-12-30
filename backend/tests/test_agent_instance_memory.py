"""Instance facts and summaries use actual SQL authority, never fake users."""

import asyncio
import json
import threading
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import text as sql_text
from test_agent_conversations import conversations
from test_agent_instances import create, owned_by
from test_agent_instances import instances as instances

from deerflow.agent_instances.contract import AgentDenied, NotOwner
from deerflow.agent_instances.memory import InstanceMemory
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow, AgentMemoryMarkRow, AgentMemoryRow
from deerflow.persistence.memory_clearings import MemoryClearingRow
from deerflow.persistence.memory_items import MemoryItemRow, MemoryItemVectorRow, of_bot, read_document


@pytest.mark.asyncio
async def test_actual_memory_tools_ignore_forged_requester_scope_and_work_for_everyone_with_access(instances, tmp_path, monkeypatch):
    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
    from deerflow.agent_instances.memory import execution_memory_enabled
    from deerflow.agents.memory import manager as manager_module
    from deerflow.agents.memory.tools import memory_add_tool, memory_search_tool
    from deerflow.config.memory_config import MemoryConfig

    agents, authority, threads, sf, memory = await setup_memory(instances)
    agents.memory_service = memory
    agent = await create(agents, custody="company", shared_with=BOB)
    chat = await authority.create(actor=BOB, instance_id=agent.id, creation_id=operation())
    execution = await authority.execution(actor=BOB, thread_id=chat["thread_id"])
    base = backend(tmp_path)
    monkeypatch.setattr(manager_module, "_get_host_memory_manager", lambda: base)
    legacy_before = {str(path): path.read_bytes() for path in (tmp_path / "private").rglob("*") if path.is_file()}
    runtime = SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: execution, "user_id": "mallory", "agent_name": "private"})
    result = json.loads(await asyncio.to_thread(memory_add_tool.func, runtime, "Shared fact"))
    assert result["status"] == "added", result
    assert json.loads(await asyncio.to_thread(memory_search_tool.func, runtime, "Shared"))["count"] == 1
    assert {str(path): path.read_bytes() for path in (tmp_path / "private").rglob("*") if path.is_file()} == legacy_before
    assert execution.instance.access == "shared" and execution_memory_enabled(execution, MemoryConfig())
    async with sf() as session, session.begin():
        await session.delete(await session.get(AgentInstanceGrantRow, (agent.id, "bob")))
    assert "error" in json.loads(await asyncio.to_thread(memory_add_tool.func, runtime, "Forbidden"))
    assert not execution_memory_enabled(execution, MemoryConfig(enabled=False))
    assert not execution_memory_enabled(execution, MemoryConfig(manager_class="noop"))


@pytest.mark.asyncio
async def test_in_flight_extraction_holds_no_sql_lock_and_cannot_resurrect_cleared_memory(instances, tmp_path):
    from langchain_core.messages import AIMessage, HumanMessage

    agents, authority, threads, sf, memory = await setup_memory(instances)
    agent = await create(agents)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    execution = await authority.execution(actor=ALICE, thread_id=chat["thread_id"])
    scoped = backend(tmp_path).with_storage(await memory.bind(actor=ALICE, instance_id=agent.id, execution=execution))
    entered, release = threading.Event(), threading.Event()

    class Model:
        def invoke(self, *args, **kwargs):
            entered.set()
            assert release.wait(10)
            return SimpleNamespace(
                content=json.dumps(
                    {"user": {}, "history": {}, "factsToRemove": [], "newFacts": [{"content": "Old queued fact", "confidence": 0.9, "scope": "user", "durability": "durable", "authority": "descriptive", "category": "context"}]}
                )
            )

    scoped._updater._llm = Model()
    work = asyncio.create_task(
        asyncio.to_thread(
            scoped._updater.update_memory,
            [HumanMessage(content="Remember that our company uses blue labels."), AIMessage(content="I will remember the blue label convention.")],
            thread_id=chat["thread_id"],
            agent_name="analyst",
            user_id="alice",
        )
    )
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        clearing = backend(tmp_path).with_storage(await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True))
        await asyncio.wait_for(asyncio.to_thread(clearing.clear_memory, agent_name="analyst", user_id="alice"), 5)
    finally:
        release.set()
        assert await work is False
    fresh = backend(tmp_path).with_storage(await memory.bind(actor=ALICE, instance_id=agent.id))
    assert (await asyncio.to_thread(fresh.get_memory, agent_name="analyst", user_id="alice"))["facts"] == []


@pytest.mark.asyncio
async def test_http_memory_management_and_provider_ceiling(instances, tmp_path, monkeypatch):
    import httpx
    from test_agent_conversation_http import app_for

    agents, authority, threads, sf, memory = await setup_memory(instances)
    agents.memory_service = memory
    agent = await create(agents, custody="company", shared_with=BOB)
    monkeypatch.setattr("deerflow.agents.memory.manager._get_host_memory_manager", lambda: backend(tmp_path))
    app = app_for(agents, authority, threads, monkeypatch, actor=ALICE, permissions=["agents:read", "agents:write", "memory:read", "memory:write"])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        endpoint = f"/api/agent-instances/{agent.id}/memory"
        first = await client.get(endpoint)
        assert first.status_code == 200 and first.json()["facts"] == [], first.text
        response = await client.post(endpoint + "/facts", json={"content": "HTTP instance fact", "confidence": 0.8})
        assert response.status_code == 201, response.text
        exported = await client.get(endpoint + "/export")
        assert exported.status_code == 200 and exported.json()["facts"][0]["content"] == "HTTP instance fact"
        assert (await client.delete(endpoint)).status_code == 200
    from app.gateway.refusals import refusal_handler
    from deerflow.agent_instances.contract import Refusal

    shared = app_for(agents, authority, threads, monkeypatch, permissions=["agents:read", "agents:write", "memory:read", "memory:write"])
    shared.add_exception_handler(Refusal, refusal_handler)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=shared), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        # Only the owner reads or changes the memory; a person it is shared with is told so.
        answers = [await client.request(method, endpoint) for method in ("GET", "DELETE")]
        assert [(answer.status_code, answer.json()["reason"]) for answer in answers] == [(403, "not-owner")] * 2
    limited = app_for(agents, authority, threads, monkeypatch, actor=ALICE, permissions=["agents:read"])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=limited), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        assert (await client.get(endpoint)).status_code == 403


@pytest.mark.asyncio
async def test_instance_prompt_and_model_dispatch_recheck_whole_memory_audience(instances, tmp_path, monkeypatch):
    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
    from deerflow.agent_instances.middleware import InstanceAuthorityMiddleware
    from deerflow.agents.lead_agent.prompt import _get_memory_context
    from deerflow.agents.memory import manager as manager_module
    from deerflow.agents.memory.manager import memory_execution_scope
    from deerflow.config.app_config import AppConfig

    agents, authority, threads, sf, memory = await setup_memory(instances)
    agents.memory_service = memory
    agent = await create(agents, custody="company", shared_with=BOB)
    chat = await authority.create(actor=BOB, instance_id=agent.id, creation_id=operation())
    execution = await authority.execution(actor=BOB, thread_id=chat["thread_id"])
    base = backend(tmp_path)
    manual = base.with_storage(await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True))
    await asyncio.to_thread(manual.create_fact, "Instance-only injection", agent_name="analyst", user_id="alice")
    monkeypatch.setattr(manager_module, "_get_host_memory_manager", lambda: base)
    config = AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}})
    with memory_execution_scope(execution):
        content = await asyncio.to_thread(_get_memory_context, "forged-private-name", app_config=config, user_id="forged-human")
        assert "Instance-only injection" in content
    middleware = InstanceAuthorityMiddleware(require_memory_audience=True)
    runtime = SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: execution})
    await middleware.abefore_model({}, runtime)
    async with sf() as session, session.begin():
        await session.delete(await session.get(AgentInstanceGrantRow, (agent.id, "bob")))
    with pytest.raises(AgentDenied):
        await middleware.abefore_model({}, runtime)


async def setup_memory(instances):
    agents, authority, threads, sf = await conversations(instances)
    async with sf.kw["bind"].begin() as connection:
        for row in (AgentMemoryRow, AgentMemoryMarkRow, MemoryClearingRow, MemoryItemRow, MemoryItemVectorRow):
            await connection.run_sync(row.__table__.create, checkfirst=True)
    return agents, authority, threads, sf, InstanceMemory(agents)


async def stored_memory(sf, instance_id):
    async with sf() as session:
        return await session.run_sync(read_document, of_bot(instance_id))


def backend(tmp_path):
    return DeerMem(backend_config={"storage_path": str(tmp_path / "private"), "token_counting": "char", "debounce_seconds": 300})


@pytest.mark.asyncio
async def test_distinct_instances_share_neither_facts_nor_summaries_and_new_chats_retain_them(instances, tmp_path):
    agents, authority, threads, sf, memory = await setup_memory(instances)
    one = await create(agents, custody="company", shared_with=BOB)
    two = await create(agents, custody="company", shared_with=BOB)
    base = backend(tmp_path)
    private = base._storage.load(user_id="alice")
    private["user"]["workContext"]["summary"] = "Creator's personal secret"
    base._storage.save(private, user_id="alice")
    scoped = base.with_storage(await memory.bind(actor=ALICE, instance_id=one.id, management_write=True))
    assert "personal secret" not in await asyncio.to_thread(scoped.get_context, "alice", agent_name="analyst")
    document, fact = await asyncio.to_thread(scoped.create_fact, "Company preference", agent_name="analyst", user_id="alice")
    # A save of a whole memory that holds a summary stores its facts and not the summary.
    document["user"]["workContext"] = {"summary": "Company summary", "updatedAt": "2026-01-01T00:00:00Z"}
    assert await asyncio.to_thread(scoped._storage.save, document, "analyst", user_id="alice")
    assert "Company summary" not in json.dumps(await asyncio.to_thread(scoped.get_memory, agent_name="analyst", user_id="alice"))
    for actor in (ALICE, BOB):
        chat = await authority.create(actor=actor, instance_id=one.id, creation_id=operation())
        execution = await authority.execution(actor=actor, thread_id=chat["thread_id"])
        retained = base.with_storage(await memory.bind(actor=actor, instance_id=one.id, execution=execution), synth=True, brief="")
        content = await asyncio.to_thread(retained.get_context, actor.subject_id, agent_name="analyst")
        # A synth's runs are given what it learned and no summary of anyone.
        assert "Company summary" not in content and "Company preference" in content and "personal secret" not in content
    with pytest.raises(NotOwner):
        await memory.bind(actor=BOB, instance_id=two.id)
    empty = base.with_storage(await memory.bind(actor=ALICE, instance_id=two.id))
    assert (await asyncio.to_thread(empty.get_memory, agent_name="analyst", user_id="alice"))["facts"] == []
    assert "Company summary" not in await asyncio.to_thread(empty.get_context, "alice", agent_name="analyst")
    assert "personal secret" in base._storage.load(user_id="alice")["user"]["workContext"]["summary"]


@pytest.mark.asyncio
async def test_clear_and_import_fence_queued_epoch_without_refresh_on_reload(instances, tmp_path):
    agents, authority, threads, sf, memory = await setup_memory(instances)
    agent = await create(agents)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    execution = await authority.execution(actor=ALICE, thread_id=chat["thread_id"])
    storage = await memory.bind(actor=ALICE, instance_id=agent.id, execution=execution)
    base = backend(tmp_path)
    delayed = base.with_storage(storage)
    manager = base.with_storage(await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True))
    await asyncio.to_thread(manager.clear_memory, agent_name="analyst", user_id="alice")
    await asyncio.to_thread(storage.reload, "analyst", user_id="alice")
    with pytest.raises(AgentDenied):
        await asyncio.to_thread(delayed.create_fact, "Late extraction", agent_name="analyst", user_id="alice")
    fresh = base.with_storage(await memory.bind(actor=ALICE, instance_id=agent.id, execution=execution))
    assert (await asyncio.to_thread(fresh.get_memory, agent_name="analyst", user_id="alice"))["facts"] == []
    imported = base.with_storage(await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True))
    await asyncio.to_thread(imported.import_memory, {"facts": [], "history": {"recentMonths": {"summary": "Replacement"}}}, agent_name="analyst", user_id="alice")
    with pytest.raises(AgentDenied):
        await asyncio.to_thread(fresh.create_fact, "Another late update", agent_name="analyst", user_id="alice")


@pytest.mark.asyncio
async def test_current_grants_generation_and_deleted_conversation_fence_memory(instances, tmp_path):
    agents, authority, threads, sf, memory = await setup_memory(instances)
    agent = await create(agents, custody="company", shared_with=BOB)
    chat = await authority.create(actor=BOB, instance_id=agent.id, creation_id=operation())
    execution = await authority.execution(actor=BOB, thread_id=chat["thread_id"])
    scoped = backend(tmp_path).with_storage(await memory.bind(actor=BOB, instance_id=agent.id, execution=execution))
    async with sf() as session, session.begin():
        await session.delete(await session.get(AgentInstanceGrantRow, (agent.id, "bob")))
    with pytest.raises(AgentDenied):
        await asyncio.to_thread(scoped.get_memory, agent_name="analyst", user_id="bob")
    with pytest.raises(AgentDenied):
        await memory.bind(actor=BOB, instance_id=agent.id, execution=execution)
    async with sf() as session, session.begin():
        session.add(AgentInstanceGrantRow(instance_id=agent.id, user_id="bob"))
        row = await session.get(AgentInstanceRow, agent.id)
        row.status = "deleted"
        row.generation += 1
    with pytest.raises(AgentDenied):
        await asyncio.to_thread(scoped.create_fact, "Deleted", agent_name="analyst", user_id="bob")
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, agent.id)).status = "active"
    with pytest.raises(AgentDenied):
        await asyncio.to_thread(scoped.create_fact, "Restored but stale", agent_name="analyst", user_id="bob")
    refreshed = replace(execution, instance=await agents.get(actor=BOB, instance_id=agent.id))
    current = backend(tmp_path).with_storage(await memory.bind(actor=BOB, instance_id=agent.id, execution=refreshed))
    await threads.delete(chat["thread_id"], user_id="bob")
    with pytest.raises(AgentDenied):
        await asyncio.to_thread(current.create_fact, "Chat deleted", agent_name="analyst", user_id="bob")


@pytest.mark.asyncio
async def test_passive_capture_and_compaction_flush_use_instance_storage(instances, tmp_path, monkeypatch):
    from langchain_core.messages import AIMessage, HumanMessage

    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
    from deerflow.agents.memory import manager as manager_module
    from deerflow.agents.memory.summarization_hook import memory_flush_hook
    from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
    from deerflow.agents.middlewares.summarization_middleware import SummarizationEvent

    agents, authority, threads, sf, memory = await setup_memory(instances)
    agents.memory_service = memory
    agent = await create(agents)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    execution = await authority.execution(actor=ALICE, thread_id=chat["thread_id"])
    base = backend(tmp_path)
    base._llm = SimpleNamespace(
        invoke=lambda *a, **kw: SimpleNamespace(
            content=json.dumps(
                {"user": {}, "history": {}, "factsToRemove": [], "newFacts": [{"content": "Passive shared fact", "category": "context", "confidence": 0.9, "scope": "user", "durability": "durable", "authority": "descriptive"}]}
            )
        )
    )
    monkeypatch.setattr(manager_module, "_get_host_memory_manager", lambda: base)
    runtime = SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: execution, "thread_id": chat["thread_id"], "user_id": "alice"})
    messages = [HumanMessage(content="Remember our team's blue labels."), AIMessage(content="I will retain the blue label convention.")]
    middleware = MemoryMiddleware(agent_name="analyst")
    await middleware.aafter_agent({"messages": messages}, runtime)
    scoped = await asyncio.to_thread(memory.manager, execution, base)
    assert scoped._queue.pending_count == 1
    assert await asyncio.to_thread(scoped.shutdown_flush, 5)
    document = await asyncio.to_thread(scoped.get_memory, agent_name="analyst", user_id="alice")
    assert [f["content"] for f in document["facts"]] == ["Passive shared fact"]
    event = SummarizationEvent(thread_id=chat["thread_id"], agent_name="analyst", runtime=runtime, messages_to_summarize=tuple(messages), preserved_messages=())
    await asyncio.to_thread(memory_flush_hook, event)
    assert await asyncio.to_thread(scoped.shutdown_flush, 5)
    assert base._storage.load("analyst", user_id="alice")["facts"] == []


@pytest.mark.asyncio
async def test_concurrent_duplicate_fact_and_the_next_owner_keeps_the_memory(instances, tmp_path, monkeypatch):
    agents, authority, threads, sf, memory = await setup_memory(instances)
    agent = await create(agents, custody="company", shared_with=BOB)
    base = backend(tmp_path)
    one = base.with_storage(await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True))
    two = base.with_storage(await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True))
    results = await asyncio.gather(asyncio.to_thread(one.create_fact, "same fact", agent_name="analyst", user_id="alice"), asyncio.to_thread(two.create_fact, "same fact", agent_name="analyst", user_id="alice"), return_exceptions=True)
    # Both owners' calls find the fact added, and it is one.
    assert len({fact_id for _document, fact_id in results}) == 1
    human = agents.directory.human

    async def remaining(actor):
        return None if actor == ALICE else await human(actor)

    agents.directory.human = remaining
    agents.files.registry._resolver._human = remaining
    with pytest.raises(NotOwner):
        await memory.bind(actor=BOB, instance_id=agent.id)
    await owned_by(agents, agent, BOB)
    retained = base.with_storage(await memory.bind(actor=BOB, instance_id=agent.id))
    assert len((await asyncio.to_thread(retained.get_memory, agent_name="analyst", user_id="bob"))["facts"]) == 1


@pytest.mark.asyncio
async def test_memory_document_bounds_and_sync_host_loop_refuse_without_writes(instances, tmp_path):

    agents, authority, threads, sf, memory = await setup_memory(instances)
    agent = await create(agents)
    storage = await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True)
    manager = backend(tmp_path).with_storage(storage)
    with pytest.raises(AgentDenied, match="worker thread"):
        manager.get_memory(agent_name="analyst", user_id="alice")
    with pytest.raises(ValueError, match="too long"):
        await asyncio.to_thread(manager.create_fact, "x" * 65537, agent_name="analyst", user_id="alice")
    assert (await asyncio.to_thread(manager.get_memory, agent_name="analyst", user_id="alice"))["facts"] == []


@pytest.mark.asyncio
async def test_manager_construction_does_not_hold_mutex_while_waiting_for_host_loop(tmp_path, monkeypatch):
    from deerflow.agent_instances.memory import SqlMemoryStorage

    memory = InstanceMemory(None)
    loop = asyncio.get_running_loop()
    execution = SimpleNamespace(owner_loop=loop, requester=ALICE, instance=SimpleNamespace(id="a" * 32), definition=SimpleNamespace(soul=""))
    entered, release = asyncio.Event(), asyncio.Event()

    async def blocked_bind(**kwargs):
        entered.set()
        await release.wait()
        return SqlMemoryStorage(memory, None)

    monkeypatch.setattr(memory, "bind", blocked_bind)
    construction = asyncio.create_task(asyncio.to_thread(memory.manager, execution, backend(tmp_path)))
    finishing = None
    try:
        await asyncio.wait_for(entered.wait(), 2)
        finishing = asyncio.create_task(asyncio.to_thread(memory.finish, execution))
        # This executes off-loop so the old deadlock fails without hanging pytest.
        # Production finish runs on the host loop; acquiring the same mutex there
        # would prevent the pending bridge from ever receiving its bind result.
        await asyncio.wait_for(asyncio.shield(finishing), 3)
        memory.finish(execution)
        await asyncio.sleep(0)
    finally:
        release.set()
        await construction
        if finishing is not None:
            await finishing


@pytest.mark.parametrize("capability", ["enabled", "shared", "disabled", "unsupported"])
def test_real_lead_tool_mode_assembly_exposes_only_qualified_instance_memory(capability, monkeypatch):
    from test_agent_assembly_descriptor import TestLeadAgentAssembly
    from test_agent_execution_runtime import execution

    from deerflow.agent_instances.contract import AgentInstance
    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
    from deerflow.agents.lead_agent import agent as lead
    from deerflow.config.memory_config import MemoryConfig

    config = TestLeadAgentAssembly._isolate_from_the_ambient_config(monkeypatch)
    config.memory = MemoryConfig(enabled=capability != "disabled", mode="tool", injection_enabled=False, manager_class="noop" if capability == "unsupported" else "deermem")
    bound = execution()
    identity = AgentInstance(**vars(bound.instance), access="shared" if capability == "shared" else "owner")
    bound = replace(bound, instance=identity)
    assembly = lead.assemble_lead_agent({"context": {AGENT_EXECUTION_CONTEXT_KEY: bound}, "configurable": {"thread_id": "chat"}}, app_config=config)
    names = {tool.name for tool in assembly.graph["tools"]}
    memory_tools = {"memory_search", "memory_add", "memory_update", "memory_delete"}
    assert (names & memory_tools) == (memory_tools if capability in {"enabled", "shared"} else set())


@pytest.mark.asyncio
async def test_shutdown_waits_for_construction_without_blocking_host_finish(tmp_path, monkeypatch):
    from deerflow.agent_instances.memory import SqlMemoryStorage

    memory = InstanceMemory(None)
    execution = SimpleNamespace(owner_loop=asyncio.get_running_loop(), requester=ALICE, instance=SimpleNamespace(id="a" * 32), definition=SimpleNamespace(soul=""))
    entered, release = asyncio.Event(), asyncio.Event()

    async def bind(**kwargs):
        entered.set()
        await release.wait()
        return SqlMemoryStorage(memory, None)

    monkeypatch.setattr(memory, "bind", bind)
    base = backend(tmp_path)
    construction = asyncio.create_task(asyncio.to_thread(memory.manager, execution, base))
    await asyncio.wait_for(entered.wait(), 2)
    shutdown = asyncio.create_task(asyncio.to_thread(memory.shutdown_flush, 5))

    async def closing():
        while not memory._closing:
            await asyncio.sleep(0)

    try:
        await asyncio.wait_for(closing(), 2)
        memory.finish(execution)
        await asyncio.sleep(0)
    finally:
        release.set()
        await construction
    assert await shutdown is True
    with pytest.raises(AgentDenied, match="closing"):
        await asyncio.to_thread(memory.manager, execution, base)


@pytest.mark.asyncio
async def test_a_finished_run_memory_is_not_idle_while_an_update_waits_behind_its_writer(tmp_path, monkeypatch):
    """The next run retires a finished run's memory only once nothing of it is queued."""
    from deerflow.agent_instances.memory import SqlMemoryStorage

    memory = InstanceMemory(None)
    loop = asyncio.get_running_loop()
    runs = []

    def run():
        runs.append(SimpleNamespace(owner_loop=loop, requester=ALICE, instance=SimpleNamespace(id="a" * 32), definition=SimpleNamespace(soul="")))
        return runs[-1]

    async def bind(**kwargs):
        return SqlMemoryStorage(memory, None)

    monkeypatch.setattr(memory, "bind", bind)
    base = backend(tmp_path)
    finished = run()
    queue = (await asyncio.to_thread(memory.manager, finished, base))._queue
    entered = {name: threading.Event() for name in ("first", "second")}
    release = {name: threading.Event() for name in entered}

    def update_memory(*, thread_id, **kwargs):
        entered[thread_id].set()
        assert release[thread_id].wait(10)
        return True

    monkeypatch.setattr(queue, "_updater", SimpleNamespace(update_memory=update_memory))

    async def held_after_another_run():
        await asyncio.to_thread(memory.manager, run(), base)
        return id(finished) in memory._managers

    follow_up = threading.Thread(target=queue._process_queue, daemon=True)
    try:
        queue.add_nowait(thread_id="first", messages=["m"])
        assert await asyncio.to_thread(entered["first"].wait, 10)
        queue.add_nowait(thread_id="second", messages=["m"])
        memory.finish(finished)
        assert await held_after_another_run()

        # Between the writer and its follow-up: no timer may take the item meanwhile.
        monkeypatch.setattr(queue, "_schedule_timer", lambda delay: None)
        release["first"].set()

        async def writer_ended():
            while queue.is_processing:
                await asyncio.sleep(0.01)

        await asyncio.wait_for(writer_ended(), 10)
        assert queue.pending_count == 1
        assert await held_after_another_run()

        follow_up.start()
        assert await asyncio.to_thread(entered["second"].wait, 10)
        assert await held_after_another_run()
        release["second"].set()
        await asyncio.to_thread(follow_up.join, 10)
        assert not await held_after_another_run()
    finally:
        for event in release.values():
            event.set()


@pytest.mark.asyncio
async def test_synth_memory_edit_cannot_repeat_another_fact(instances, tmp_path, monkeypatch):
    import httpx
    from test_agent_conversation_http import app_for

    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
    from deerflow.agents.memory import manager as manager_module
    from deerflow.agents.memory.tools import memory_update_tool

    agents, authority, threads, sf, memory = await setup_memory(instances)
    agents.memory_service = memory
    agent = await create(agents)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    base = backend(tmp_path)
    storage = await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True)
    manager = base.with_storage(storage)
    scope = {"agent_name": "analyst", "user_id": "alice"}

    def call(operation_name, *args, **kwargs):
        return asyncio.to_thread(getattr(manager, operation_name), *args, **kwargs, **scope)

    _, first = await call("create_fact", "Invoices go out\r\non Friday")
    _, second = await call("create_fact", "Invoices go out on Monday")
    for text in ("Invoices go out\r\non Friday", "  invoices go out\non FRIDAY "):
        # The edited fact goes into the one that has the text, so that there is one.
        assert [fact["id"] for fact in (await call("update_fact", second, content=text))["facts"]] == [first]
        _, second = await call("create_fact", "Invoices go out on Monday")
    document, again = await call("create_fact", "Invoices go out\non Friday")
    assert again == first and len(document["facts"]) == 2

    monkeypatch.setattr("deerflow.agents.memory.manager._get_host_memory_manager", lambda: base)
    app = app_for(agents, authority, threads, monkeypatch, actor=ALICE, permissions=["agents:read", "agents:write", "memory:read", "memory:write"])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        endpoint = f"/api/agent-instances/{agent.id}/memory/facts"
        added = await client.post(endpoint, json={"content": "Invoices go out\non Friday"})
        assert (added.status_code, added.json()["fact_id"]) == (201, first)
        edited = await client.patch(f"{endpoint}/{second}", json={"content": "Invoices go out\non Friday"})
        assert (edited.status_code, [fact["id"] for fact in edited.json()["facts"]]) == (200, [first])

    monkeypatch.setattr(manager_module, "_get_host_memory_manager", lambda: base)
    runtime = SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: await authority.execution(actor=ALICE, thread_id=chat["thread_id"])})
    _, second = await call("create_fact", "Invoices go out on Monday")
    told = await asyncio.to_thread(memory_update_tool.func, runtime, second, "Invoices go out\non Friday")
    assert json.loads(told) == {"fact_id": first, "status": "updated"}
    _, second = await call("create_fact", "Invoices go out on Monday")

    # Two facts that already hold one text, as an extraction or an older release could leave them.
    document = await asyncio.to_thread(storage.load, "analyst", user_id="alice")
    twin = {**next(fact for fact in document["facts"] if fact["id"] == second), "id": "fact_twin"}
    document["facts"].append(twin)
    await asyncio.to_thread(storage.save, document, "analyst", user_id="alice")
    await call("update_fact", second, category="preference", confidence=0.8)
    await call("update_fact", second, content="Invoices go out on Monday", category="preference", confidence=0.9)
    facts = {fact["id"]: fact for fact in (await call("get_memory"))["facts"]}
    assert (facts[second]["category"], facts[second]["content"], facts[first]["content"]) == ("preference", "Invoices go out on Monday", "Invoices go out\r\non Friday")


@pytest.mark.asyncio
@pytest.mark.parametrize(("holder", "waiter"), [("edit", "create"), ("create", "edit"), ("edit", "edit")])
async def test_synth_memory_writers_of_one_text_cannot_both_store_it(instances, tmp_path, holder, waiter):
    """Both writers are under way; the second writes while the first's transaction is still open."""
    agents, authority, threads, sf, memory = await setup_memory(instances)
    agent = await create(agents)
    base = backend(tmp_path)
    scope = {"agent_name": "analyst", "user_id": "alice"}
    text = "Orders close at noon"
    writers = [base.with_storage(await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True)) for _ in range(2)]
    calls, gates = [], []
    for index, (kind, writer) in enumerate(zip((holder, waiter), writers, strict=True)):
        if kind == "create":
            calls.append((writer.create_fact, (text,), scope))
        else:
            _, fact_id = await asyncio.to_thread(writer.create_fact, f"Draft {index}", **scope)
            calls.append((writer.update_fact, (fact_id,), {"content": text, **scope}))
    for writer in writers:
        storage = writer._updater._storage
        read, go = threading.Event(), threading.Event()

        def gated(*args, _apply=storage._act, _read=read, _go=go, **kwargs):
            if not _read.is_set():
                _read.set()
                assert _go.wait(10)
            return _apply(*args, **kwargs)

        storage._act = gated
        gates.append((read, go))

    admitted, holding, release = memory._admitted, asyncio.Event(), asyncio.Event()

    @asynccontextmanager
    async def held(admitted_scope, *, write, **options):
        async with admitted(admitted_scope, write=write, **options) as value:
            yield value
            if write and admitted_scope is writers[0]._updater._storage.scope and not holding.is_set():
                holding.set()
                await asyncio.wait_for(release.wait(), 10)

    memory._admitted = held
    tasks = [asyncio.create_task(asyncio.to_thread(function, *args, **kwargs)) for function, args, kwargs in calls]
    try:
        for read, _go in gates:
            assert await asyncio.to_thread(read.wait, 10)
        gates[0][1].set()
        await asyncio.wait_for(holding.wait(), 10)
        gates[1][1].set()
        if sf.kw["bind"].dialect.name == "postgresql":
            async with asyncio.timeout(10):
                while True:
                    async with sf() as session:
                        if await session.scalar(sql_text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")):
                            break
                    await asyncio.sleep(0.02)
        else:
            await asyncio.sleep(0.2)
        assert not tasks[1].done()
    finally:
        release.set()
        for _read, go in gates:
            go.set()
    # Both succeed; the second goes to the fact the first has made.
    await asyncio.gather(*tasks)
    facts = (await asyncio.to_thread(writers[0].get_memory, **scope))["facts"]
    assert [fact["content"] for fact in facts].count(text) == 1


@pytest.mark.asyncio
async def test_synth_memory_correction_at_the_cap_keeps_every_unrelated_fact(instances, tmp_path):
    from langchain_core.messages import AIMessage, HumanMessage

    agents, authority, threads, sf, memory = await setup_memory(instances)
    agent = await create(agents)
    base = DeerMem(backend_config={"storage_path": str(tmp_path / "private"), "token_counting": "char", "max_facts": 10})
    manager = base.with_storage(await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True))
    scope = {"agent_name": "analyst", "user_id": "alice"}
    for number in range(10):
        await asyncio.to_thread(manager.create_fact, f"Supplier {number} is paid monthly", confidence=0.9, **scope)
    label = {"scope": "user", "durability": "durable", "authority": "descriptive", "category": "context"}
    answer = {
        "user": {},
        "history": {},
        "newFacts": [{"content": "Supplier 0 is paid weekly", "confidence": 0.95, **label}],
        # The number under which it is shown the first of them.
        "factsToRemove": [{"id": 1, "scope": "user", "reason": "corrected", "replacementFactIndex": 0}],
    }
    manager._updater._llm = SimpleNamespace(invoke=lambda *args, **kwargs: SimpleNamespace(content=json.dumps(answer)))
    answer["factsToRemove"][0]["from"] = [1]
    # The owner typed the items, so only what a person says since then corrects one.
    messages = [HumanMessage(content="Supplier 0 is paid weekly now.", additional_kwargs={"accepted_at": datetime.now(UTC).isoformat()}), AIMessage(content="Noted: weekly from now on.")]
    assert await asyncio.to_thread(manager._updater.update_memory, messages, thread_id="thread", **scope)
    facts = (await asyncio.to_thread(manager.get_memory, **scope))["facts"]
    assert sorted(fact["content"] for fact in facts) == sorted(["Supplier 0 is paid weekly", *(f"Supplier {number} is paid monthly" for number in range(1, 10))])
    async with sf() as session:
        assert not (await session.get(AgentMemoryRow, agent.id)).dropped


@pytest.mark.asyncio
async def test_synth_memory_reads_words_of_every_script(instances, tmp_path, monkeypatch):
    from langchain_core.messages import AIMessage, HumanMessage

    from deerflow.agents.memory.backends.deermem.deermem.core import relevance

    monkeypatch.setattr(relevance, "_jieba_available", False)
    agents, authority, threads, sf, memory = await setup_memory(instances)
    agent = await create(agents)
    base = DeerMem(backend_config={"storage_path": str(tmp_path / "private"), "token_counting": "char", "fact_dedup_enabled": True, "retrieval_relevance_enabled": True})
    manager = base.with_storage(await memory.bind(actor=ALICE, instance_id=agent.id, management_write=True))
    scope = {"agent_name": "analyst", "user_id": "alice"}
    kept = [
        ("Пользователь любит Rust", "Пользователь ненавидит Rust"),
        ("사용자는 Python을 좋아한다", "사용자는 Python을 싫어한다"),
        ("المستخدم يحب Python", "المستخدم يكره Python"),
        ("मुझे लाल पसंद है", "मुझे नीला पसंद है"),
    ]
    repeated = ("Склад закрыт по субботам", "Склад закрыт по субботам.")
    for old in [old for old, _new in kept] + [repeated[0]]:
        await asyncio.to_thread(manager.create_fact, old, confidence=0.9, **scope)
    label = {"scope": "user", "durability": "durable", "authority": "descriptive", "category": "context", "confidence": 0.9}
    answer = {"user": {}, "history": {}, "factsToRemove": [], "newFacts": [{"content": new, **label} for _old, new in [*kept, repeated]]}
    manager._updater._llm = SimpleNamespace(invoke=lambda *args, **kwargs: SimpleNamespace(content=json.dumps(answer)))
    messages = [HumanMessage(content="Here is what changed."), AIMessage(content="I will remember it.")]
    assert await asyncio.to_thread(manager._updater.update_memory, messages, thread_id="thread", **scope)
    contents = [fact["content"] for fact in (await asyncio.to_thread(manager.get_memory, **scope))["facts"]]
    assert sorted(contents) == sorted([text for pair in kept for text in pair] + [repeated[0]])

    # The two differ only by a word in another script, and neither holds the question as it
    # stands. The match is stored with the lower confidence, so only that word can put it first.
    for matching, other, query in (
        ("The depot is in Πάτρα", "The depot is in Βόλος", "Which depot serves Πάτρα?"),
        ("The office is in Казани", "The office is in Твери", "Which office serves Казани?"),
    ):
        await asyncio.to_thread(manager.create_fact, matching, confidence=0.6, **scope)
        await asyncio.to_thread(manager.create_fact, other, confidence=0.9, **scope)
        found = await asyncio.to_thread(manager.search, query, agent_name="analyst", user_id="alice")
        assert found[0]["content"] == matching
