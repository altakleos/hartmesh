"""SQLite has no row locks: a change to a task never falls between the read and the write of a claim."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from deerflow.config.database_config import DatabaseConfig
from deerflow.persistence.engine import close_engine, get_engine, init_engine_from_config
from deerflow.persistence.scheduled_task_details import NewTaskDetails
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import SYNTH_CONTEXT_MODE, ScheduledTaskRow

LATER = datetime(2100, 1, 1, tzinfo=UTC)


class PausedAfterItsRead(AsyncSession):
    """Lets ``change`` go between the first read and whatever the claim does next."""

    change = None

    async def execute(self, statement, *args, **kwargs):
        found = await super().execute(statement, *args, **kwargs)
        if getattr(statement, "is_select", False) and PausedAfterItsRead.change is not None:
            change, PausedAfterItsRead.change = PausedAfterItsRead.change, None
            await change()
        return found


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["paused", "moved", "handed over"])
@pytest.mark.parametrize("kind", ["fresh_thread_per_run", SYNTH_CONTEXT_MODE])
async def test_a_change_comes_before_or_after_a_claim(tmp_path, monkeypatch, kind, change):
    await init_engine_from_config(DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path)))
    try:
        sessions = async_sessionmaker(get_engine(), expire_on_commit=False)
        now, order = datetime.now(UTC), []
        await ScheduledTaskRepository(sessions).create(
            task_id="weekly",
            user_id="alice",
            thread_id=None,
            context_mode=kind,
            assistant_id=None,
            title="Weekly",
            prompt="Write the report",
            schedule_type="cron",
            schedule_spec={"cron": "0 9 * * 1"},
            timezone="UTC",
            next_run_at=now - timedelta(minutes=1),
            details=NewTaskDetails(given_by="alice", instance_id="a-synth", own_name=False) if kind == SYNTH_CONTEXT_MODE else None,
        )
        values = {"paused": {"status": "paused"}, "moved": {"next_run_at": LATER}, "handed over": {"user_id": "bob", "status": "paused", "next_run_at": None}}[change]

        async def write():
            async with sessions() as session, session.begin():
                await session.execute(update(ScheduledTaskRow).values(**values))
            order.append("change")

        async def in_between():
            order.append("read")
            changing.append(asyncio.create_task(write()))
            await asyncio.wait(changing, timeout=0.5)

        changing = []
        monkeypatch.setattr(PausedAfterItsRead, "change", in_between)
        repo = ScheduledTaskRepository(async_sessionmaker(get_engine(), class_=PausedAfterItsRead, expire_on_commit=False))
        claimed = await repo.claim_due_tasks(now=now, lease_owner="poll", lease_seconds=60, limit=5, kinds={kind})
        order.append("claim")
        await asyncio.gather(*changing)

        assert [task["id"] for task in claimed] == ["weekly"]
        assert order == ["read", "claim", "change"]
        async with sessions() as session:
            task = await session.scalar(select(ScheduledTaskRow))
        assert (task.status, task.user_id) == {"paused": ("paused", "alice"), "moved": ("running", "alice"), "handed over": ("paused", "bob")}[change]
        assert (task.next_run_at is None) == (change == "handed over")
        assert change != "moved" or task.next_run_at.year == LATER.year
    finally:
        await close_engine()
