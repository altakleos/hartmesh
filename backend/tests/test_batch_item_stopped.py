"""A cancelled batch item counts as running until its worker has ended or cannot be running."""

import asyncio
import threading
from datetime import UTC, datetime, timedelta
from enum import Enum
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update
from support.subagent_batches import batch_repository, create_batch, item_state  # noqa: F401

from app.subagent_batches.operator import BatchOperator
from deerflow.config.subagent_batches_config import SubagentBatchesConfig
from deerflow.config.subagent_runtime_config import SubagentRuntimeConfig
from deerflow.persistence.subagent_batches.model import SubagentBatchItemRow
from deerflow.subagents import batch_service

pytestmark = pytest.mark.asyncio

LEASE = 60
GRACE = 60
LONGEST_LEASE = 3600


class Status(Enum):
    RUNNING = "running"
    CANCELLED = "cancelled"

    @property
    def is_terminal(self):
        return self is not self.RUNNING


async def claim(repo, *, owner="worker", now=None, lease=LEASE):
    return (await repo.claim_items(now=now or datetime.now(UTC), lease_owner=owner, lease_seconds=lease, limit=1))[0]["id"]


async def cancel(repo):
    await repo.cancel_batch("batch-1", user_id="user-1")


async def running(repo, *, after=0):
    return await repo.unconfirmed_cancelled_items("user-1", now=datetime.now(UTC) + timedelta(seconds=after))


async def change(repo, item_id, **values):
    async with repo._sf.begin() as session:
        await session.execute(update(SubagentBatchItemRow).where(SubagentBatchItemRow.id == item_id).values(**values))


async def until(condition):
    async with asyncio.timeout(15):
        while not await condition():
            await asyncio.sleep(0.05)


def start_service(repo, monkeypatch):
    """A real scheduler whose execution ends only when the test says so."""
    execution = SimpleNamespace(status=Status.RUNNING, result=None, error="cancelled", stop_reason=None, token_usage_records=None, cancel_event=threading.Event(), execution_done_event=threading.Event())

    async def assemble(*args, **kwargs):
        return []

    monkeypatch.setattr(batch_service, "SubagentStatus", Status)
    monkeypatch.setattr(batch_service, "run_assembly", assemble)
    monkeypatch.setattr(batch_service, "resolve_subagent_model_name", lambda *a, **kw: "model")
    monkeypatch.setattr(batch_service, "SubagentExecutor", lambda **kw: SimpleNamespace(execute_async=lambda *a, **kw: "execution"))
    monkeypatch.setattr(batch_service, "get_background_task_result", lambda _: execution)
    monkeypatch.setattr(batch_service, "request_cancel_background_task", lambda _: execution.cancel_event.set())
    monkeypatch.setattr(batch_service, "cleanup_background_task", lambda _: None)
    monkeypatch.setattr(batch_service, "_TERMINAL_CLEANUP_GRACE_SECONDS", 0.1)
    service = batch_service.SubagentBatchService(
        repository=repo,
        config=SubagentBatchesConfig(lease_seconds=10, poll_interval_seconds=0.1),
        runtime_config=SubagentRuntimeConfig(),
        app_config=SimpleNamespace(),
    )
    return service, execution


async def launch(repo, service):
    await service.run_once(now=datetime.now(UTC))
    ((item_id, task),) = service._executions.items()

    async def launched():
        return (await item_state(repo._sf, item_id))["status"] == "running"

    await until(launched)
    return item_id, task


async def test_cancelled_by_the_person_ends_only_when_the_worker_has(batch_repository, monkeypatch):  # noqa: F811
    repo = batch_repository
    await create_batch(repo)
    service, execution = start_service(repo, monkeypatch)
    item_id, task = await launch(repo, service)

    await service.cancel_batch(batch_id="batch-1", user_id="user-1")
    at_cancel = (await item_state(repo._sf, item_id))["stop_due_at"]
    assert await running(repo) == {item_id}

    async def deadline_moved():
        return (await item_state(repo._sf, item_id))["stop_due_at"] > at_cancel

    # A worker that is still stopping keeps pushing the time out.
    await until(deadline_moved)

    # The outcome is published, but the execution has not finished cleaning up.
    execution.status = Status.CANCELLED
    await asyncio.wait_for(task, 15)
    assert await running(repo) == {item_id}

    execution.execution_done_event.set()

    async def confirmed():
        return not await running(repo)

    await until(confirmed)
    assert (await item_state(repo._sf, item_id))["stopped_at"] is not None


async def test_cancelled_by_the_operator_is_reported_until_the_worker_confirms(batch_repository, monkeypatch):  # noqa: F811
    repo = batch_repository
    await create_batch(repo)
    service, execution = start_service(repo, monkeypatch)
    item_id, task = await launch(repo, service)
    operator = BatchOperator(repo._sf)

    assert (await operator.cancel("batch-1", wait_seconds=0))["unconfirmed_items"] == 1

    async def stop_when_asked():
        await until(lambda: asyncio.sleep(0, execution.cancel_event.is_set()))
        execution.status = Status.CANCELLED
        execution.execution_done_event.set()

    stopping = asyncio.create_task(stop_when_asked())
    assert (await operator.cancel("batch-1", wait_seconds=15))["unconfirmed_items"] == 0
    await asyncio.wait_for(asyncio.gather(task, stopping), 15)


async def test_a_killed_worker_is_over_when_its_lease_and_the_grace_have_passed(batch_repository):  # noqa: F811
    repo = batch_repository
    await create_batch(repo)
    item_id = await claim(repo)
    await cancel(repo)

    assert await running(repo, after=LEASE + GRACE - 10) == {item_id}
    assert await running(repo, after=LEASE + GRACE + 10) == set()


async def test_a_lease_recovered_before_the_cancel_keeps_its_time(batch_repository):  # noqa: F811
    repo = batch_repository
    await create_batch(repo, count=1, max_attempts=3)
    started = datetime.now(UTC) - timedelta(seconds=LEASE + 5)
    item_id = await claim(repo, now=started)
    await repo.pause_batch("batch-1", user_id="user-1")
    assert await repo.claim_items(now=datetime.now(UTC), lease_owner="next", lease_seconds=LEASE, limit=1) == []
    await cancel(repo)

    assert await running(repo, after=GRACE - 15) == {item_id}
    assert await running(repo, after=GRACE + 5) == set()


async def test_rows_cancelled_by_an_older_release_wait_out_the_longest_lease(batch_repository):  # noqa: F811
    repo = batch_repository
    await create_batch(repo)
    item_id = await claim(repo)
    await cancel(repo)
    # What the older release leaves: no time and no confirmation.
    await change(repo, item_id, stop_owner=None, stop_due_at=None, stopped_at=None)

    assert await running(repo, after=LONGEST_LEASE + GRACE - 10) == {item_id}
    assert await running(repo, after=LONGEST_LEASE + GRACE + 10) == set()


async def test_a_claim_by_an_older_worker_does_not_inherit_what_an_earlier_one_recorded(batch_repository):  # noqa: F811
    repo = batch_repository
    await create_batch(repo)
    item_id = await claim(repo)
    # An older release takes the lease and writes none of the stop columns.
    await change(repo, item_id, stop_owner="an-earlier-worker", stopped_at=datetime.now(UTC), stop_due_at=datetime.now(UTC) - timedelta(days=1))
    await cancel(repo)

    assert await running(repo, after=LONGEST_LEASE + GRACE - 10) == {item_id}


async def test_a_renewed_lease_moves_the_time(batch_repository):  # noqa: F811
    repo = batch_repository
    await create_batch(repo)
    item_id = await claim(repo)
    later = datetime.now(UTC) + timedelta(seconds=40)
    assert (await repo.renew_item_lease(item_id, lease_owner="worker", lease_seconds=LEASE, now=later))["valid"]
    await cancel(repo)

    assert await running(repo, after=40 + LEASE + GRACE - 10) == {item_id}
    assert await running(repo, after=40 + LEASE + GRACE + 10) == set()


async def test_cancel_and_confirmation_at_the_same_moment(batch_repository):  # noqa: F811
    repo = batch_repository
    await create_batch(repo)
    item_id = await claim(repo)

    await asyncio.gather(cancel(repo), cancel(repo))
    assert await running(repo) == {item_id}

    # Only the worker that holds the latest claim can confirm.
    await repo.confirm_item_stopped(item_id, stop_owner="someone-else", now=datetime.now(UTC))
    assert await running(repo) == {item_id}

    confirm = repo.confirm_item_stopped(item_id, stop_owner="worker", now=datetime.now(UTC))
    await asyncio.gather(confirm, cancel(repo))
    assert await running(repo) == set()


async def test_a_worker_that_is_still_running_takes_back_a_confirmation(batch_repository):  # noqa: F811
    repo = batch_repository
    await create_batch(repo)
    item_id = await claim(repo)
    await cancel(repo)
    await repo.confirm_item_stopped(item_id, stop_owner="worker", now=datetime.now(UTC))

    # An earlier worker of the same item reports that it is still there.
    await repo.hold_item_stop(item_id, lease_seconds=LEASE, now=datetime.now(UTC))

    assert await running(repo, after=LEASE + GRACE - 10) == {item_id}


async def test_confirmation_before_the_cancel_is_kept(batch_repository):  # noqa: F811
    repo = batch_repository
    await create_batch(repo, max_attempts=3)
    item_id = await claim(repo)
    await repo.confirm_item_stopped(item_id, stop_owner="worker", now=datetime.now(UTC))
    # Its lease ran out and the item waits for another attempt.
    await change(repo, item_id, status="queued", lease_owner=None, lease_expires_at=None)
    await cancel(repo)

    assert await running(repo) == set()
    async with repo._sf() as session:
        assert await session.scalar(select(SubagentBatchItemRow.stopped_at).where(SubagentBatchItemRow.id == item_id)) is not None


async def test_work_released_before_it_started_is_confirmed(batch_repository, monkeypatch):  # noqa: F811
    repo = batch_repository
    await create_batch(repo)
    service, _ = start_service(repo, monkeypatch)
    item_id = await claim(repo)
    await cancel(repo)

    await service._release_unstarted({(item_id, "worker")}, {})

    assert await running(repo) == set()
