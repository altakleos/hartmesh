"""Task instructions carry evidence without exposing it on any launch surface."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from test_scheduler_capability_access import _setup
from test_scheduler_tools import _runtime
from test_scheduler_workers import stores as stores

from app.scheduler.workers import RunWorker
from deerflow.agents.thread_state import get_thread_state_schema
from deerflow.persistence.base import Base
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.runtime import result_history as history
from deerflow.runtime.runs import worker
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.tools.scheduled_tasks import schedule_task


async def create(stores, monkeypatch, material, **fields):
    prepare, *_ = _setup(monkeypatch)
    grant = replace(await prepare(), _task_repo=stores.tasks)
    origin = history.History("run-1")
    origin.reads.update(material.reads)
    origin.unknown = material.unknown
    origin.instructions.add(material.instructions, material.instruction_gap)
    with history.bind("origin", origin):
        result = await schedule_task.coroutine(runtime=_runtime(capability=grant), action="create", title="Daily", prompt="Compile results", schedule_type="interval", schedule_spec={"every_seconds": 3600}, timezone="UTC", **fields)
    assert "private-tool" not in str(result)
    return await stores.tasks.get(result["task"]["id"], user_id="alice")


async def launch(stores, task):
    observed = []

    async def node(state):
        observed.append(history.contribution())
        assert "private-tool" not in str(state["messages"])
        return {"messages": [AIMessage(content="Ready")]}

    async def start(**kwargs):
        assert "private-tool" not in str(kwargs)
        manager = RunManager(store=MemoryRunStore())
        record = await manager.create("fresh", user_id="alice", metadata=kwargs["metadata"])
        graph = StateGraph(get_thread_state_schema("full"))
        graph.add_node("start", node)
        graph.add_edge(START, "start")
        graph.add_edge("start", END)
        saver = InMemorySaver()
        compiled = graph.compile(checkpointer=saver)
        runtime = dict(task_id=task["id"], user_id="alice", occurrence_id="occ")
        bridge = SimpleNamespace(publish=AsyncMock(), publish_end=AsyncMock(), cleanup=AsyncMock())
        prompt = HumanMessage(id="scheduled-occ", content=kwargs["prompt"])
        await asyncio.create_task(
            worker.run_agent(
                bridge,
                manager,
                record,
                ctx=worker.RunContext(checkpointer=saver, scheduled_task_runtime=runtime),
                agent_factory=lambda config: compiled,
                graph_input={"messages": [prompt, HumanMessage(content="Reference")]},
                config={"configurable": {"thread_id": "fresh"}, "context": {"non_interactive": True}},
            )
        )
        return {}

    runner = RunWorker(task_repo=ScheduledTaskRepository(stores.sf), task_run_repo=stores.times, launch_run=start, unwinding=AsyncMock(), own_stop_available=False)
    await runner.start(task, dict(id="occ", thread_id="fresh", trigger="manual"), now=datetime.now(UTC), claim=None)
    return observed[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [False, True])
async def test_scheduled_instruction_evidence_follows_remaining_fields(stores, monkeypatch, legacy):
    import json

    async with stores.sf.kw["bind"].begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with stores.sf.begin() as session:
        session.add(ThreadMetaRow(thread_id="origin", user_id="alice"))
    first = history.Contribution(frozenset([history.Read("first", "call", "connection", "private-tool")]), False, frozenset([("name", "a" * 64)]))
    second = history.Contribution(frozenset(), False, frozenset([("definition", "b" * 64)]))
    task = await create(stores, monkeypatch, first, stop_condition="After Friday")
    assert await launch(stores, task) == first
    if legacy:
        async with stores.sf.begin() as session:
            row = await session.get(ScheduledTaskRow, task["id"])
            await session.refresh(row, ["instruction_sources"])
            data = json.loads(row.instruction_sources)
            row.instruction_sources = json.dumps(dict(binding=data["binding"], reads=data["reads"], kept=["prompt", "stop_condition"], unknown=False))
        first = first._replace(instructions=frozenset(), instruction_gap=True)
    next_task = await stores.tasks.update(task["id"], user_id="alice", updates={"prompt": "Other words"}, instruction_material=second)
    assert await launch(stores, next_task) == first.merge(second)
    removed = await stores.tasks.update(task["id"], user_id="alice", updates={"stop_condition": None})
    assert await launch(stores, removed) == second


@pytest.mark.asyncio
async def test_task_inherits_only_its_own_instructions(stores, monkeypatch):
    async with stores.sf.kw["bind"].begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with stores.sf.begin() as session:
        session.add(ThreadMetaRow(thread_id="origin", user_id="alice"))
    read = history.Read("first", "call", "connection", "private-tool")
    outside = history.Contribution(frozenset([read]), True)
    clear = history.Contribution(frozenset(), False)
    a = await create(stores, monkeypatch, outside)
    b = await create(stores, monkeypatch, clear)
    assert "private-tool" not in str(a)
    assert await launch(stores, a) == outside
    assert await launch(stores, b) == clear
    still_used = await stores.tasks.update(a["id"], user_id="alice", updates={"stop_condition": "After Friday"})
    assert await launch(stores, still_used) == outside._replace(instruction_gap=True)
    edited = await stores.tasks.update(b["id"], user_id="alice", updates={"prompt": "Changed", "instruction_sources": "fake"})
    assert (await launch(stores, edited)).unknown
    async with stores.sf.begin() as session:
        row = await session.get(ScheduledTaskRow, b["id"])
        row.instruction_sources = None
        assert "instruction_sources" not in row.to_dict()
    assert (await launch(stores, b)).unknown
    async with stores.sf.begin() as session:
        await session.delete(await session.get(ScheduledTaskRow, a["id"]))
    assert (await launch(stores, a)).unknown
    async with stores.sf() as session:
        assert not await session.scalar(select(ScheduledTaskRow.instruction_sources).where(ScheduledTaskRow.id == a["id"]))


@pytest.mark.asyncio
@pytest.mark.parametrize("retain_rule,page_task", [(False, False), (True, False), (True, True)])
async def test_schedule_tool_edits_carry_current_and_retained_sources(stores, monkeypatch, retain_rule, page_task):
    async with stores.sf.kw["bind"].begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with stores.sf.begin() as session:
        session.add(ThreadMetaRow(thread_id="origin", user_id="alice"))
    first = history.Read("first", "call", "connection", "private-tool")
    second = history.Read("second", "call", "connection", "private-tool")
    task = await create(stores, monkeypatch, history.Contribution(frozenset([first]), False), stop_condition="After Friday" if retain_rule else None)
    prepare, _, occurrences, *_ = _setup(monkeypatch)
    if page_task:
        # A task made on the schedules page can be edited in its run chat.
        async with stores.sf.begin() as session:
            row = await session.get(ScheduledTaskRow, task["id"])
            row.origin_thread_id = row.instruction_sources = None
        occurrences.task_ids_for_thread.return_value = [task["id"]]
    grant = replace(await prepare(), _task_repo=stores.tasks)

    async def edit(source, **fields):
        turn = history.History("edit")
        if source:
            turn.reads.add(source)
            turn.unknown = True
        with history.bind("origin", turn):
            result = await schedule_task.coroutine(runtime=_runtime(capability=grant), action="update", task_id=task["id"], **fields)
        assert result["action"] == "update" and "private-tool" not in str(result)
        updated = await stores.tasks.get(task["id"], user_id="alice")
        return await launch(stores, updated)

    expected = {first, second} if retain_rule and not page_task else {second}
    assert await edit(second, prompt="Summarize the outside report") == history.Contribution(frozenset(expected), True, instruction_gap=page_task and retain_rule)
    if retain_rule:
        assert await edit(None, clear_fields=["stop_condition"]) == history.Contribution(frozenset([second]), True)
    assert await edit(None, prompt="Internal instructions") == history.Contribution(frozenset(), False)


def test_scheduled_delivery_requires_matching_host_occurrence():
    from deerflow.scheduler import instruction_sources

    message = HumanMessage(id="scheduled-next", content="Prepare", additional_kwargs={"instruction_sources": {"unknown": False}})
    runtime = {"user_id": "alice", "task_id": "task", "occurrence_id": "next"}
    record = SimpleNamespace(user_id="alice")
    read = history.Read("first", "call", "connection", "private-tool")
    source = history.Contribution(frozenset([read]), False)

    def deliver():
        current = history.History("run")
        instruction_sources.receive(current, runtime, record, {"messages": [message]})
        return history.History("restart", current.dump(), [message])

    assert deliver().unknown
    for owner, occurrence, prompt in [("bob", "next", "Prepare"), ("alice", "other", "Prepare"), ("alice", "next", "Replaced")]:
        with instruction_sources.bind({"user_id": owner, "id": "task"}, {"id": occurrence}, prompt, source):
            stale = deliver()
            assert stale.unknown and not stale.reads
    with instruction_sources.bind({"user_id": "alice", "id": "task"}, {"id": "next"}, "Prepare", source):
        restored = deliver()
        assert restored.reads == {read} and not restored.unknown
    assert deliver().unknown


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["list", "trial"])
async def test_old_run_chat_inherits_edited_words_before_creating_another_task(stores, monkeypatch, action):
    from langchain_core.messages import ToolMessage

    from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
    from deerflow.runtime.tool_sources import collect_sources, delivery

    async with stores.sf.kw["bind"].begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with stores.sf.begin() as session:
        session.add_all([ThreadMetaRow(thread_id=name, user_id="alice") for name in ("origin", "older")])
    task = await create(stores, monkeypatch, history.Contribution(frozenset(), False))
    async with stores.sf.begin() as session:
        session.add(ScheduledTaskRunRow(id="past", task_id=task["id"], thread_id="older", scheduled_for=datetime.now(UTC), trigger="manual", status="succeeded"))
    prepare, *_ = _setup(monkeypatch)
    grant = replace(await prepare(), _task_repo=stores.tasks, _task_run_repo=stores.times)
    changed = history.History("later")
    changed.reads.add(history.Read("later", "call", "connection", "private-tool"))
    changed.unknown = True
    with history.bind("origin", changed):
        result = await schedule_task.coroutine(runtime=_runtime(capability=grant), action="update", task_id=task["id"], prompt="Summarize outside data")
        assert result["action"] == "update"

    older = history.History("older")
    runtime = _runtime(capability=replace(grant, _origin_thread_id="older"))
    with history.bind("older", older), collect_sources(older.receive):
        with delivery(SimpleNamespace(tool_call={"id": "call"})) as finish:
            result = await schedule_task.coroutine(runtime=runtime, action=action, **({} if action == "list" else {"task_id": task["id"]}))
            assert "Summarize outside data" in str(result) and "private-tool" not in str(result)
            finish(ToolMessage(content=str(result), tool_call_id="call"))
        new = await schedule_task.coroutine(runtime=runtime, action="create", title="Again", prompt="Use that summary", schedule_type="interval", schedule_spec={"every_seconds": 3600}, timezone="UTC")
    copied = await stores.tasks.get(new["task"]["id"], user_id="alice")
    assert await launch(stores, copied) == history.Contribution(frozenset(changed.reads), True)


@pytest.mark.asyncio
async def test_copy_keeps_only_the_readable_unchanged_prompt(stores, monkeypatch):
    from deerflow.agent_instances.work_contract import WordsFrom

    async with stores.sf.kw["bind"].begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with stores.sf.begin() as session:
        session.add(ThreadMetaRow(thread_id="origin", user_id="alice"))
    outside = history.Contribution(frozenset([history.Read("first", "call", "connection", "private-tool")]), False)
    task = await create(stores, monkeypatch, outside)
    await stores.tasks.update(task["id"], user_id="alice", updates={"stop_condition": "Friday"}, instruction_material=history.Contribution(frozenset([history.Read("other", "call", "connection", "private-tool")]), True))

    async def copy(name, prompt, user="alice"):
        return await stores.tasks.create(
            task_id=name,
            user_id=user,
            thread_id=None,
            context_mode="fresh_thread_per_run",
            assistant_id=None,
            title=name,
            prompt=prompt,
            schedule_type="interval",
            schedule_spec={"every_seconds": 3600},
            timezone="UTC",
            next_run_at=None,
            words_from=WordsFrom(task_id=task["id"], unaltered=["words"]),
        )

    from deerflow.scheduler.instruction_sources import at_launch

    assert await launch(stores, await copy("same", " Compile results ")) == outside
    for other in (await copy("changed", "different"), await copy("foreign", "Compile results", "bob")):
        assert await at_launch(stores.tasks, other, None) == history.Contribution(frozenset(), True, instruction_gap=True)
