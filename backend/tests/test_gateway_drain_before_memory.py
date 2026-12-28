"""At a stop the runs are drained before memory is saved, and storage closes after both.

The runtime is the product's own over stand-ins for its stores, so its drain, its
limit and the order of its exit are the real ones.
"""

import asyncio
import json
import threading
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from _storage_spaces_test_support import ALICE, operation
from deerflow_extension_api import SystemOperationKind
from fastapi import FastAPI
from langchain_core.messages import AIMessage, HumanMessage
from test_agent_instance_memory import backend, setup_memory
from test_agent_instances import create
from test_agent_instances import instances as instances

from app.gateway import app as gateway
from app.gateway import deps
from deerflow.agent_instances.memory import InstanceMemory, instance_memory_service
from deerflow.agents.memory.manager import LangfuseMemoryCallbacks
from deerflow.extensions.notify import observe_system_model_call
from deerflow.extensions.registry import ExtensionRegistry
from deerflow.runtime import RunManager, RunStatus
from deerflow.runtime.runs.capture_io import CaptureIOCleanupError
from deerflow.runtime.runs.manager import GATEWAY_STOP_REASON

pytestmark = pytest.mark.asyncio


class _Observer:
    def __init__(self):
        self.told = []

    async def on_system_model_call(self, app_store, task_store, kind, request, result):
        self.told.append((kind, type(result.error)))


class _Stop:
    """One stop of the runtime: what happened in it, and what it works with."""

    def __init__(self, monkeypatch):
        self.events, self.observer = [], _Observer()
        self.memory = MagicMock()
        self.memory.shutdown_flush.side_effect = lambda _timeout: self.events.append("personal memory flushed") or True
        self.settings = SimpleNamespace(memory=SimpleNamespace(enabled=True, shutdown_flush_timeout_seconds=5.0))
        self.app = FastAPI()
        registry = ExtensionRegistry()
        with registry.attributed_to("example:install"):
            registry.system_model_observer(self.observer)
        self.app.state.extensions = registry.build()
        self.config = SimpleNamespace(database=SimpleNamespace(backend="memory", checkpoint_channel_mode="full", checkpoint_delta=SimpleNamespace(snapshot_frequency=10)), run_events=None)

        @asynccontextmanager
        async def stand_in(_config):
            yield MagicMock()

        async def closed(*_args):
            self.events.append("storage closed")

        for target, value in {
            "deerflow.runtime.checkpointer.async_provider.make_checkpointer": stand_in,
            "deerflow.runtime.make_stream_bridge": stand_in,
            "deerflow.runtime.make_store": stand_in,
            "deerflow.persistence.engine.init_engine_from_config": AsyncMock(),
            "deerflow.persistence.engine.close_engine": AsyncMock(),
            "deerflow.persistence.engine.get_session_factory": lambda: None,
            "deerflow.runtime.events.store.make_run_event_store": lambda _config: object(),
            "deerflow.persistence.thread_meta.make_thread_store": lambda *_: object(),
            "app.gateway.chat_storage.close_chat_storage_host": closed,
            "app.gateway.app.get_app_config": lambda: self.settings,
            "deerflow.agents.memory.get_memory_manager": lambda: self.memory,
        }.items():
            monkeypatch.setattr(target, value)

    @asynccontextmanager
    async def running(self):
        """The body is the Gateway at work; what follows it is the lifespan's order of a stop."""
        async with deps.langgraph_runtime(self.app, self.config) as drain_runs:
            yield self.app.state.run_manager
            await gateway._shutdown_runs_and_memory(self.app, drain_runs=drain_runs, retrieval_warm_finished=True)
            self.events.append("memory saved")

    async def run(self, work, *, status=RunStatus.running):
        """A run of the Gateway that does *work*; one with an end already is waited for, not cancelled."""
        runs = self.app.state.run_manager
        record = await runs.create("chat")
        await runs.set_status(record.run_id, status)
        record.task = asyncio.create_task(work())
        await asyncio.sleep(0)
        return record


@pytest.fixture
def stop(monkeypatch):
    return _Stop(monkeypatch)


async def test_a_synths_memory_update_of_a_finishing_run_is_stored(stop, instances, tmp_path):
    """The run is also what creates the service that keeps the synths' memory."""
    agents, authority, _threads, _sf, _unused = await setup_memory(instances)
    agent = await create(agents)
    chat = await authority.create(actor=ALICE, instance_id=agent.id, creation_id=operation())
    execution = await authority.execution(actor=ALICE, thread_id=chat["thread_id"])
    fact = {"content": "The labels are blue", "category": "context", "confidence": 0.9, "scope": "user", "durability": "durable", "authority": "descriptive"}
    base = backend(tmp_path)
    base._llm = SimpleNamespace(invoke=lambda *_args, **_kwargs: SimpleNamespace(content=json.dumps({"user": {}, "history": {}, "factsToRemove": [], "newFacts": [fact]})))
    stop.app.state.agent_instances = agents
    assert getattr(agents, "memory_service", None) is None

    async def finish():
        while stop.app.state.agent_runs_host.active:
            await asyncio.sleep(0.01)
        scoped = await asyncio.to_thread(instance_memory_service(agents).manager, execution, base)
        await scoped.aadd(chat["thread_id"], [HumanMessage(content="Remember that the labels are blue."), AIMessage(content="I will.")], agent_name="analyst", user_id="alice")
        instance_memory_service(agents).finish(execution)

    async with stop.running():
        record = await stop.run(finish, status=RunStatus.success)
    assert record.task.exception() is None
    fresh = backend(tmp_path).with_storage(await InstanceMemory(agents).bind(actor=ALICE, instance_id=agent.id))
    document = await asyncio.to_thread(fresh.get_memory, agent_name="analyst", user_id="alice")
    assert [stored["content"] for stored in document["facts"]] == [fact["content"]]


def _synths_memory(stop):
    service = MagicMock()
    service.shutdown_flush.side_effect = lambda _timeout: stop.events.append("synths' memory flushed") or True
    stop.app.state.agent_instances = SimpleNamespace(memory_service=service)


@pytest.mark.parametrize("waits", ["an admitted launch", "a run"])
async def test_memory_is_saved_when_the_limit_has_passed_and_storage_waits(stop, monkeypatch, caplog, waits):
    monkeypatch.setattr(deps, "_RUN_DRAIN_TIMEOUT_SECONDS", 0.2)
    _synths_memory(stop)
    release, begun = asyncio.Event(), []

    async def still_waiting():
        await release.wait()
        stop.events.append("the rest of the drain ended")

    async def stopping():
        async with stop.running():
            if waits == "a run":
                # A drain whose own limit does not hold, as while captured operations are cleaned up.
                monkeypatch.setattr(stop.app.state.run_manager, "shutdown", lambda *, timeout: still_waiting())
            else:
                stop.app.state.resident_runtime = SimpleNamespace(seal=lambda: None, drain_admissions=still_waiting, close=AsyncMock())
            begun.append(time.monotonic())

    closing = asyncio.create_task(stopping())
    try:
        async with asyncio.timeout(5):
            while "memory saved" not in stop.events:
                await asyncio.sleep(0.01)
        assert 0.19 < time.monotonic() - begun[0] < 2
        await asyncio.sleep(0.05)
        saved = ["synths' memory flushed", "personal memory flushed", "memory saved"]
        assert stop.events == saved and not closing.done()
        assert "The drain of runs is not over after 0.2s; memory is saved now, and storage closes once it is" in caplog.messages
        release.set()
        await asyncio.wait_for(closing, 5)
        assert stop.events[:4] == [*saved, "the rest of the drain ended"] and "storage closed" in stop.events[4:]
    finally:
        release.set()
        await asyncio.gather(closing, return_exceptions=True)


@pytest.mark.parametrize(
    "error, line",
    [
        (CaptureIOCleanupError, "Failed to drain in-flight runs before memory shutdown (CaptureIOCleanupError)"),
        (asyncio.CancelledError, "The drain of runs was cut off; memory is saved now"),
    ],
)
async def test_memory_is_saved_when_the_drain_fails_and_the_stop_still_reports_it(stop, monkeypatch, caplog, error, line):
    _synths_memory(stop)
    said_before_the_flush = []

    def flush(_timeout):
        said_before_the_flush.extend(caplog.messages)
        stop.events.append("synths' memory flushed")
        return True

    stop.app.state.agent_instances.memory_service.shutdown_flush.side_effect = flush
    with pytest.raises(error):
        async with stop.running() as runs:
            monkeypatch.setattr(runs, "shutdown", AsyncMock(side_effect=error()))
    assert line in said_before_the_flush
    assert stop.events[:3] == ["synths' memory flushed", "personal memory flushed", "memory saved"]
    assert "storage closed" in stop.events[3:]
    runs.shutdown.assert_awaited_once()


async def test_extensions_hear_of_a_call_the_drain_cancels_and_of_none_the_flush_makes(stop):
    extensions = stop.app.state.extensions
    callbacks = LangfuseMemoryCallbacks(extensions=extensions)
    flushed = threading.Event()

    def flush(_timeout):
        callbacks.on_memory_llm_result({}, prompt="learn", response="learned", error=None, duration_ms=1.0, model_name="example")
        flushed.set()
        return True

    stop.memory.shutdown_flush.side_effect = flush

    async def give_a_title():
        await observe_system_model_call(extensions, SystemOperationKind.TITLE, messages="name it", model_name="example", invoke_config={}, invoke=asyncio.Event().wait)

    async with stop.running():
        record = await stop.run(give_a_title)
    assert flushed.is_set() and record.task.cancelled() and record.stop_reason == GATEWAY_STOP_REASON
    assert stop.observer.told == [(SystemOperationKind.TITLE, asyncio.CancelledError)]


async def test_a_run_admitted_while_memory_is_saved_ends_before_storage_closes(stop):
    """Nothing known starts one that late; the exit looks once more all the same."""
    loop, late = asyncio.get_running_loop(), []

    async def work():
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0.05)
            stop.events.append("the late run ended")

    def flush(_timeout):
        late.append(asyncio.run_coroutine_threadsafe(stop.run(work), loop).result(5))
        return True

    stop.memory.shutdown_flush.side_effect = flush
    async with stop.running():
        pass
    assert late[0].status is RunStatus.interrupted
    assert stop.events.index("the late run ended") < stop.events.index("storage closed")


async def test_a_late_run_gets_only_what_the_drain_left_of_the_grace(stop, monkeypatch):
    loop, passed, given = asyncio.get_running_loop(), [0.0], []
    clock = loop.time
    monkeypatch.setattr(loop, "time", lambda: clock() + passed[0])

    async def finish_after_three_seconds():
        while stop.app.state.agent_runs_host.active:
            await asyncio.sleep(0.01)
        passed[0] += 3

    def flush_for_four_seconds(_timeout):
        passed[0] += 4
        return True

    stop.memory.shutdown_flush.side_effect = flush_for_four_seconds
    async with stop.running() as runs:
        await stop.run(finish_after_three_seconds, status=RunStatus.success)
        look = runs.drain_late_admitted_tasks

        async def recorded(*, deadline, **options):
            given.append(deadline - loop.time())
            await look(deadline=deadline, **options)

        monkeypatch.setattr(runs, "drain_late_admitted_tasks", recorded)
    assert deps._RUN_DRAIN_TIMEOUT_SECONDS == 5
    assert len(given) == 1 and 0 < given[0] <= 2


async def test_a_run_the_drain_failed_to_cancel_is_cancelled_by_the_second_look(stop, monkeypatch):
    async def work():
        try:
            await asyncio.Event().wait()
        finally:
            stop.events.append("the run ended")

    async with stop.running() as runs:
        record = await stop.run(work)
        read = runs._shutdown_winners
        monkeypatch.setattr(runs, "_shutdown_winners", AsyncMock(side_effect=[RuntimeError("the store is gone"), await read([], 0)]))
    assert record.task.cancelled()
    assert stop.events.index("memory saved") < stop.events.index("the run ended") < stop.events.index("storage closed")


async def test_a_run_that_outlives_the_grace_is_reported_once(stop, monkeypatch, caplog):
    monkeypatch.setattr(deps, "_RUN_DRAIN_TIMEOUT_SECONDS", 0.1)
    release = asyncio.Event()

    async def work():
        while not release.is_set():
            try:
                await release.wait()
            except asyncio.CancelledError:
                pass

    try:
        async with stop.running():
            record = await stop.run(work)
        assert not record.task.done()
        assert [line for line in caplog.messages if "Run drain exceeded" in line] == ["Run drain exceeded 0.1s on shutdown; 1 run task(s) still active and may race checkpointer teardown"]
    finally:
        release.set()
        await record.task


async def test_a_run_of_another_process_is_left_alone(stop, monkeypatch):
    """This Gateway knows such a run from the shared store, and has no task of it."""
    async with stop.running() as runs:
        record = await runs.create("chat")
        await runs.set_status(record.run_id, RunStatus.running)
        record.owner_worker_id = "another"
        persist = AsyncMock()
        monkeypatch.setattr(runs, "_persist_status", persist)
    assert record.status is RunStatus.running and not record.abort_event.is_set()
    persist.assert_not_awaited()
    assert "memory saved" in stop.events


async def test_the_runs_are_drained_once(stop, monkeypatch):
    begun = asyncio.Event()

    async def work():
        begun.set()
        await asyncio.Event().wait()

    async with deps.langgraph_runtime(stop.app, stop.config) as drain_runs:
        runs = stop.app.state.run_manager
        shutdown = AsyncMock(wraps=runs.shutdown)
        monkeypatch.setattr(runs, "shutdown", shutdown)
        record = await stop.run(work)
        await asyncio.wait_for(begun.wait(), 2)
        assert stop.app.state.agent_runs_host.active is True
        await drain_runs()
        assert stop.app.state.agent_runs_host.active is False
        assert record.task.cancelled() and record.status is RunStatus.interrupted
        await drain_runs()
        assert "storage closed" not in stop.events
    shutdown.assert_awaited_once()
    assert "storage closed" in stop.events


async def test_a_gateway_that_stops_before_it_was_ready_drains_as_it_leaves(stop, monkeypatch):
    drained = AsyncMock()
    monkeypatch.setattr(RunManager, "shutdown", drained)
    with pytest.raises(RuntimeError, match="not ready"):
        async with stop.running():
            raise RuntimeError("not ready")
    drained.assert_awaited_once()
    assert "memory saved" not in stop.events and "storage closed" in stop.events
