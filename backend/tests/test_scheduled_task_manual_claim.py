"""A "Run now" beside a claimed due task must leave the scheduled run to happen.

The claim marks a due task ``running`` under a short lease. When its Gateway
dies, only that lease lets another poll take the task again. A manual start
never owns the lease, whatever becomes of it.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema
from support.postgres import asyncpg_test_url

from app.scheduler import ScheduledTaskService
from deerflow.persistence.base import Base
from deerflow.persistence.run.model import RunChangeClockRow, RunRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow
from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.runtime import ConflictError

pytestmark = pytest.mark.asyncio

TABLES = [ScheduledTaskRow.__table__, ScheduledTaskDetailsRow.__table__, ScheduledTaskRunRow.__table__, RunRow.__table__, RunChangeClockRow.__table__, Base.metadata.tables["users"]]
NOW = datetime(2026, 3, 2, 9, 1, tzinfo=UTC)
DUE = NOW - timedelta(minutes=1)
AFTER_CLAIM = NOW + timedelta(minutes=3)
SPECS = {"cron": {"cron": "0 9 * * 1"}, "once": {"run_at": DUE.isoformat()}}
both_kinds = pytest.mark.parametrize("schedule_type", ["cron", "once"])


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def stores(request, tmp_path):
    schema = f"manual_claim_{uuid.uuid4().hex}"
    if request.param == "sqlite":
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'scheduler.db'}")
    else:
        uri = os.environ.get("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("TEST_POSTGRES_URI is not set")
        engine = create_async_engine(asyncpg_test_url(uri), connect_args={"server_settings": {"search_path": schema}})
    try:
        async with engine.begin() as connection:
            if request.param == "postgres":
                await connection.execute(CreateSchema(schema))
            await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=TABLES))
        sf = async_sessionmaker(engine, expire_on_commit=False)
        yield SimpleNamespace(sf=sf, tasks=ScheduledTaskRepository(sf), runs=ScheduledTaskRunRepository(sf))
    finally:
        if request.param == "postgres":
            async with engine.begin() as connection:
                await connection.execute(DropSchema(schema, cascade=True, if_exists=True))
        await engine.dispose()


class Launcher:
    """Gives each start the next answer: an error to raise, or None for a live run."""

    def __init__(self, *answers: Exception | None) -> None:
        self.answers = list(answers)
        self.started = 0

    async def __call__(self, **kwargs):
        answer = self.answers.pop(0) if self.answers else None
        if answer is not None:
            raise answer
        self.started += 1
        return {"run_id": f"run-{uuid.uuid4().hex}", "thread_id": kwargs["thread_id"]}


def _service(stores, launcher, **kwargs) -> ScheduledTaskService:
    return ScheduledTaskService(
        task_repo=stores.tasks,
        task_run_repo=stores.runs,
        launch_run=launcher,
        poll_interval_seconds=60,
        lease_seconds=120,
        max_concurrent_runs=2,
        **kwargs,
    )


async def _due_task(stores, schedule_type: str = "cron", *, thread_id: str | None = None) -> None:
    await stores.tasks.create(
        task_id="task-1",
        user_id="ana",
        thread_id=thread_id,
        context_mode="reuse_thread" if thread_id else "fresh_thread_per_run",
        assistant_id=None,
        title="Weekly report",
        prompt="Write it",
        schedule_type=schedule_type,
        schedule_spec=SPECS[schedule_type],
        timezone="UTC",
        next_run_at=DUE,
    )


async def _claim(stores, owner: str = "gone") -> dict:
    claimed = await stores.tasks.claim_due_tasks(now=NOW, lease_owner=owner, lease_seconds=120, limit=5)
    assert [task["id"] for task in claimed] == ["task-1"]
    return claimed[0]


async def _run_now(stores, service) -> str:
    return (await service.dispatch_task(await stores.tasks.get("task-1", user_id="ana"), now=NOW, trigger="manual"))["outcome"]


async def _task(stores) -> ScheduledTaskRow:
    async with stores.sf() as session:
        return await session.get(ScheduledTaskRow, "task-1")


async def _write(stores, **values) -> None:
    async with stores.sf() as session:
        task = await session.get(ScheduledTaskRow, "task-1")
        for name, value in values.items():
            setattr(task, name, value)
        await session.commit()


async def _statuses(stores, trigger: str) -> list[str]:
    async with stores.sf() as session:
        return list(await session.scalars(select(ScheduledTaskRunRow.status).where(ScheduledTaskRunRow.trigger == trigger).order_by(ScheduledTaskRunRow.occurrence_seq)))


async def _assert_claim_kept(stores) -> None:
    task = await _task(stores)
    assert (task.status, task.lease_owner) == ("running", "gone")
    assert task.lease_expires_at is not None
    assert task.next_run_at.replace(tzinfo=UTC) == DUE


@both_kinds
async def test_failed_run_now_keeps_the_claim_and_the_scheduled_run_still_happens(stores, schedule_type):
    await _due_task(stores, schedule_type)
    await _claim(stores)
    service = _service(stores, Launcher(RuntimeError("model gone")))

    assert await _run_now(stores, service) == "failed"
    await _assert_claim_kept(stores)
    await service.run_once(now=AFTER_CLAIM)

    assert await _statuses(stores, "scheduled") == ["running"]


@both_kinds
async def test_run_now_into_an_unusable_thread_keeps_the_claim(stores, schedule_type):
    await _due_task(stores, schedule_type, thread_id="old.thread")
    await _claim(stores)

    assert await _run_now(stores, _service(stores, Launcher())) == "failed"

    await _assert_claim_kept(stores)


@both_kinds
async def test_run_now_that_never_found_room_keeps_the_claim(stores, schedule_type):
    await _due_task(stores, schedule_type)
    await _claim(stores)
    assert await _run_now(stores, _service(stores, Launcher(ConflictError("thread is busy")))) == "queued"

    later = datetime.now(UTC) + timedelta(hours=1)
    assert len(await stores.runs.expire_queued_runs(created_before=later, error="waited too long", now=NOW)) == 1

    await _assert_claim_kept(stores)


@pytest.mark.parametrize("answers", [(RuntimeError("model gone"),), ()], ids=["failed", "ended"])
async def test_a_living_peer_starts_the_run_it_claimed_after_a_run_now(stores, answers):
    await _due_task(stores)
    peer = _service(stores, Launcher())
    claimed = await _claim(stores, owner=peer._lease_owner)

    await _run_now(stores, _service(stores, Launcher(*answers)))
    if not answers:
        async with stores.sf() as session:
            (run_id, row_id) = (await session.execute(select(ScheduledTaskRunRow.run_id, ScheduledTaskRunRow.id))).one()
        await stores.runs.update_status(row_id, status="success", run_id=run_id, finished_at=NOW)

    assert (await peer.dispatch_task(claimed, now=NOW, trigger="scheduled"))["outcome"] == "launched"
    assert await _statuses(stores, "scheduled") == ["running"]


@pytest.mark.parametrize("multi_instance", [False, True])
@both_kinds
async def test_a_task_already_left_running_without_a_lease_starts_again(stores, schedule_type, multi_instance):
    await _due_task(stores, schedule_type)
    await _claim(stores)
    await _run_now(stores, _service(stores, Launcher(RuntimeError("model gone"))))
    await _write(stores, lease_owner=None, lease_expires_at=None)

    launcher = Launcher()
    service = _service(stores, launcher, multi_instance=multi_instance)

    # Startup recovery is real; the polls are only the ones below. The loop polls
    # on today's clock, where the Monday after these polls is already due.
    async def parked_run_loop():
        await service._stop.wait()

    service._run_loop = parked_run_loop
    try:
        await service.start()
        for minutes in (0, 5, 10):
            await service.run_once(now=AFTER_CLAIM + timedelta(minutes=minutes))
    finally:
        await service.stop()

    assert launcher.started == 1
    assert len(await _statuses(stores, "scheduled")) == 1


async def test_a_task_that_really_runs_is_not_started_again(stores):
    await _due_task(stores, "once")
    launcher = Launcher()
    service = _service(stores, launcher)
    await service.run_once(now=NOW)
    task = await _task(stores)
    assert (task.status, task.lease_owner, task.next_run_at) == ("running", None, None)

    # Not even while its next date has yet to be cleared: its run holds the slot.
    await _write(stores, next_run_at=DUE)
    await service.run_once(now=AFTER_CLAIM)

    assert launcher.started == 1
