"""A cancelled batch item counts as running until its worker has ended or cannot be running."""

import asyncio
import threading
from datetime import UTC, datetime, timedelta
from enum import Enum
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update
from support.subagent_batches import batch_repository, create_batch, item_state  # noqa: F401
from test_batch_dependencies import repo as bound_repo  # noqa: F401
from test_bound_batch_lifecycle import items, mark, start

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

    # The command waits for runs, not for items: it answers at once.
    began = asyncio.get_running_loop().time()
    assert (await operator.cancel("batch-1", wait_seconds=30))["unconfirmed_items"] == 1
    assert asyncio.get_running_loop().time() - began < 5

    await until(lambda: asyncio.sleep(0, execution.cancel_event.is_set()))
    execution.status = Status.CANCELLED
    execution.execution_done_event.set()
    await asyncio.wait_for(task, 15)

    async def confirmed():
        return (await operator.cancel("batch-1", wait_seconds=0))["unconfirmed_items"] == 0

    await until(confirmed)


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
    # What the older release leaves: nothing recorded.
    await change(repo, item_id, stop_owner=None, stop_started_at=None, stop_due_at=None, stopped_at=None)

    assert await running(repo, after=LONGEST_LEASE + GRACE - 10) == {item_id}
    assert await running(repo, after=LONGEST_LEASE + GRACE + 10) == set()


async def test_a_claim_by_an_older_worker_does_not_inherit_what_an_earlier_one_recorded(batch_repository):  # noqa: F811
    repo = batch_repository
    await create_batch(repo)
    item_id = await claim(repo)
    # An older release takes the lease and writes none of the stop columns.
    await change(repo, item_id, stop_owner="an-earlier-worker", started_at=datetime.now(UTC) + timedelta(seconds=1), stopped_at=datetime.now(UTC), stop_due_at=datetime.now(UTC) - timedelta(days=1))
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
    await repo.hold_item_stop(item_id, stop_owner="an-earlier-worker", lease_seconds=LEASE, now=datetime.now(UTC))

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


async def as_older_release(repo, item_id, action):
    """Run a step as a release without the record would: it leaves those columns alone."""
    names = ("stop_owner", "stop_started_at", "stop_due_at", "stopped_at", "stop_others_due_at")
    before = await item_state(repo._sf, item_id)
    await action()
    await change(repo, item_id, **{name: before[name] for name in names if name in before})


@pytest.mark.parametrize("claims", [2, 3])
async def test_a_later_confirmation_says_nothing_for_an_earlier_worker(batch_repository, claims):  # noqa: F811
    repo = batch_repository
    await create_batch(repo, count=1, max_attempts=9)
    # The first worker lost the database: its lease ran out 5 s ago, and it may
    # go on until the grace after that. Each later claim confirms in turn.
    now = datetime.now(UTC)
    item_id = await claim(repo, owner="first", now=now - timedelta(seconds=LEASE + 5))
    for number in range(claims - 1):
        assert await claim(repo, owner=f"next-{number}", now=now) == item_id
        if number < claims - 2:
            await repo.requeue_item_after_admission_failure(item_id, lease_owner=f"next-{number}", error=None, now=now)
            await repo.confirm_item_stopped(item_id, stop_owner=f"next-{number}", now=now)
    await cancel(repo)
    await repo.confirm_item_stopped(item_id, stop_owner=f"next-{claims - 2}", now=now)

    assert await running(repo, after=GRACE - 15) == {item_id}
    assert await running(repo, after=GRACE + 5) == set()


@pytest.mark.parametrize("canceller", ["older", "newer"])
@pytest.mark.parametrize("recovered", [False, True])
async def test_a_confirmation_from_before_an_older_workers_start_counts_for_nothing(batch_repository, canceller, recovered):  # noqa: F811
    repo = batch_repository
    await create_batch(repo, count=1, max_attempts=9)
    now = datetime.now(UTC)
    item_id = await claim(repo, owner="newer", now=now - timedelta(seconds=200))
    await repo.requeue_item_after_admission_failure(item_id, lease_owner="newer", error=None, now=now - timedelta(seconds=190))
    await repo.confirm_item_stopped(item_id, stop_owner="newer", now=now - timedelta(seconds=190))
    claimed_at = now - timedelta(seconds=LEASE + 2 if recovered else 5)

    async def claim_it():
        assert await claim(repo, owner="older", now=claimed_at) == item_id

    await as_older_release(repo, item_id, claim_it)
    if recovered:
        await repo.pause_batch("batch-1", user_id="user-1")
        await as_older_release(repo, item_id, lambda: repo.claim_items(now=now, lease_owner="other", lease_seconds=LEASE, limit=1))
    if canceller == "older":
        await as_older_release(repo, item_id, lambda: cancel(repo))
    else:
        await cancel(repo)

    assert await running(repo) == {item_id}
    assert await running(repo, after=LONGEST_LEASE + GRACE + 10) == set()


async def test_a_new_claim_keeps_an_older_workers_time(batch_repository):  # noqa: F811
    repo = batch_repository
    await create_batch(repo, count=1, max_attempts=9)
    now = datetime.now(UTC)
    item_id = None

    async def claim_it():
        nonlocal item_id
        item_id = (await repo.claim_items(now=now - timedelta(seconds=LEASE + 5), lease_owner="older", lease_seconds=LEASE, limit=1))[0]["id"]

    before = (await repo.list_items("batch-1", user_id="user-1"))[0]["id"]
    await as_older_release(repo, before, claim_it)
    assert await claim(repo, owner="newer", now=now) == item_id
    await cancel(repo)
    await repo.confirm_item_stopped(item_id, stop_owner="newer", now=now)

    assert await running(repo, after=GRACE - 15) == {item_id}
    assert await running(repo, after=GRACE + 5) == set()


async def test_an_older_workers_lease_that_ran_out_long_ago_has_ended(batch_repository):  # noqa: F811
    repo = batch_repository
    await create_batch(repo, count=1)
    item_id = (await repo.list_items("batch-1", user_id="user-1"))[0]["id"]
    died = datetime.now(UTC) - timedelta(days=3)
    await as_older_release(repo, item_id, lambda: repo.claim_items(now=died, lease_owner="older", lease_seconds=LEASE, limit=1))

    await cancel(repo)

    assert await running(repo) == set()


async def test_work_released_before_it_started_is_confirmed(batch_repository, monkeypatch):  # noqa: F811
    repo = batch_repository
    await create_batch(repo)
    service, _ = start_service(repo, monkeypatch)
    item_id = await claim(repo)
    await cancel(repo)

    await service._release_unstarted({(item_id, "worker")}, {})

    assert await running(repo) == set()


async def of_owner(repo, *, after=0):
    return await repo.unconfirmed_cancelled_items("owner", now=datetime.now(UTC) + timedelta(seconds=after))


@pytest.mark.parametrize("cancel_by", ["turning the account off", "the job"])
@pytest.mark.parametrize("outcome", ["success", "interrupted", "error"])
async def test_a_conversation_jobs_part_has_ended_when_its_run_has(bound_repo, cancel_by, outcome):  # noqa: F811
    repo = bound_repo
    await start(repo)
    assert await items(repo, "first-run")
    await mark(repo, "first-run", outcome, "model_error" if outcome == "error" else None)

    if cancel_by == "the job":
        await repo.cancel_bound_batch("batch", user_id="owner")
    else:
        await repo.cancel_batch("batch", user_id="owner", teardown=True)

    assert (await repo.get_batch("batch", user_id="owner"))["counts"]["cancelled"] == 2
    assert await of_owner(repo) == set()


async def test_a_conversation_jobs_part_counts_while_its_run_does(bound_repo):  # noqa: F811
    repo = bound_repo
    await start(repo)
    ((part),) = await items(repo, "first-run")
    await repo.cancel_bound_batch("batch", user_id="owner")
    assert await of_owner(repo) == {part["id"]}

    await mark(repo, "first-run", "interrupted")

    assert await of_owner(repo) == set()


async def test_a_lost_run_leaves_its_parts_to_the_jobs_time_limit(bound_repo):  # noqa: F811
    repo = bound_repo
    await start(repo)
    ((part),) = await items(repo, "first-run")
    await mark(repo, "first-run", "error", "orphan_recovered")
    await repo.cancel_bound_batch("batch", user_id="owner")

    assert await of_owner(repo, after=900 + GRACE - 15) == {part["id"]}
    assert await of_owner(repo, after=900 + GRACE + 5) == set()


async def test_the_operators_cancel_of_an_idle_conversation_job_answers_at_once(bound_repo):  # noqa: F811
    repo = bound_repo
    await start(repo)
    assert await items(repo, "first-run")
    await mark(repo, "first-run", "success")

    began = asyncio.get_running_loop().time()
    result = await BatchOperator(repo._sf).cancel("batch", wait_seconds=30)

    assert asyncio.get_running_loop().time() - began < 5
    assert result["run_stop"] == "confirmed" and result["unconfirmed_items"] == 0


async def test_an_older_workers_dead_claim_does_not_end_a_slow_one_before_it(batch_repository):  # noqa: F811
    repo = batch_repository
    await create_batch(repo, count=1, max_attempts=9)
    now = datetime.now(UTC)
    # The first worker lost its lease and is still stopping; an older release's
    # worker then claims the item and dies, long enough ago to have ended.
    item_id = await claim(repo, owner="slow", now=now - timedelta(seconds=200))
    await as_older_release(repo, item_id, lambda: repo.claim_items(now=now - timedelta(seconds=135), lease_owner="older", lease_seconds=LEASE, limit=1))
    await repo.hold_item_stop(item_id, stop_owner="slow", lease_seconds=LEASE, now=now - timedelta(seconds=5))

    await cancel(repo)

    assert await running(repo) == {item_id}


async def test_a_job_that_cannot_continue_ends_a_lease_long_over(bound_repo):  # noqa: F811
    repo = bound_repo
    await start(repo)
    ((part),) = await items(repo, "first-run")
    async with repo._sf.begin() as session:
        # As an older release leaves it: no record of the claim, its lease long over.
        await session.execute(update(SubagentBatchItemRow).where(SubagentBatchItemRow.id == part["id"]).values(stop_owner=None, stop_started_at=None, stop_due_at=None, lease_expires_at=datetime.now(UTC) - timedelta(days=3)))

    assert await repo.cancel_unavailable_bound_batch("batch")

    assert await of_owner(repo) == set()
