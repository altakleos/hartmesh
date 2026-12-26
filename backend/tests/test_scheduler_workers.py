"""The scheduler gives each kind of task to its worker, and leaves other kinds alone.

``courier`` is an invented second kind. Its worker can be busy, refuse to
start with an unknown error, or start; it shares the queue and the places with
the runs, and nothing written for runs may touch its times.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import pytest
import pytest_asyncio
from sqlalchemy import event, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from app.scheduler import ScheduledTaskService
from app.scheduler.workers import Wait
from deerflow.persistence.base import Base
from deerflow.persistence.run.model import RunChangeClockRow, RunRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow
from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_task_runs.retirement import EXECUTION_RETIREMENT_PENDING
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

COURIER = "courier"
RUN = "fresh_thread_per_run"
TABLES = [ScheduledTaskRow.__table__, ScheduledTaskDetailsRow.__table__, ScheduledTaskRunRow.__table__, RunRow.__table__, RunChangeClockRow.__table__, Base.metadata.tables["users"]]


def _asyncpg_url(url: str) -> str:
    parts = urlsplit(url)
    scheme = "postgresql+asyncpg" if parts.scheme in {"postgres", "postgresql"} else parts.scheme
    query = urlencode([(key, value) for key, value in parse_qsl(parts.query) if key not in {"sslmode", "channel_binding"}])
    return urlunsplit(parts._replace(scheme=scheme, query=query))


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def stores(request, tmp_path):
    schema = admin = None
    if request.param == "sqlite":
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'scheduler.db'}")

        @event.listens_for(engine.sync_engine, "connect")
        def configure(connection, _record):
            for pragma in ("journal_mode=WAL", "synchronous=OFF", "busy_timeout=10000"):
                connection.execute(f"PRAGMA {pragma}")
    else:
        uri = os.environ.get("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("TEST_POSTGRES_URI is not set")
        schema = f"scheduler_workers_{uuid.uuid4().hex}"
        admin = create_async_engine(_asyncpg_url(uri))
        async with admin.begin() as connection:
            await connection.execute(CreateSchema(schema))
        engine = create_async_engine(_asyncpg_url(uri), connect_args={"server_settings": {"search_path": schema}})
    try:
        async with engine.begin() as connection:
            await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=TABLES))
        sf = async_sessionmaker(engine, expire_on_commit=False)
        yield SimpleNamespace(sf=sf, tasks=ScheduledTaskRepository(sf), times=ScheduledTaskRunRepository(sf))
    finally:
        await engine.dispose()
        if admin is not None:
            async with admin.begin() as connection:
                await connection.execute(DropSchema(schema, cascade=True, if_exists=True))
            await admin.dispose()


class CourierWorker:
    kinds = frozenset({COURIER})

    def __init__(self, *, ready: bool = True, answer: Exception | None = None, max_run_seconds: int | None = None) -> None:
        self.ready = ready
        self.answer = answer
        self.max_run_seconds = max_run_seconds
        self.started: list[str] = []
        self.stopped: list[str] = []
        self.recovered: list[bool] = []
        self.has_ended: bool | None = False
        self.recovery_error: Exception | None = None

    async def preflight(self) -> None:
        if not self.ready:
            raise Wait("depot-closed")

    async def start(self, task, occurrence, *, now, claim):
        self.started.append(occurrence["id"])
        if self.answer is not None:
            raise self.answer
        return {"run_id": f"trip-{occurrence['id']}", "thread_id": occurrence["thread_id"]}

    async def stop(self, run_id: str) -> None:
        self.stopped.append(run_id)

    async def ended(self, run_id: str) -> bool | None:
        return self.has_ended

    async def recover(self, *, now, starting: bool = False) -> None:
        self.recovered.append(starting)
        if self.recovery_error is not None:
            raise self.recovery_error


def _scheduler(stores, *workers, **options):
    launched: list[str] = []

    async def launch(**kwargs):
        launched.append(kwargs["metadata"]["scheduled_task_run_id"])
        return {"run_id": f"run-{uuid.uuid4().hex}", "thread_id": kwargs["thread_id"]}

    options = {"max_concurrent_runs": 1, "launch_run": launch, **options}
    service = ScheduledTaskService(task_repo=stores.tasks, task_run_repo=stores.times, poll_interval_seconds=60, lease_seconds=120, workers=workers, **options)
    return service, launched


async def _task(stores, task_id: str, kind: str, *, user_id: str = "owner", next_run_at: datetime | None = None, schedule_type: str = "interval") -> None:
    now = datetime.now(UTC)
    await stores.tasks.create(
        task_id=task_id,
        user_id=user_id,
        thread_id=None,
        context_mode=kind,
        assistant_id="lead_agent",
        title=task_id,
        prompt="Deliver it.",
        schedule_type=schedule_type,
        schedule_spec={"every_seconds": 3600} if schedule_type == "interval" else {"run_at": now.isoformat()},
        timezone="UTC",
        next_run_at=next_run_at or now + timedelta(hours=1),
    )


async def _time(stores, name: str, kind: str, *, status: str = "queued", age: int = 0, schedule_type: str = "interval", **values) -> None:
    """A task and one occurrence of it, both called ``name``, admitted ``age`` seconds ago."""
    now = datetime.now(UTC)
    await _task(stores, name, kind, user_id=f"owner-of-{name}", schedule_type=schedule_type)
    await stores.times.create(run_record_id=name, task_id=name, thread_id=f"thread-{name}", scheduled_for=now, trigger="scheduled", status="queued")
    async with stores.sf() as session:
        await session.execute(update(ScheduledTaskRunRow).where(ScheduledTaskRunRow.id == name).values(status=status, created_at=now - timedelta(seconds=age), **values))
        await session.commit()


async def _state(stores, name: str) -> tuple[dict, dict]:
    """Every stored value of the task and its occurrence."""
    async with stores.sf() as session:
        task, row = await session.get(ScheduledTaskRow, name), await session.get(ScheduledTaskRunRow, name)
        return task.to_dict(), row.to_dict()


async def _forget_task(stores, name: str) -> None:
    async with stores.sf() as session:
        await session.delete(await session.get(ScheduledTaskRow, name))
        await session.commit()


# ── Start, wait or fail ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_worker_starts_the_times_of_its_kind(stores) -> None:
    await _time(stores, "parcel", COURIER)
    courier = CourierWorker()
    service, launched = _scheduler(stores, courier)

    await service.run_once(now=datetime.now(UTC))

    task, row = await _state(stores, "parcel")
    assert (courier.started, launched) == (["parcel"], [])
    assert (row["status"], row["run_id"], task["last_run_id"]) == ("running", "trip-parcel", "trip-parcel")


@pytest.mark.asyncio
async def test_a_due_task_of_a_second_kind_reaches_its_worker(stores) -> None:
    now = datetime.now(UTC)
    await _task(stores, "parcel", COURIER, next_run_at=now - timedelta(seconds=1))
    courier = CourierWorker()
    service, launched = _scheduler(stores, courier)

    await service.run_once(now=now)

    assert (len(courier.started), launched) == (1, [])


@pytest.mark.asyncio
async def test_a_wait_puts_the_time_back_without_a_failure(stores) -> None:
    await _time(stores, "parcel", COURIER)
    before, _ = await _state(stores, "parcel")
    courier = CourierWorker(answer=Wait("van-full"))
    service, launched = _scheduler(stores, courier)

    await service.run_once(now=datetime.now(UTC))

    after, row = await _state(stores, "parcel")
    assert (courier.started, launched) == (["parcel"], [])
    assert (row["status"], row["error"], row["attempt_count"]) == ("queued", "van-full", 1)
    assert (row["lease_owner"], row["lease_expires_at"], row["finished_at"], row["run_id"]) == (None, None, None, None)
    for field in ("status", "last_error", "next_run_at", "run_count", "last_run_id", "web_notice"):
        assert after[field] == before[field]

    courier.answer = None
    await service.run_once(now=datetime.now(UTC))
    assert (await _state(stores, "parcel"))[1]["status"] == "running"


@pytest.mark.asyncio
async def test_a_worker_that_is_not_ready_costs_the_time_no_attempt(stores) -> None:
    now = datetime.now(UTC)
    await _time(stores, "parcel", COURIER)
    await _task(stores, "letter", COURIER, next_run_at=now - timedelta(seconds=1))
    before = (await _state(stores, "parcel"))[1]
    courier = CourierWorker(ready=False)
    service, _ = _scheduler(stores, courier)

    await service.run_once(now=now)

    assert courier.started == []
    assert (await _state(stores, "parcel"))[1] == before
    (admitted,) = await stores.times.list_by_task("letter")
    assert (admitted["status"], admitted["attempt_count"]) == ("queued", 0)


@pytest.mark.asyncio
async def test_an_unknown_error_fails_the_time(stores) -> None:
    await _time(stores, "parcel", COURIER)
    service, _ = _scheduler(stores, CourierWorker(answer=RuntimeError("the map is blank")))

    await service.run_once(now=datetime.now(UTC))

    task, row = await _state(stores, "parcel")
    assert (row["status"], row["error"], task["last_error"]) == ("failed", "the map is blank", "the map is blank")


# ── One queue for all kinds ───────────────────────────────────────────────


@pytest.mark.asyncio
async def test_sixteen_waiting_times_do_not_hide_another_kind(stores) -> None:
    for index in range(16):
        await _time(stores, f"parcel-{index}", COURIER, age=100 - index)
    await _time(stores, "report", RUN)

    service, launched = _scheduler(stores, CourierWorker(ready=False))
    await service.run_once(now=datetime.now(UTC))

    assert launched == ["report"]


@pytest.mark.asyncio
async def test_sixteen_times_put_back_do_not_keep_another_kind_out(stores) -> None:
    for index in range(16):
        await _time(stores, f"parcel-{index}", COURIER, age=100 - index)
    await _time(stores, "report", RUN)

    service, launched = _scheduler(stores, CourierWorker(answer=Wait("van-full")))
    for _ in range(2):
        await service.run_once(now=datetime.now(UTC))

    assert launched == ["report"]


@pytest.mark.asyncio
async def test_a_worker_that_cannot_say_whether_it_is_ready_holds_up_only_its_kind(stores) -> None:
    await _time(stores, "parcel", COURIER, age=10)
    await _time(stores, "report", RUN)
    courier = CourierWorker()

    async def broken() -> None:
        raise RuntimeError("no answer")

    courier.preflight = broken
    service, launched = _scheduler(stores, courier)
    await service.run_once(now=datetime.now(UTC))

    assert launched == ["report"]
    assert (await _state(stores, "parcel"))[1]["status"] == "queued"


@pytest.mark.asyncio
async def test_kinds_share_the_places_and_the_queue_timeout(stores) -> None:
    await _time(stores, "moving", COURIER, status="running", run_id="trip", started_at=datetime.now(UTC))
    await _time(stores, "report", RUN)
    await _time(stores, "forgotten", COURIER, age=10_000)
    service, launched = _scheduler(stores, CourierWorker())

    await service.run_once(now=datetime.now(UTC))

    assert launched == []
    assert (await _state(stores, "forgotten"))[1]["status"] == "failed"


@pytest.mark.asyncio
async def test_a_kind_without_a_worker_is_left_alone(stores) -> None:
    now = datetime.now(UTC)
    await _time(stores, "parcel", COURIER, age=10_000)
    await _task(stores, "letter", COURIER, next_run_at=now - timedelta(seconds=1))
    before = await _state(stores, "parcel")
    letter = await stores.tasks.get_internal("letter")
    service, launched = _scheduler(stores)

    await service.run_once(now=now)
    assert await stores.tasks.get_internal("letter") == letter
    with pytest.raises(LookupError):
        await service.dispatch_task(letter, now=now, trigger="manual")

    assert launched == []
    assert await _state(stores, "parcel") == before
    assert await stores.times.list_by_task("letter") == []


# ── Recovery ──────────────────────────────────────────────────────────────


async def _abandoned(stores, kind: str) -> list[str]:
    """What a process leaves behind when it dies at each step of a time's life."""
    past = datetime.now(UTC) - timedelta(minutes=10)
    names = [f"{kind}-{step}" for step in ("launching", "running", "ended", "once")]
    await _time(stores, names[0], kind, status="launching", lease_owner="gone", lease_expires_at=past, attempt_count=1)
    await _time(stores, names[1], kind, status="running", run_id=f"lost-{kind}", started_at=past)
    await _time(stores, names[2], kind, status="running", run_id=f"done-{kind}", started_at=past)
    await _time(stores, names[3], kind, status="interrupted", schedule_type="once", finished_at=past)
    async with stores.sf() as session:
        metadata = {"scheduled_task_id": names[2], "scheduled_task_run_id": names[2]}
        session.add(RunRow(run_id=f"done-{kind}", thread_id=f"thread-{names[2]}", user_id="owner", status="success", metadata_json=metadata))
        await session.execute(update(ScheduledTaskRow).where(ScheduledTaskRow.id == names[3]).values(status="running", next_run_at=None))
        await session.commit()
    return names


@pytest.mark.asyncio
@pytest.mark.parametrize("multi_instance", [False, True])
async def test_released_recovery_touches_only_its_own_kind(stores, multi_instance) -> None:
    parcels, reports = await _abandoned(stores, COURIER), await _abandoned(stores, RUN)
    before = [await _state(stores, name) for name in parcels]
    courier = CourierWorker(ready=False)
    # No place is free, so what recovery puts back into the queue stays there.
    service, _ = _scheduler(stores, courier, max_concurrent_runs=0, multi_instance=multi_instance)

    await service.start()
    await service.stop()
    for _ in range(2):
        await service.run_once(now=datetime.now(UTC))

    assert [await _state(stores, name) for name in parcels] == before
    rows = [(await _state(stores, name))[1]["status"] for name in reports]
    assert rows == ["queued", "interrupted", "success", "interrupted"]
    assert (await _state(stores, reports[3]))[0]["status"] == "cancelled"
    assert courier.recovered[0] is True
    assert set(courier.recovered[1:]) == {False}


@pytest.mark.asyncio
async def test_each_recovery_of_the_repositories_takes_the_kinds_it_looks_at(stores) -> None:
    now = datetime.now(UTC)
    kinds = frozenset({COURIER})
    launching, _, ended, once = await _abandoned(stores, COURIER)
    others = await _abandoned(stores, RUN)
    before = [await _state(stores, name) for name in others]

    assert await stores.times.recover_expired_launch_claims(error="gone", now=now) == 1
    assert (await _state(stores, launching))[1]["status"] == "launching"
    before[0] = await _state(stores, others[0])

    assert await stores.times.recover_expired_launch_claims(error="gone", now=now, kinds=kinds) == 1
    assert await stores.tasks.reconcile_terminal_runs(now=now, kinds=kinds) == 1
    assert await stores.tasks.cancel_stuck_once_tasks(error="gone", kinds=kinds) == 1
    assert await stores.tasks.reconcile_stuck_once_tasks(error="gone", now=now, kinds=kinds) == 0
    assert await stores.times.reconcile_active_runs(error="gone", now=now, kinds=kinds) == 1
    assert await stores.times.mark_stale_active_runs(error="gone", kinds=kinds) == 0

    assert (await _state(stores, ended))[1]["status"] == "success"
    assert (await _state(stores, once))[0]["status"] == "cancelled"
    assert [await _state(stores, name) for name in others] == before


@pytest.mark.asyncio
async def test_times_of_a_deleted_task_stay_with_the_released_recovery(stores) -> None:
    await _time(stores, "waiting", RUN)
    await _time(stores, "lost", RUN, status="running", run_id="lost")
    await _time(stores, "retiring", RUN, status="failed", run_id="retiring", lease_owner=EXECUTION_RETIREMENT_PENDING)
    for name in ("waiting", "lost", "retiring"):
        await _forget_task(stores, name)
    kinds = frozenset({COURIER})

    assert await stores.times.list_queued_runs(limit=16, kinds=kinds) == []
    assert await stores.times.list_retirement_pending(kinds=kinds) == []
    assert await stores.times.mark_stale_active_runs(error="gone", kinds=kinds) == 0
    assert [row["id"] for row in await stores.times.list_queued_runs(limit=16)] == ["waiting"]
    assert [row["id"] for row in await stores.times.list_retirement_pending()] == ["retiring"]
    assert await stores.times.mark_stale_active_runs(error="gone") == 1


@pytest.mark.asyncio
async def test_a_failed_recovery_of_one_worker_does_not_hold_up_the_poll(stores) -> None:
    await _time(stores, "report", RUN)
    courier = CourierWorker()
    courier.recovery_error = RuntimeError("the depot is dark")
    service, launched = _scheduler(stores, courier)

    await service.run_once(now=datetime.now(UTC))

    assert launched == ["report"]


# ── Stop ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_each_time_is_stopped_by_its_own_worker(stores) -> None:
    now = datetime.now(UTC)
    for name, kind in (("parcel", COURIER), ("report", RUN)):
        await _time(stores, name, kind, status="running", run_id=f"work-{name}", started_at=now - timedelta(seconds=90))
    run_stops: list[str] = []

    async def stop_run(run_id: str) -> None:
        run_stops.append(run_id)

    courier = CourierWorker(max_run_seconds=60)
    service, _ = _scheduler(stores, courier, max_run_seconds=600, stop_run=stop_run)
    await service.run_once(now=now)

    assert (courier.stopped, run_stops) == (["work-parcel"], [])
    assert (await _state(stores, "report"))[1]["status"] == "running"
    assert (await _state(stores, "parcel"))[1]["lease_owner"] == EXECUTION_RETIREMENT_PENDING

    # A peer that only finds the hold asks the same worker whether it has ended.
    courier.has_ended = True
    peer, _ = _scheduler(stores, courier, stop_run=stop_run)
    await peer.run_once(now=now)
    assert (await _state(stores, "parcel"))[1]["lease_owner"] is None
    assert run_stops == []


@pytest.mark.asyncio
async def test_the_time_limit_of_runs_does_not_reach_another_kind(stores) -> None:
    now = datetime.now(UTC)
    for name, kind in (("parcel", COURIER), ("report", RUN)):
        await _time(stores, name, kind, status="running", run_id=f"work-{name}", started_at=now - timedelta(seconds=90))
    before = await _state(stores, "parcel")
    run_stops: list[str] = []

    async def stop_run(run_id: str) -> None:
        run_stops.append(run_id)

    courier = CourierWorker()
    service, _ = _scheduler(stores, courier, max_run_seconds=60, stop_run=stop_run)
    await service.run_once(now=now)

    assert (courier.stopped, run_stops) == ([], ["work-report"])
    assert await _state(stores, "parcel") == before


@pytest.mark.asyncio
async def test_a_place_is_held_until_the_worker_says_the_work_has_ended(stores) -> None:
    now = datetime.now(UTC)
    await _time(stores, "parcel", COURIER, status="running", run_id="trip", started_at=now - timedelta(seconds=90))
    finished = asyncio.get_running_loop().create_future()
    courier = CourierWorker(max_run_seconds=60)
    courier.has_ended = finished
    service, _ = _scheduler(stores, courier)

    await service.run_once(now=now)
    assert await stores.times.count_active_runs() == 1

    finished.set_result(None)
    await asyncio.sleep(0)
    await service.stop()
    assert await stores.times.count_active_runs() == 0
