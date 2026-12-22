"""The census counts every run this process held during it as its own, also one that starts or ends meanwhile."""

import asyncio
import functools
from types import SimpleNamespace

import pytest
from _run_output_store_test_support import output_store as output_store
from test_gateway_services import _make_start_run_request
from test_gateway_services import _stub_app_config as _stub_app_config
from test_resident_readiness_refresh import runtime

from app.gateway import services
from app.gateway.routers import service_questions
from app.gateway.routers.thread_runs import RunCreateRequest
from deerflow.config.run_ownership_config import RunOwnershipConfig
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.runs.schemas import RunStatus, ThreadOperationKind
from deerflow.runtime.runs.store.memory import MemoryRunStore

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("_stub_app_config")]
OWNERSHIP = RunOwnershipConfig(heartbeat_enabled=True)


def gateway(store, monkeypatch, *, agent=None):
    """One census host and one run manager over one store; the agent ends when ``finish`` is set."""
    host, app = runtime(monkeypatch)
    manager = RunManager(store, run_ownership_config=OWNERSHIP)
    host.registry.run_manager = manager
    app.state.run_store = store
    finish = asyncio.Event()

    async def run(*_args, **_kwargs):
        await finish.wait()

    monkeypatch.setattr(services, "run_agent", agent or run)
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *_args, **_kwargs: object())
    return SimpleNamespace(host=host, manager=manager, store=store, finish=finish, request=_make_start_run_request(manager))


def start(world, thread="chat", **options):
    body = RunCreateRequest(assistant_id="lead_agent", input={"messages": [{"role": "user", "content": "hi"}]})
    return services.start_run(body, thread, world.request, **options)


def after(monkeypatch, owner, name, action):
    """Run *action* each time the named method has done its work and before its caller knows."""
    original = getattr(owner, name)

    @functools.wraps(original)
    async def call(*args, **kwargs):
        result = await original(*args, **kwargs)
        await action()
        return result

    monkeypatch.setattr(owner, name, call)


def assert_own(world):
    assert world.host.foreign_run_blocks == frozenset()
    assert world.host.workspace_qualified and not world.host.accounting_retry


def assert_no_start_left(manager):
    assert not manager._starting and not manager._held_watches


async def end(world, *records):
    world.finish.set()
    await asyncio.gather(*(record.task for record in records if record is not None and record.task is not None), return_exceptions=True)


@pytest.mark.parametrize("part", ["row-only", "record-without-task"])
async def test_a_census_inside_a_start_counts_the_run_as_own_and_live(output_store, monkeypatch, part):
    world = gateway(output_store.repository, monkeypatch)
    seen = []

    async def census():
        seen.append([row["run_id"] for row in await world.host.inventory_runs()])
        assert len(world.manager._runs) == (part == "record-without-task")
        assert all(record.task is None for record in world.manager._runs.values())

    if part == "row-only":
        after(monkeypatch, world.store, "create_thread_operation_atomic", census)
    else:
        after(monkeypatch, world.manager, "create_or_reject", census)
    record = await start(world)
    try:
        assert seen == [[record.run_id]]
        assert_own(world)
        assert_no_start_left(world.manager)
        await world.host.inventory_runs()
        assert_own(world)
    finally:
        await end(world, record)


@pytest.mark.parametrize("outcome", ["attached", "assembled", "completed", "finished", "failed", "cancelled"])
async def test_a_start_that_ends_between_the_two_readings_is_not_foreign(output_store, monkeypatch, outcome):
    world = gateway(output_store.repository, monkeypatch)
    committed, proceed = asyncio.Event(), asyncio.Event()
    list_inflight = world.store.list_inflight

    async def pause():
        committed.set()
        await proceed.wait()
        if outcome == "failed":
            raise RuntimeError("store connection lost")

    after(monkeypatch, world.store, "create_thread_operation_atomic", pause)
    starting = asyncio.create_task(start(world))
    await asyncio.wait_for(committed.wait(), 10)

    async def read_then_let_the_start_end():
        rows = await list_inflight()
        assert len(rows) == 1
        if outcome == "cancelled":
            starting.cancel()
        proceed.set()
        await asyncio.wait({starting}, timeout=10)
        assert starting.done()
        if outcome in ("assembled", "completed"):
            run_id = starting.result().run_id
            await world.manager.record_assembly_evidence(run_id, {"run_id": run_id, "thread_id": "chat", "version": 1})
            if outcome == "completed":
                await world.manager.set_status(run_id, RunStatus.success)
        elif outcome == "finished":
            await end(world, starting.result())
        return rows

    monkeypatch.setattr(world.store, "list_inflight", read_then_let_the_start_end)
    await world.host.inventory_runs()
    assert_own(world)
    assert_no_start_left(world.manager)

    # Only a live task keeps the row this process's own from here on.
    monkeypatch.setattr(world.store, "list_inflight", list_inflight)
    rows = await world.host.inventory_runs()
    assert len(rows) == (outcome != "completed")
    assert world.host.foreign_run_blocks == (frozenset() if outcome in ("attached", "assembled", "completed") else {rows[0]["run_id"]})
    await end(world, None if starting.cancelled() or starting.exception() else starting.result())


@pytest.mark.parametrize("ending", ["record-removed", "task-done"])
async def test_a_held_run_that_ends_between_the_two_readings_is_not_foreign(output_store, monkeypatch, ending):
    world = gateway(output_store.repository, monkeypatch)
    record = await start(world)
    list_inflight = world.store.list_inflight

    async def read_then_end():
        rows = await list_inflight()
        assert [row["run_id"] for row in rows] == [record.run_id]
        await end(world, record)
        if ending == "record-removed":
            await world.manager.cleanup(record.run_id, delay=0)
        assert (record.run_id in world.manager._runs) == (ending == "task-done") and record.task.done()
        return rows

    monkeypatch.setattr(world.store, "list_inflight", read_then_end)
    assert len(await world.host.inventory_runs()) == 1
    assert_own(world)

    # Its row is still pending. It was dead before the next watch opened, so that census finds it.
    monkeypatch.setattr(world.store, "list_inflight", list_inflight)
    await world.host.inventory_runs()
    assert world.host.foreign_run_blocks == {record.run_id}
    assert not world.host.workspace_qualified and world.host.accounting_retry


async def test_a_reservation_released_between_the_two_readings_is_not_foreign(output_store, monkeypatch):
    world = gateway(output_store.repository, monkeypatch)
    reserved, release = asyncio.Event(), asyncio.Event()

    async def reserve():
        async with world.manager.reserve_thread_operation("chat", kind=ThreadOperationKind.checkpoint_write, user_id="u"):
            reserved.set()
            await release.wait()

    holder = asyncio.create_task(reserve())
    await asyncio.wait_for(reserved.wait(), 10)

    async def finish():
        release.set()
        await holder

    after(monkeypatch, world.store, "list_inflight", finish)
    assert len(await world.host.inventory_runs()) == 1
    assert_own(world)


async def test_a_run_that_ends_while_its_evidence_is_reread_is_not_foreign(output_store, monkeypatch):
    world = gateway(output_store.repository, monkeypatch)
    record = await start(world)
    evidence = {"run_id": record.run_id, "thread_id": "chat", "version": 1}

    async def publish():
        await world.manager.record_assembly_evidence(record.run_id, evidence)

    async def complete():
        await world.manager.set_status(record.run_id, RunStatus.success)
        await end(world, record)

    after(monkeypatch, world.store, "list_inflight", publish)
    after(monkeypatch, world.manager, "read_published_snapshot", complete)
    await world.host.inventory_runs()
    assert record.task.done()
    assert_own(world)


@pytest.mark.parametrize("delay", [0, 1, 4, 12, 40])
async def test_no_order_of_start_and_census_makes_the_run_foreign(monkeypatch, delay):
    """The census begins at every loop turn of an admission and compares *delay* turns after its reading."""
    foreign, inside, turn, begun_late = [], 0, 0, False
    while not begun_late:
        world = gateway(MemoryRunStore(), monkeypatch)
        list_inflight = world.store.list_inflight

        async def read_late(list_inflight=list_inflight):
            rows = await list_inflight()
            for _ in range(delay):
                await asyncio.sleep(0)
            return rows

        admitting = asyncio.Event()
        create = world.manager.create_or_reject

        def begin(*args, admitting=admitting, create=create, **kwargs):
            admitting.set()
            return create(*args, **kwargs)

        world.store.list_inflight = read_late
        world.manager.create_or_reject = begin
        starting = asyncio.create_task(start(world, f"chat-{turn}"))
        await asyncio.wait_for(admitting.wait(), 10)
        for _ in range(turn):
            await asyncio.sleep(0)
        begun_late = starting.done()
        rows = await world.host.inventory_runs()
        inside += bool(rows) and not begun_late
        if world.host.foreign_run_blocks:
            foreign.append(turn)
        await end(world, await starting)
        assert_no_start_left(world.manager)
        turn += 1
    assert inside, "no census fell inside a start"
    assert foreign == []


async def test_only_this_process_and_only_its_starting_runs_are_excused(output_store, monkeypatch):
    world = gateway(output_store.repository, monkeypatch)
    other = RunManager(world.store, run_ownership_config=OWNERSHIP)
    theirs = await other.create_or_reject("their-chat", "lead_agent", user_id="u")
    leftover = await other.create_or_reject("old-chat", "lead_agent", user_id="u")
    await world.store.put("nobody-starts-it", thread_id="dead-chat", status="pending", owner_worker_id=world.manager.worker_id, user_id="u", created_at=leftover.created_at)
    expected = {theirs.run_id, leftover.run_id, "nobody-starts-it"}
    during = []

    async def census():
        await world.host.inventory_runs()
        during.append(world.host.foreign_run_blocks)

    after(monkeypatch, world.manager, "create_or_reject", census)
    record = await start(world)
    try:
        assert during == [expected]
        # Knowing the id is not enough: the row must carry this process's name.
        async with world.manager.starting(theirs.run_id):
            await world.host.inventory_runs()
        assert world.host.foreign_run_blocks == expected
        assert not world.host.workspace_qualified
    finally:
        await end(world, record)


@pytest.mark.parametrize("field,value", [("thread_id", "other"), ("user_id", "other"), ("ownership_lost", True), ("metadata", {"other": 1})])
async def test_a_starting_run_still_has_to_match_its_row(output_store, monkeypatch, field, value):
    world = gateway(output_store.repository, monkeypatch)
    record = await world.manager.create_or_reject("chat", "lead_agent", user_id="u")
    setattr(record, field, value)
    async with world.manager.starting(record.run_id):
        await world.host.inventory_runs()
    assert world.host.foreign_run_blocks == {record.run_id}


@pytest.mark.parametrize("ending", ["refused", "failed", "cancelled", "reused"])
async def test_a_start_that_makes_no_run_leaves_nothing_behind(output_store, monkeypatch, ending):
    world = gateway(output_store.repository, monkeypatch)
    first = await start(world, idempotency_key="key")
    reached = asyncio.Event()

    async def create(*_args, **_kwargs):
        reached.set()
        if ending == "failed":
            raise OSError("no database")
        await asyncio.Event().wait()

    if ending in ("failed", "cancelled"):
        monkeypatch.setattr(world.manager, "create_or_reject", create)
    try:
        if ending == "reused":
            assert (await start(world, idempotency_key="key")).run_id == first.run_id
        elif ending == "cancelled":
            starting = asyncio.create_task(start(world, "other-chat"))
            await asyncio.wait_for(reached.wait(), 10)
            assert len(world.manager._starting) == 1
            starting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await starting
        else:
            with pytest.raises(services.BusyThreadConflict if ending == "refused" else OSError):
                await start(world)
        assert_no_start_left(world.manager)
        await world.host.inventory_runs()
        assert_own(world)
    finally:
        await end(world, first)


async def test_a_thread_operation_being_reserved_is_own_too(output_store, monkeypatch):
    world = gateway(output_store.repository, monkeypatch)
    seen = []

    async def census():
        seen.extend(await world.host.inventory_runs())

    after(monkeypatch, world.store, "create_thread_operation_atomic", census)
    async with world.manager.reserve_thread_operation("chat", kind=ThreadOperationKind.checkpoint_write, user_id="u") as reservation:
        assert [row["run_id"] for row in seen] == [reservation.run_id]
        assert_own(world)
        assert_no_start_left(world.manager)


async def test_cancelling_a_start_while_questions_close_leaves_no_run_without_a_task(output_store, monkeypatch):
    agent_ran = asyncio.Event()

    async def agent(*_args, **_kwargs):
        agent_ran.set()

    world = gateway(output_store.repository, monkeypatch, agent=agent)
    closing, closed = asyncio.Event(), asyncio.Event()

    async def close(*_args):
        closing.set()
        await closed.wait()

    monkeypatch.setattr(service_questions, "close_when_written_past", close)
    starting = asyncio.create_task(start(world))
    await asyncio.wait_for(closing.wait(), 10)
    starting.cancel()
    await asyncio.gather(starting, return_exceptions=True)
    rows = await world.store.list_inflight()
    records = [world.manager._runs[row["run_id"]] for row in rows]
    assert [record.task is not None for record in records] == [True]
    assert not agent_ran.is_set(), "the run could have asked something new before the old questions were closed"
    closed.set()
    await asyncio.wait_for(records[0].task, 10)
    assert agent_ran.is_set()


async def test_a_run_that_publishes_evidence_while_another_is_reread_is_not_foreign(output_store, monkeypatch):
    world = gateway(output_store.repository, monkeypatch)
    first, second = await start(world, "first"), await start(world, "second")

    def publish(record):
        return lambda: world.manager.record_assembly_evidence(record.run_id, {"run_id": record.run_id, "thread_id": record.thread_id, "version": 1})

    # Both rows are read without evidence; the first is compared once before the second is reread.
    after(monkeypatch, world.store, "list_inflight", publish(second))
    after(monkeypatch, world.manager, "read_published_snapshot", publish(first))
    rows = await world.host.inventory_runs()
    try:
        assert [row["run_id"] for row in rows] == [first.run_id, second.run_id]
        assert first.metadata != rows[0]["metadata"] and second.metadata == rows[1]["metadata"]
        assert_own(world)
    finally:
        await end(world, first, second)


async def test_a_sandbox_is_admitted_after_a_census_inside_a_start(output_store, monkeypatch):
    world = gateway(output_store.repository, monkeypatch)
    world.host.admission.open(world.host.provider)
    admitted = []

    async def census():
        await world.host.inventory_runs()
        world.host.admission.require(world.host.provider)
        admitted.append(True)

    after(monkeypatch, world.store, "create_thread_operation_atomic", census)
    after(monkeypatch, world.manager, "create_or_reject", census)
    record = await start(world)
    await end(world, record)
    assert admitted == [True, True]


async def test_a_reused_key_closes_no_questions(output_store, monkeypatch):
    world = gateway(output_store.repository, monkeypatch)
    closed = []

    async def close(_request, thread_id, _message):
        closed.append(thread_id)

    monkeypatch.setattr(service_questions, "close_when_written_past", close)
    world.finish.set()
    first = await start(world, idempotency_key="key")
    await asyncio.wait_for(first.task, 10)
    assert closed == ["chat"]
    again = await start(world, idempotency_key="key")
    await asyncio.wait_for(again.task, 10)
    assert again.run_id == first.run_id and closed == ["chat"]


async def test_a_run_goes_on_when_its_senders_questions_cannot_be_closed(output_store, monkeypatch):
    agent_ran = asyncio.Event()

    async def agent(*_args, **_kwargs):
        agent_ran.set()

    async def close(*_args):
        raise OSError("no database")

    world = gateway(output_store.repository, monkeypatch, agent=agent)
    monkeypatch.setattr(service_questions, "close_when_written_past", close)
    record = await start(world)
    await asyncio.wait_for(record.task, 10)
    assert agent_ran.is_set()
