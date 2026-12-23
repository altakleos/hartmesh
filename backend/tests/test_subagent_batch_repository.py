import asyncio
import re
from contextvars import ContextVar, copy_context
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from alembic import command
from sqlalchemy import ARRAY, Integer, bindparam, column, event, inspect, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from support.subagent_batches import RetrySession, finalize_item, item_state
from support.subagent_batches import batch_repository as batch_repository
from support.subagent_batches import create_batch as _create
from support.subagent_batches import fail_first_item as _fail_first_item
from test_batch_dependencies import create as _create_named

from deerflow.config.database_config import DatabaseConfig
from deerflow.mcp_scope import THREAD_INCARNATION_CONTEXT_KEY
from deerflow.persistence import bootstrap
from deerflow.persistence.engine import close_engine, get_engine, get_session_factory, init_engine_from_config
from deerflow.persistence.extension_leases.model import ExtensionExecutionLeaseRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.subagent_batches import SubagentBatchRepository
from deerflow.persistence.subagent_batches.model import SubagentBatchItemRow, SubagentBatchRow

_MISSING = object()


@pytest_asyncio.fixture(autouse=True)
async def _close_engine() -> None:
    yield
    await close_engine()


async def _repo(tmp_path) -> SubagentBatchRepository:
    await init_engine_from_config(DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path)))
    sf = get_session_factory()
    assert sf is not None
    return SubagentBatchRepository(sf)


@pytest.mark.asyncio
async def test_claim_separates_total_live_leased_and_running(tmp_path) -> None:
    repo = await _repo(tmp_path)
    created = await _create(repo)
    assert created["counts"]["pending"] == 4

    now = datetime.now(UTC)
    claimed = await repo.claim_items(now=now, lease_owner="worker-1", lease_seconds=60, limit=10)
    assert len(claimed) == 1
    assert claimed[0]["status"] == "leased"

    batch = await repo.get_batch("batch-1", user_id="user-1")
    assert batch is not None
    assert batch["counts"] == {
        "pending": 2,
        "queued": 1,
        "leased": 1,
        "running": 0,
        "succeeded": 0,
        "failed": 0,
        "cancelled": 0,
    }
    assert await repo.mark_item_running(claimed[0]["id"], lease_owner="worker-1", now=now)

    while_full = await repo.claim_items(
        now=now + timedelta(seconds=1),
        lease_owner="worker-2",
        lease_seconds=60,
        limit=10,
    )
    assert while_full == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("thread_incarnation", "expected_present"),
    [
        ("incarnation-1", True),
        (None, True),
        (_MISSING, False),
    ],
)
async def test_claim_preserves_thread_incarnation_presence(
    tmp_path,
    thread_incarnation,
    expected_present,
) -> None:
    repo = await _repo(tmp_path)
    execution_spec = {
        "subagent_config": {
            "name": "general-purpose",
            "description": "test",
        },
    }
    if thread_incarnation is not _MISSING:
        execution_spec[THREAD_INCARNATION_CONTEXT_KEY] = thread_incarnation
    await repo.create_batch(
        batch_id="batch-1",
        user_id="user-1",
        thread_id="thread-1",
        run_id="run-1",
        tool_call_id="call-1",
        submission_key="run-1:call-1",
        title="Incarnation persistence",
        subagent_type="general-purpose",
        items=[{"key": "item-1", "prompt": "Process item"}],
        max_live_items=1,
        max_running_items=1,
        max_attempts=1,
        execution_spec=execution_spec,
    )

    claimed = await repo.claim_items(
        now=datetime.now(UTC),
        lease_owner="worker-1",
        lease_seconds=60,
        limit=1,
    )

    assert len(claimed) == 1
    restored_spec = claimed[0]["batch"]["execution_spec"]
    assert (THREAD_INCARNATION_CONTEXT_KEY in restored_spec) is expected_present
    if expected_present:
        assert restored_spec[THREAD_INCARNATION_CONTEXT_KEY] == thread_incarnation


@pytest.mark.asyncio
async def test_expired_lease_is_recovered_with_stable_item_identity(tmp_path) -> None:
    repo = await _repo(tmp_path)
    await _create(repo, count=1, max_live=1, max_running=1)
    now = datetime.now(UTC)
    first = await repo.claim_items(now=now, lease_owner="worker-1", lease_seconds=30, limit=1)

    reclaimed = await repo.claim_items(
        now=now + timedelta(seconds=31),
        lease_owner="worker-2",
        lease_seconds=30,
        limit=1,
    )
    assert len(reclaimed) == 1
    assert reclaimed[0]["id"] == first[0]["id"]
    assert reclaimed[0]["item_key"] == "item-0"
    assert reclaimed[0]["attempt"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("succeed_sibling", "expected_status"),
    [(False, "failed"), (True, "completed")],
)
async def test_exhausted_expired_lease_terminalizes_batch(tmp_path, succeed_sibling: bool, expected_status: str) -> None:
    repo = await _repo(tmp_path)
    count = 2 if succeed_sibling else 1
    await _create(repo, count=count, max_live=count, max_running=count, max_attempts=1)
    now = datetime.now(UTC)
    claimed = await repo.claim_items(now=now, lease_owner="worker-1", lease_seconds=30, limit=count)
    assert len(claimed) == count

    if succeed_sibling:
        assert await repo.finalize_item(
            claimed[0]["id"],
            lease_owner="worker-1",
            succeeded=True,
            result="done",
            result_preview="done",
            result_truncated=False,
            error=None,
            stop_reason=None,
            token_usage=None,
            model_name=None,
            completed_at=now + timedelta(seconds=1),
        )

    assert (
        await repo.claim_items(
            now=now + timedelta(seconds=31),
            lease_owner="worker-2",
            lease_seconds=30,
            limit=count,
        )
        == []
    )
    batch = await repo.get_batch("batch-1", user_id="user-1")
    assert batch is not None
    assert batch["counts"]["failed"] == 1
    assert batch["status"] == expected_status
    assert batch["completed_at"] is not None

    retried = await repo.retry_item("batch-1", claimed[-1]["id"], user_id="user-1")
    assert retried is not None and retried["status"] == "pending"
    reopened = await repo.get_batch("batch-1", user_id="user-1")
    assert reopened is not None
    assert reopened["status"] == "queued"
    assert reopened["completed_at"] is None


@pytest.mark.asyncio
async def test_finalize_retries_then_terminalizes_and_completes_batch(tmp_path) -> None:
    repo = await _repo(tmp_path)
    await _create(repo, count=1, max_live=1, max_running=1)
    now = datetime.now(UTC)
    first = (await repo.claim_items(now=now, lease_owner="worker-1", lease_seconds=60, limit=1))[0]
    await repo.finalize_item(
        first["id"],
        lease_owner="worker-1",
        succeeded=False,
        result=None,
        result_preview=None,
        result_truncated=False,
        error="temporary",
        stop_reason=None,
        token_usage=None,
        model_name="model-a",
        completed_at=now,
    )
    item = (await repo.list_items("batch-1", user_id="user-1"))[0]
    assert item["status"] == "queued"

    second = (await repo.claim_items(now=now + timedelta(seconds=1), lease_owner="worker-2", lease_seconds=60, limit=1))[0]
    await repo.finalize_item(
        second["id"],
        lease_owner="worker-2",
        succeeded=True,
        result="done",
        result_preview="done",
        result_truncated=False,
        error=None,
        stop_reason=None,
        token_usage={"total_tokens": 12},
        model_name="model-a",
        completed_at=now + timedelta(seconds=2),
    )
    batch = await repo.get_batch("batch-1", user_id="user-1")
    assert batch is not None
    assert batch["status"] == "completed"
    assert batch["counts"]["succeeded"] == 1


async def _finalize(repo: SubagentBatchRepository, item_id: str, owner: str, *, succeeded: bool, token_usage, at: datetime) -> None:
    assert await repo.finalize_item(
        item_id,
        lease_owner=owner,
        succeeded=succeeded,
        result="done" if succeeded else None,
        result_preview="done" if succeeded else None,
        result_truncated=False,
        error=None if succeeded else "temporary",
        stop_reason=None,
        token_usage=token_usage,
        model_name="model-a",
        completed_at=at,
    )


@pytest.mark.asyncio
async def test_finalize_accumulates_token_usage_over_retried_attempts(tmp_path) -> None:
    repo = await _repo(tmp_path)
    await _create(repo, count=1, max_live=1, max_running=1, max_attempts=3)
    now = datetime.now(UTC)

    first = (await repo.claim_items(now=now, lease_owner="worker-1", lease_seconds=60, limit=1))[0]
    await _finalize(repo, first["id"], "worker-1", succeeded=False, token_usage={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}, at=now)
    # An attempt without usage (the service's exception path) keeps what is stored.
    second = (await repo.claim_items(now=now + timedelta(seconds=1), lease_owner="worker-2", lease_seconds=60, limit=1))[0]
    await _finalize(repo, second["id"], "worker-2", succeeded=False, token_usage=None, at=now + timedelta(seconds=2))
    third = (await repo.claim_items(now=now + timedelta(seconds=3), lease_owner="worker-3", lease_seconds=60, limit=1))[0]
    await _finalize(repo, third["id"], "worker-3", succeeded=True, token_usage={"input_tokens": 40, "output_tokens": 5, "total_tokens": 45}, at=now + timedelta(seconds=4))

    item = (await repo.list_items("batch-1", user_id="user-1"))[0]
    assert item["status"] == "succeeded"
    usage = item["token_usage"]
    assert {key: usage[key] for key in ("input_tokens", "output_tokens", "total_tokens")} == {"input_tokens": 140, "output_tokens": 25, "total_tokens": 165}
    # Each attempt with usage is kept with its time and model; the one without usage adds nothing.
    assert [(attempt["at"], attempt["by_model"]) for attempt in usage["attempts"]] == [
        (now.isoformat(), {"model-a": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}}),
        ((now + timedelta(seconds=4)).isoformat(), {"model-a": {"input_tokens": 40, "output_tokens": 5, "total_tokens": 45}}),
    ]


@pytest.mark.asyncio
async def test_manual_retry_adds_to_the_failed_attempts_token_usage(tmp_path) -> None:
    repo = await _repo(tmp_path)
    await _create(repo, count=1, max_live=1, max_running=1, max_attempts=1)
    now = datetime.now(UTC)
    failed = (await repo.claim_items(now=now, lease_owner="worker-1", lease_seconds=60, limit=1))[0]
    await _finalize(repo, failed["id"], "worker-1", succeeded=False, token_usage={"total_tokens": 70}, at=now)
    assert (await repo.list_items("batch-1", user_id="user-1"))[0]["status"] == "failed"

    assert await repo.retry_item("batch-1", failed["id"], user_id="user-1") is not None
    again = (await repo.claim_items(now=now + timedelta(seconds=1), lease_owner="worker-2", lease_seconds=60, limit=1))[0]
    await _finalize(repo, again["id"], "worker-2", succeeded=True, token_usage={"total_tokens": 30}, at=now + timedelta(seconds=2))

    assert (await repo.list_items("batch-1", user_id="user-1"))[0]["token_usage"]["total_tokens"] == 100
    # The failed attempt's tokens stay dated when they were spent, not when the retry ran.
    usage = await repo.list_item_token_usage(user_id="user-1")
    assert [(entry["at"], entry["total_tokens"]) for entry in usage] == [(now, 70), (now + timedelta(seconds=2), 30)]
    assert [entry["total_tokens"] for entry in await repo.list_item_token_usage(user_id="user-1", updated_since=now + timedelta(seconds=1))] == [30]


@pytest.mark.asyncio
async def test_item_token_usage_lists_items_with_usage_by_owner_thread_and_time(tmp_path) -> None:
    repo = await _repo(tmp_path)
    await _create(repo, count=2, max_live=2, max_running=2)
    now = datetime.now(UTC)
    claimed = await repo.claim_items(now=now, lease_owner="worker-1", lease_seconds=60, limit=2)
    # Only the first item has finished; the second is still leased and has no usage.
    await _finalize(repo, claimed[0]["id"], "worker-1", succeeded=True, token_usage={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}, at=now)

    usage = await repo.list_item_token_usage(user_id="user-1", thread_id="thread-1")
    assert [{key: entry[key] for key in ("item_id", "model_name", "input_tokens", "output_tokens", "total_tokens", "cache_read_tokens")} for entry in usage] == [
        {"item_id": claimed[0]["id"], "model_name": "model-a", "input_tokens": 100, "output_tokens": 20, "total_tokens": 120, "cache_read_tokens": 0}
    ]
    assert usage[0]["at"] == now
    assert await repo.list_item_token_usage(user_id=None) == usage
    assert await repo.list_item_token_usage(user_id="user-2") == []
    assert await repo.list_item_token_usage(user_id="user-1", thread_id="thread-2") == []
    assert await repo.list_item_token_usage(user_id="user-1", updated_since=datetime.now(UTC) + timedelta(hours=1)) == []


@pytest.mark.asyncio
async def test_pause_resume_cancel_and_owner_scope(tmp_path) -> None:
    repo = await _repo(tmp_path)
    await _create(repo, count=2, max_live=2, max_running=1)
    paused = await repo.pause_batch("batch-1", user_id="user-1")
    assert paused is not None and paused["status"] == "paused"
    assert await repo.claim_items(now=datetime.now(UTC), lease_owner="worker", lease_seconds=60, limit=1) == []
    resumed = await repo.resume_batch("batch-1", user_id="user-1")
    assert resumed is not None and resumed["status"] == "queued"
    cancelled = await repo.cancel_batch("batch-1", user_id="user-1")
    assert cancelled is not None and cancelled["status"] == "cancelled"
    assert cancelled["counts"]["cancelled"] == 2
    assert await repo.get_batch("batch-1", user_id="other") is None


@pytest.mark.asyncio
async def test_retry_item_keeps_paused_batch_paused_until_resume(tmp_path) -> None:
    repo = await _repo(tmp_path)
    await _create(repo, count=3, max_live=3, max_running=3, max_attempts=1)
    now = datetime.now(UTC)
    failed = (await repo.claim_items(now=now, lease_owner="worker-1", lease_seconds=60, limit=1))[0]
    await repo.finalize_item(
        failed["id"],
        lease_owner="worker-1",
        succeeded=False,
        result=None,
        result_preview=None,
        result_truncated=False,
        error="permanent",
        stop_reason=None,
        token_usage=None,
        model_name="model-a",
        completed_at=now,
    )
    paused = await repo.pause_batch("batch-1", user_id="user-1")
    assert paused is not None and paused["status"] == "paused"
    assert await repo.claim_items(now=now + timedelta(seconds=1), lease_owner="worker-2", lease_seconds=60, limit=10) == []

    retried = await repo.retry_item("batch-1", failed["id"], user_id="user-1")

    assert retried is not None
    assert retried["status"] == "pending"
    assert retried["attempt"] == 0
    assert retried["error"] is None
    batch = await repo.get_batch("batch-1", user_id="user-1")
    assert batch is not None and batch["status"] == "paused"
    assert batch["counts"]["pending"] == 1
    assert batch["counts"]["queued"] == 2
    assert await repo.claim_items(now=now + timedelta(seconds=2), lease_owner="worker-2", lease_seconds=60, limit=10) == []

    await close_engine()
    repo = await _repo(tmp_path)
    batch = await repo.get_batch("batch-1", user_id="user-1")
    assert batch is not None and batch["status"] == "paused"

    resumed = await repo.resume_batch("batch-1", user_id="user-1")
    assert resumed is not None and resumed["status"] == "queued"
    claimed = await repo.claim_items(now=now + timedelta(seconds=3), lease_owner="worker-3", lease_seconds=60, limit=10)
    assert len(claimed) == 3
    assert failed["id"] in {item["id"] for item in claimed}


@pytest.mark.asyncio
async def test_retry_item_in_running_batch_keeps_batch_schedulable(tmp_path) -> None:
    repo = await _repo(tmp_path)
    await _create(repo, count=3, max_live=3, max_running=3, max_attempts=1)
    now = datetime.now(UTC)
    failed = (await repo.claim_items(now=now, lease_owner="worker-1", lease_seconds=60, limit=1))[0]
    await repo.finalize_item(
        failed["id"],
        lease_owner="worker-1",
        succeeded=False,
        result=None,
        result_preview=None,
        result_truncated=False,
        error="permanent",
        stop_reason=None,
        token_usage=None,
        model_name="model-a",
        completed_at=now,
    )
    batch = await repo.get_batch("batch-1", user_id="user-1")
    assert batch is not None and batch["status"] == "running"

    retried = await repo.retry_item("batch-1", failed["id"], user_id="user-1")

    assert retried is not None and retried["status"] == "pending"
    batch = await repo.get_batch("batch-1", user_id="user-1")
    assert batch is not None and batch["status"] == "queued"
    claimed = await repo.claim_items(now=now + timedelta(seconds=1), lease_owner="worker-2", lease_seconds=60, limit=10)
    assert len(claimed) == 3
    assert failed["id"] in {item["id"] for item in claimed}


async def _assert_cancel_kept(repo: SubagentBatchRepository, failed: dict, now: datetime) -> None:
    items = await repo.list_items("batch-1", user_id="user-1")
    retried = next(item for item in items if item["id"] == failed["id"])
    assert retried["status"] == "failed"
    assert retried["error"] == "permanent"
    batch = await repo.get_batch("batch-1", user_id="user-1")
    assert batch is not None and batch["status"] == "cancelled"
    assert batch["completed_at"] is not None
    assert batch["counts"]["pending"] == 0
    assert await repo.claim_items(now=now, lease_owner="worker-2", lease_seconds=60, limit=10) == []


@pytest.mark.asyncio
async def test_retry_item_does_not_reopen_cancelled_batch(tmp_path) -> None:
    repo = await _repo(tmp_path)
    await _create(repo, count=3, max_live=3, max_running=3, max_attempts=1)
    now = datetime.now(UTC)
    failed = await _fail_first_item(repo, now)
    cancelled = await repo.cancel_batch("batch-1", user_id="user-1")
    assert cancelled is not None and cancelled["status"] == "cancelled"

    assert await repo.retry_item("batch-1", failed["id"], user_id="user-1") is None

    await _assert_cancel_kept(repo, failed, now + timedelta(seconds=1))


@pytest.mark.asyncio
async def test_retry_item_does_not_reopen_batch_cancelled_after_its_read(tmp_path) -> None:
    # The person still sees the batch running and the item failed, and the cancel
    # commits just before the retry gets the write lock.
    repo = await _repo(tmp_path)
    await _create(repo, count=3, max_live=3, max_running=3, max_attempts=1)
    now = datetime.now(UTC)
    failed = await _fail_first_item(repo, now)
    batch = await repo.get_batch("batch-1", user_id="user-1")
    assert batch is not None and batch["status"] == "running"
    sessions = get_session_factory()
    racing = SubagentBatchRepository(lambda: RetrySession(sessions(), before_lock=lambda: repo.cancel_batch("batch-1", user_id="user-1")))

    assert await racing.retry_item("batch-1", failed["id"], user_id="user-1") is None

    await _assert_cancel_kept(repo, failed, now + timedelta(seconds=1))


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_repository", ["sqlite", "postgres"], indirect=True)
async def test_a_cancel_during_a_retry_waits_for_it_and_then_ends_what_it_reopened(batch_repository) -> None:
    repo = batch_repository
    await _create(repo, count=3, max_live=3, max_running=3, max_attempts=1)
    now = datetime.now(UTC)
    failed = await _fail_first_item(repo, now)
    cancels = []

    async def cancel_begins():
        cancels.append(asyncio.create_task(repo.cancel_batch("batch-1", user_id="user-1")))
        done, _ = await asyncio.wait(cancels, timeout=0.3)
        assert not done, "it came between the read and the write"

    racing = SubagentBatchRepository(lambda: RetrySession(repo._sf(), after_read=cancel_begins))
    assert (await racing.retry_item("batch-1", failed["id"], user_id="user-1"))["status"] == "pending"
    assert (await asyncio.wait_for(cancels[0], 10))["status"] == "cancelled"
    assert (await item_state(repo._sf, failed["id"]))["status"] == "cancelled"
    assert await repo.claim_items(now=now + timedelta(seconds=1), lease_owner="worker-2", lease_seconds=60, limit=10) == []


@pytest.mark.asyncio
async def test_cancel_terminalizes_in_flight_items_and_fences_stale_completion(tmp_path) -> None:
    repo = await _repo(tmp_path)
    await _create(repo, count=1, max_live=1, max_running=1)
    now = datetime.now(UTC)
    claimed = (await repo.claim_items(now=now, lease_owner="worker-1", lease_seconds=60, limit=1))[0]
    assert await repo.mark_item_running(claimed["id"], lease_owner="worker-1", now=now)

    cancelled = await repo.cancel_batch("batch-1", user_id="user-1")

    assert cancelled is not None
    assert cancelled["counts"]["cancelled"] == 1
    item = (await repo.list_items("batch-1", user_id="user-1"))[0]
    assert item["status"] == "cancelled"
    assert not await repo.finalize_item(
        claimed["id"],
        lease_owner="worker-1",
        succeeded=True,
        result="late result",
        result_preview="late result",
        result_truncated=False,
        error=None,
        stop_reason=None,
        token_usage=None,
        model_name="model-a",
        completed_at=now + timedelta(seconds=1),
    )


@pytest.mark.asyncio
async def test_executor_admission_failure_requeues_without_consuming_attempt(tmp_path) -> None:
    repo = await _repo(tmp_path)
    await _create(repo, count=1, max_live=1, max_running=1)
    now = datetime.now(UTC)
    first = (await repo.claim_items(now=now, lease_owner="worker-1", lease_seconds=60, limit=1))[0]
    assert first["attempt"] == 1

    assert await repo.requeue_item_after_admission_failure(
        first["id"],
        lease_owner="worker-1",
        error="Process-wide subagent capacity is full",
        now=now,
    )
    queued = (await repo.list_items("batch-1", user_id="user-1"))[0]
    assert queued["status"] == "queued"
    assert queued["attempt"] == 0

    second = (await repo.claim_items(now=now + timedelta(seconds=1), lease_owner="worker-2", lease_seconds=60, limit=1))[0]
    assert second["attempt"] == 1


@pytest.mark.asyncio
async def test_all_failed_items_mark_batch_failed(tmp_path) -> None:
    repo = await _repo(tmp_path)
    await _create(repo, count=1, max_live=1, max_running=1, max_attempts=1)
    now = datetime.now(UTC)
    item = (await repo.claim_items(now=now, lease_owner="worker-1", lease_seconds=60, limit=1))[0]

    assert await repo.finalize_item(
        item["id"],
        lease_owner="worker-1",
        succeeded=False,
        result=None,
        result_preview=None,
        result_truncated=False,
        error="permanent",
        stop_reason=None,
        token_usage=None,
        model_name="model-a",
        completed_at=now,
    )
    batch = await repo.get_batch("batch-1", user_id="user-1")
    assert batch is not None
    assert batch["status"] == "failed"


@pytest.mark.asyncio
async def test_public_projections_omit_execution_context_and_full_results(tmp_path) -> None:
    repo = await _repo(tmp_path)
    created = await _create(repo, count=1, max_live=1, max_running=1)
    assert "execution_spec" not in created
    assert "user_id" not in created
    assert "submission_key" not in created
    assert "run_id" not in created
    assert "tool_call_id" not in created

    now = datetime.now(UTC)
    item = (await repo.claim_items(now=now, lease_owner="worker-1", lease_seconds=60, limit=1))[0]
    assert await repo.finalize_item(
        item["id"],
        lease_owner="worker-1",
        succeeded=True,
        result="full private result",
        result_preview="preview",
        result_truncated=False,
        error=None,
        stop_reason=None,
        token_usage=None,
        model_name="model-a",
        completed_at=now,
    )

    public_batch = await repo.get_batch("batch-1", user_id="user-1")
    assert public_batch is not None
    assert "execution_spec" not in public_batch
    public_item = (await repo.list_items("batch-1", user_id="user-1"))[0]
    assert public_item["result_preview"] == "preview"
    assert "result" not in public_item
    assert "lease_owner" not in public_item
    export_item = (await repo.list_items("batch-1", user_id="user-1", include_result=True))[0]
    assert export_item["result"] == "full private result"


@pytest.mark.asyncio
async def test_item_list_selects_only_the_heavy_columns_it_returns(tmp_path) -> None:
    # The workspace polls this list every 2 s. Selecting whole rows decoded
    # every full report and evidence artifact only to return their previews.
    repo = await _repo(tmp_path)
    await _create(repo, count=1)
    statements = []
    sync_engine = get_engine().sync_engine
    listener = lambda *args, **kwargs: statements.append(args[2])  # noqa: E731
    event.listen(sync_engine, "before_cursor_execute", listener)
    try:
        public_items = await repo.list_items("batch-1", user_id="user-1")
        full_items = await repo.list_items("batch-1", user_id="user-1", include_result=True, include_prompt=True)
    finally:
        event.remove(sync_engine, "before_cursor_execute", listener)

    item_columns = [set(re.findall(r"subagent_batch_items\.(\w+)", statement)) for statement in statements if "FROM subagent_batch_items" in statement]
    heavy_columns = {"prompt", "result", "result_artifact"}
    assert len(item_columns) == 2
    assert not heavy_columns & item_columns[0]
    assert heavy_columns <= item_columns[1]
    assert "result_preview" in public_items[0]
    assert full_items[0]["prompt"] == "Process 0"
    assert full_items[0]["result"] is None


@pytest.mark.asyncio
async def test_create_independent_batch_counts_pending_items_without_autoflush(tmp_path) -> None:
    await init_engine_from_config(DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path)))
    session_factory = async_sessionmaker(get_engine(), autoflush=False, expire_on_commit=False)
    repo = SubagentBatchRepository(session_factory)

    created = await _create(repo, count=1)
    stored = await repo.get_batch(created["id"], user_id="user-1")

    assert stored is not None
    assert created["counts"]["pending"] == stored["counts"]["pending"] == 1


@pytest.mark.asyncio
async def test_duplicate_submission_key_returns_original_batch(tmp_path) -> None:
    repo = await _repo(tmp_path)
    original = await _create(repo, count=1)
    duplicate = await repo.create_batch(
        batch_id="batch-2",
        user_id="user-1",
        thread_id="thread-1",
        run_id="run-1",
        tool_call_id="call-1",
        submission_key="run-1:call-1",
        title="Duplicate retry",
        subagent_type="general-purpose",
        items=[{"key": "different", "prompt": "Must not be inserted"}],
        max_live_items=1,
        max_running_items=1,
        max_attempts=2,
        execution_spec={"subagent_config": {"name": "general-purpose", "description": "test"}},
    )

    assert duplicate["id"] == original["id"] == "batch-1"
    items = await repo.list_items("batch-1", user_id="user-1", include_prompt=True)
    assert items is not None
    assert [item["item_key"] for item in items] == ["item-0"]


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_repository", ["sqlite"], indirect=True)
@pytest.mark.parametrize("winner_status", ["running", "succeeded", "failed"])
async def test_stale_retry_preserves_new_attempt_and_continuation(batch_repository, winner_status):
    repo = batch_repository
    await _create(repo, count=1, max_attempts=1, continuation={"prompt": "Summarize"})
    failure_time = datetime.now(UTC)
    item = await _fail_first_item(repo, failure_time)
    original = await item_state(repo._sf, item["id"])
    (seen,) = await repo.list_items("batch-1", user_id="user-1", include_retry_token=True)
    assert len(await repo.claim_continuations(now=datetime.now(UTC), lease_owner="old-followup", lease_seconds=30)) == 1
    sessions = repo._sf
    before = {}

    async def advance_winner():
        assert await repo.retry_item("batch-1", item["id"], user_id="user-1") is not None
        assert not await repo.finish_continuation("batch-1", lease_owner="old-followup", status="dispatched", run_id="stale-followup")
        claimed = await repo.claim_items(now=datetime.now(UTC), lease_owner="winner", lease_seconds=60, limit=1)
        assert [row["id"] for row in claimed] == [item["id"]]
        assert await repo.mark_item_running(item["id"], lease_owner="winner", now=datetime.now(UTC))
        if winner_status != "running":
            assert await finalize_item(repo, item["id"], owner="winner", succeeded=winner_status == "succeeded", at=failure_time, error="new failure")
            assert len(await repo.claim_continuations(now=datetime.now(UTC), lease_owner="new-followup", lease_seconds=30)) == 1
        before["item"] = await item_state(sessions, item["id"])
        if winner_status == "failed":
            # The retry has exhausted the same budget at the same wall-clock time.
            for field in ("attempt", "completed_at", "updated_at"):
                assert before["item"][field] == original[field]
            assert before["item"]["error"] == "new failure"
        before["batch"] = await repo.get_batch("batch-1", user_id="user-1")
        async with sessions() as session:
            before["fence"] = dict((await session.execute(select(ExtensionExecutionLeaseRow.__table__))).mappings().one())

    stale = SubagentBatchRepository(lambda: RetrySession(sessions(), before_lock=advance_winner))
    # It names the failure the person saw; a new one at the same moment is not that one.
    assert await stale.retry_item("batch-1", item["id"], user_id="user-1", retry_token=seen["retry_token"]) is None
    assert before["item"]["status"] == winner_status
    assert await item_state(sessions, item["id"]) == before["item"]
    assert await repo.get_batch("batch-1", user_id="user-1") == before["batch"]
    async with sessions() as session:
        assert dict((await session.execute(select(ExtensionExecutionLeaseRow.__table__))).mappings().one()) == before["fence"]
    assert not await finalize_item(repo, item["id"], owner="worker-1", succeeded=True)
    if winner_status == "running":
        assert await repo.renew_item_lease(item["id"], lease_owner="winner", lease_seconds=60, now=datetime.now(UTC)) == {"valid": True, "cancel_requested": False}
    elif winner_status == "failed":
        assert await repo.retry_item("batch-1", item["id"], user_id="user-1") is not None
        assert (await item_state(sessions, item["id"]))["retry_generation"] == 2


@pytest.mark.asyncio
async def test_retry_generation_migration_preserves_legacy_failed_item(batch_repository):
    repo = batch_repository
    await _create(repo, count=1, max_attempts=1)
    item = await _fail_first_item(repo, datetime.now(UTC))
    engine = get_engine()
    backend = "postgres" if engine.dialect.name == "postgresql" else "sqlite"
    async with engine.connect() as connection:
        schema = await connection.scalar(text("SELECT current_schema()")) if backend == "postgres" else ""
    config = bootstrap._get_alembic_config(engine, postgres_schema=schema)
    revision = "0067_batch_item_retry_generation"
    await asyncio.to_thread(command.downgrade, config, "0066_brief_changed_at")
    async with engine.connect() as connection:
        columns = await connection.run_sync(lambda sync: inspect(sync).get_columns("subagent_batch_items"))
        assert all(column["name"] != "retry_generation" for column in columns)
    await asyncio.to_thread(command.upgrade, config, revision)
    async with engine.connect() as connection:
        columns = await connection.run_sync(lambda sync: inspect(sync).get_columns("subagent_batch_items"))
        generation = next(column for column in columns if column["name"] == "retry_generation")
        assert generation["nullable"] and generation["default"] is None
        assert str(generation["type"]) == "BIGINT"
    await asyncio.to_thread(command.upgrade, config, "head")
    legacy = await item_state(repo._sf, item["id"])
    assert (legacy["status"], legacy["attempt"], legacy["error"], legacy["retry_generation"]) == ("failed", 1, "permanent", None)
    retried = await repo.retry_item("batch-1", item["id"], user_id="user-1")
    assert (retried["status"], retried["attempt"]) == ("pending", 0)
    assert "retry_generation" not in retried
    assert (await item_state(repo._sf, item["id"]))["retry_generation"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_repository", ["sqlite"], indirect=True)
async def test_retry_of_another_item_preserves_running_sibling(batch_repository):
    repo = batch_repository
    await _create(repo, count=2, max_live=2, max_running=2, max_attempts=1)
    first = await _fail_first_item(repo, datetime.now(UTC))
    second = await _fail_first_item(repo, datetime.now(UTC))
    before = {}

    async def start_sibling():
        assert await repo.retry_item("batch-1", first["id"], user_id="user-1") is not None
        assert [row["id"] for row in await repo.claim_items(now=datetime.now(UTC), lease_owner="winner", lease_seconds=60, limit=1)] == [first["id"]]
        assert await repo.mark_item_running(first["id"], lease_owner="winner", now=datetime.now(UTC))
        before.update(await item_state(repo._sf, first["id"]))

    delayed = SubagentBatchRepository(lambda: RetrySession(repo._sf(), before_lock=start_sibling))
    assert (await delayed.retry_item("batch-1", second["id"], user_id="user-1"))["status"] == "pending"
    assert before["status"] == "running"
    assert await item_state(repo._sf, first["id"]) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_repository", ["postgres"], indirect=True)
async def test_retry_serializes_at_parent_before_reading_item(batch_repository, monkeypatch):
    repo = batch_repository
    await _create(repo, count=1, max_attempts=1)
    item = await _fail_first_item(repo, datetime.now(UTC))
    read, release, parent_read = asyncio.Event(), asyncio.Event(), asyncio.Event()
    tasks = []
    peer = ContextVar("peer", default=False)
    peer_pid = None
    lock_order = []
    original_get = AsyncSession.get

    async def hold_read():
        read.set()
        await asyncio.wait_for(release.wait(), 10)

    async def get(session, entity, ident, **kwargs):
        nonlocal peer_pid
        # Both hold the account, shared; only the batch keeps them apart.
        if peer.get() and entity in (SubagentBatchRow, SubagentBatchItemRow) and kwargs.get("with_for_update"):
            lock_order.append(entity)
            if entity is SubagentBatchRow:
                peer_pid = await session.scalar(text("SELECT pg_backend_pid()"))
                parent_read.set()
        return await original_get(session, entity, ident, **kwargs)

    monkeypatch.setattr(AsyncSession, "get", get)
    first = SubagentBatchRepository(lambda: RetrySession(repo._sf(), after_read=hold_read))
    try:
        tasks.append(asyncio.create_task(first.retry_item("batch-1", item["id"], user_id="user-1")))
        await asyncio.wait_for(read.wait(), 10)
        context = copy_context()
        context.run(peer.set, True)
        tasks.append(asyncio.create_task(repo.retry_item("batch-1", item["id"], user_id="user-1"), context=context))
        await asyncio.wait_for(parent_read.wait(), 10)
        async with asyncio.timeout(10):
            while True:
                async with repo._sf() as session:
                    waiting = await session.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE pid=:pid AND wait_event_type='Lock' AND query LIKE 'SELECT subagent_batches.%'"), {"pid": peer_pid})
                if waiting:
                    break
                await asyncio.sleep(0.01)
        assert lock_order == [SubagentBatchRow]
        release.set()
        accepted, duplicate = await asyncio.wait_for(asyncio.gather(*tasks), 10)
        assert accepted["status"] == "pending"
        assert duplicate is None
        assert lock_order == [SubagentBatchRow, SubagentBatchItemRow]
    finally:
        release.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_repository", ["sqlite"], indirect=True)
@pytest.mark.parametrize("after_write", [False, True], ids=["after-read", "after-write"])
async def test_cancelled_retry_rolls_back_and_allows_next_request(batch_repository, after_write):
    repo = batch_repository
    await _create(repo, count=1, max_attempts=1)
    item = await _fail_first_item(repo, datetime.now(UTC))
    before = await item_state(repo._sf, item["id"])
    reached, release = asyncio.Event(), asyncio.Event()

    async def hold():
        reached.set()
        await asyncio.wait_for(release.wait(), 10)

    racing = SubagentBatchRepository(lambda: RetrySession(repo._sf(), after_read=None if after_write else hold, after_write=hold if after_write else None))
    task = asyncio.create_task(racing.retry_item("batch-1", item["id"], user_id="user-1"))
    try:
        await asyncio.wait_for(reached.wait(), 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await item_state(repo._sf, item["id"]) == before
        assert await repo.retry_item("batch-1", item["id"], user_id="user-1") is not None
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_item_token_usage_splits_an_attempt_by_model(tmp_path) -> None:
    repo = await _repo(tmp_path)
    await _create(repo, count=1, max_live=1, max_running=1)
    now = datetime.now(UTC)
    item = (await repo.claim_items(now=now, lease_owner="worker-1", lease_seconds=60, limit=1))[0]
    attempt = {
        "input_tokens": 110,
        "output_tokens": 22,
        "total_tokens": 132,
        "cache_read_tokens": 60,
        "by_model": {
            "model-a": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120, "cache_read_tokens": 60},
            "summary-model": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
        },
    }
    await _finalize(repo, item["id"], "worker-1", succeeded=True, token_usage=attempt, at=now)

    usage = await repo.list_item_token_usage(user_id="user-1")
    assert [(entry["model_name"], entry["total_tokens"], entry["cache_read_tokens"]) for entry in usage] == [("model-a", 120, 60), ("summary-model", 12, 0)]
    stored = (await repo.list_items("batch-1", user_id="user-1"))[0]["token_usage"]
    assert "by_model" not in stored
    assert stored["cache_read_tokens"] == 60


@pytest.mark.asyncio
async def test_item_usage_accepts_current_thread_visibility_for_console_reads(tmp_path):
    from deerflow.persistence.subagent_batches.model import SubagentBatchRow

    repo = await _repo(tmp_path)
    await _create(repo, count=1)
    now = datetime.now(UTC)
    (item,) = await repo.claim_items(now=now, lease_owner="worker", lease_seconds=60, limit=1)
    await _finalize(repo, item["id"], "worker", succeeded=True, token_usage={"total_tokens": 12}, at=now)
    assert await repo.list_item_token_usage(user_id="user-1", thread_visibility=SubagentBatchRow.thread_id == "retained-but-unreadable") == []
    visible = await repo.list_item_token_usage(user_id="user-1", thread_visibility=SubagentBatchRow.thread_id == "thread-1")
    assert [row["total_tokens"] for row in visible] == [12]


@pytest.mark.asyncio
async def test_manual_retry_clears_the_interruption_even_if_the_next_lease_expires(batch_repository):
    repo = batch_repository
    await _create(repo, count=1, max_attempts=1)
    now = datetime.now(UTC)
    (first,) = await repo.claim_items(now=now, lease_owner="first", lease_seconds=30, limit=1)
    assert await repo.finalize_item(
        first["id"],
        lease_owner="first",
        succeeded=False,
        result=None,
        result_preview=None,
        result_truncated=False,
        error="Timed out",
        stop_reason="model_stream_interrupted",
        token_usage={"input_tokens": 5, "output_tokens": 2, "total_tokens": 7},
        model_name="model-a",
        completed_at=now,
    )
    assert await repo.retry_item("batch-1", first["id"], user_id="other") is None
    (failed,) = await repo.list_items("batch-1", user_id="user-1", include_retry_token=True)
    assert failed["stop_reason"] == "model_stream_interrupted"
    assert await repo.retry_item("batch-1", first["id"], user_id="user-1") is None
    assert await repo.retry_item("batch-1", first["id"], user_id="user-1", confirm_interruption=True) is None
    assert await repo.retry_item("batch-1", first["id"], user_id="other", retry_token=failed["retry_token"], confirm_interruption=True) is None

    reset = await repo.retry_item("batch-1", first["id"], user_id="user-1", retry_token=failed["retry_token"], confirm_interruption=True)
    (next_attempt,) = await repo.claim_items(now=now + timedelta(seconds=1), lease_owner="second", lease_seconds=30, limit=1)
    assert not await repo.claim_items(now=now + timedelta(minutes=1), lease_owner="third", lease_seconds=30, limit=1)
    (expired,) = await repo.list_items("batch-1", user_id="user-1")
    assert expired["status"] == "failed" and "lease expired" in expired["error"]
    for row in (reset, next_attempt, expired):
        assert row["stop_reason"] is None
        assert row["token_usage"]["total_tokens"] == 7


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["restart", "failed_hook", "delivery", "ordinary_error", "ordinary_delivery", "no_followup", "older_row", "older_claim"])
async def test_source_interruption_survives_missing_completion_hook(batch_repository, ending):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.subagent_batches.continuation import BatchContinuations
    from deerflow.persistence.run.model import RunRow
    from deerflow.persistence.run.sql import RunRepository
    from deerflow.runtime import RunManager, RunStatus

    repo = batch_repository
    runs = RunRepository(repo._sf)
    manager = RunManager(store=runs)
    source = await manager.create("thread-1", user_id="user-1")
    await manager.set_status(source.run_id, RunStatus.running)
    await _create(repo, run_id=source.run_id, continuation=None if ending == "no_followup" else {"prompt": "Summarize the results"})
    now = datetime.now(UTC)
    existing = (await repo.claim_items(now=now, lease_owner="first", lease_seconds=60, limit=1))[0]
    reason = "model_stream_interrupted"
    status = RunStatus.success
    if ending in ("delivery", "ordinary_delivery"):
        if ending == "delivery":
            source.source_hard_stop = reason
        status, reason = RunStatus.error, "artifact_delivery_incomplete"
    elif ending == "ordinary_error":
        status, reason = RunStatus.error, None
    if ending in ("older_row", "older_claim"):
        # An earlier writer committed the source but never called its hook.
        async with repo._sf.begin() as session:
            row = await session.get(RunRow, source.run_id)
            row.status, row.stop_reason = status.value, reason
    else:
        await manager.set_status(source.run_id, status, stop_reason=reason)
    saved = await runs.get(source.run_id, user_id="user-1")
    assert (saved["status"], saved["stop_reason"]) == (status.value, reason)
    if ending == "failed_hook":
        state = SimpleNamespace(subagent_batch_repo=repo, checkpointer=SimpleNamespace(aget_tuple=AsyncMock(return_value=None)), subagent_batch_service=SimpleNamespace(cancel_batch=AsyncMock(side_effect=OSError("temporary outage"))))
        await BatchContinuations(SimpleNamespace(state=state)).source_finished(source)
        state.subagent_batch_service.cancel_batch.assert_awaited_once()
    # Another worker can own an item already leased before the source stopped.
    fresh = SubagentBatchRepository(repo._sf)
    stopped = ending in {"restart", "failed_hook", "delivery", "older_row", "older_claim"}
    if ending != "older_claim":
        renewed = await fresh.renew_item_lease(existing["id"], lease_owner="first", lease_seconds=60, now=now)
        assert renewed["valid"] is not stopped
    # Include expired work as well as queued work at the next scheduler pass.
    claimed = await fresh.claim_items(now=now + timedelta(minutes=4), lease_owner="next", lease_seconds=60, limit=3)
    batch = await fresh.get_batch("batch-1", user_id="user-1")
    assert bool(claimed) is not stopped
    if stopped:
        assert (batch["status"], batch["continuation_status"], batch["counts"]["cancelled"]) == ("cancelled", "cancelled", 4)


@pytest.mark.asyncio
async def test_rejected_terminal_write_keeps_batch_and_source_together(batch_repository, monkeypatch):
    from deerflow.persistence.run.sql import RunRepository
    from deerflow.persistence.subagent_batches import sql
    from deerflow.runtime.runs.terminal import TerminalWriteFailure

    repo = batch_repository
    runs = RunRepository(repo._sf)
    await runs.put("run-1", thread_id="thread-1", user_id="user-1", status="running", owner_worker_id="gateway")
    await _create(repo, continuation={"prompt": "Summarize"})
    source = await runs.get("run-1", user_id="user-1")
    terminal = dict(owner_worker_id="gateway", expected_change_seq=source["change_seq"], expected_status="running", expected_cancel_action=None, require_lease=False, status="success", stop_reason="model_stream_interrupted")
    cancel = sql.cancel_stopped_source_batches

    async def rolled_back(*args, **kwargs):
        await cancel(*args, **kwargs)
        raise OSError("temporary failure before commit")

    with monkeypatch.context() as patch:
        patch.setattr(sql, "cancel_stopped_source_batches", rolled_back)
        with pytest.raises(TerminalWriteFailure):
            await runs.finalize_owned("run-1", **terminal)
    assert (await runs.get("run-1", user_id="user-1"))["status"] == "running"
    pending = await repo.get_batch("batch-1", user_id="user-1")
    assert (pending["continuation_status"], pending["counts"]["pending"]) == ("pending", 4)
    assert await runs.finalize_owned("run-1", **terminal)
    assert (await repo.get_batch("batch-1", user_id="user-1"))["counts"]["cancelled"] == 4


async def _older_writer_stops(repo, *names):
    """Commit only the source's hard stop, as a writer without the atomic cancellation did."""
    async with repo._sf.begin() as session:
        await session.execute(update(RunRow).where(RunRow.run_id.in_([f"run-{name}" for name in names])).values(status="success", stop_reason="model_stream_interrupted"))


async def _follow_up_jobs(repo, claim, *names):
    """Create one follow-up job per source, oldest first, ready for this kind of claim."""
    runs = RunRepository(repo._sf)
    for name in names:
        await runs.put(f"run-{name}", thread_id=f"thread-{name}", user_id="owner", status="running", owner_worker_id="gateway")
        await _create_named(repo, [{"key": "a", "prompt": "Read"}], batch_id=name, thread_id=f"thread-{name}", run_id=f"run-{name}", submission_key=name, continuation={"prompt": "Summarize"})
    if claim == "continuations":
        now = datetime.now(UTC)
        items = await repo.claim_items(now=now, lease_owner="worker", lease_seconds=60, limit=len(names))
        for offset, item in enumerate(items):
            assert await finalize_item(repo, item["id"], owner="worker", succeeded=True, at=now + timedelta(milliseconds=offset))


async def _claim(repo, claim, *, limit=1):
    rows = await getattr(repo, f"claim_{claim}")(now=datetime.now(UTC), lease_owner="next", lease_seconds=60, limit=limit)
    return [row["batch"]["id"] if claim == "items" else row["id"] for row in rows]


async def _job_state(repo, name):
    batch = await repo.get_batch(name, user_id="owner")
    return batch["status"], batch["continuation_status"], [item["status"] for item in await repo.list_items(name, user_id="owner")]


def _waiting_state(claim):
    return ("queued", "pending", ["pending"]) if claim == "items" else ("completed", "pending", ["succeeded"])


def _cancelled_state(claim):
    return ("cancelled", "cancelled", ["cancelled"]) if claim == "items" else ("completed", "cancelled", ["succeeded"])


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_repository", ["postgres"], indirect=True)
@pytest.mark.parametrize("claim", ["items", "continuations"])
@pytest.mark.parametrize("unlocked", ["after-claim", "before-selection"])
async def test_locked_stopped_work_neither_stalls_nor_joins_a_claim(batch_repository, monkeypatch, claim, unlocked):
    from deerflow.persistence.subagent_batches import sql

    repo = batch_repository
    await _follow_up_jobs(repo, claim, "stopped", "healthy")
    await _older_writer_stops(repo, "stopped")
    cancel = sql.cancel_stopped_source_batches
    async with repo._sf() as peer:
        await peer.get(SubagentBatchRow, "stopped", with_for_update=True)

        async def cleanup(*args, **kwargs):
            await cancel(*args, **kwargs)
            if unlocked == "before-selection":
                # Cleanup missed this row, but the selection can now lock it.
                await peer.rollback()

        with monkeypatch.context() as patch:
            patch.setattr(sql, "cancel_stopped_source_batches", cleanup)
            assert await asyncio.wait_for(_claim(repo, claim), 10) == ["healthy"]
        assert await _job_state(repo, "stopped") == _waiting_state(claim)
    assert await _claim(repo, claim, limit=2) == []
    assert await _job_state(repo, "stopped") == _cancelled_state(claim)


@pytest.mark.asyncio
@pytest.mark.parametrize("claim", ["items", "continuations"])
async def test_source_stop_after_selection_refuses_the_claim_write(batch_repository, monkeypatch, claim):
    repo = batch_repository
    await _follow_up_jobs(repo, claim, "stopped", "healthy")
    execute = AsyncSession.execute
    table = "subagent_batch_items" if claim == "items" else "subagent_batches"
    stopped = False

    async def stop_before_first_write(session, statement, *args, **kwargs):
        nonlocal stopped
        if not stopped and getattr(statement, "is_update", False) and statement.table.name == table:
            stopped = True
            await _older_writer_stops(repo, "stopped")
        return await execute(session, statement, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "execute", stop_before_first_write)
    assert await asyncio.wait_for(_claim(repo, claim, limit=2), 10) == ["healthy"]
    assert stopped
    assert await _claim(repo, claim, limit=2) == []
    assert await _job_state(repo, "stopped") == _cancelled_state(claim)


@pytest.mark.asyncio
@pytest.mark.parametrize("claim", ["items", "continuations"])
async def test_failed_claim_rolls_back_stopped_source_cleanup(batch_repository, claim):
    repo = batch_repository
    await _follow_up_jobs(repo, claim, "stopped", "healthy")
    await _older_writer_stops(repo, "stopped")
    session = repo._sf()

    def fail_commit(sync_session):
        sync_session.flush()
        raise OSError("commit failed")

    event.listen(session.sync_session, "before_commit", fail_commit)
    with pytest.raises(OSError, match="commit failed"):
        await _claim(SubagentBatchRepository(lambda: session), claim)
    for name in ("stopped", "healthy"):
        assert await _job_state(repo, name) == _waiting_state(claim)
    assert await _claim(repo, claim, limit=2) == ["healthy"]
    assert await _job_state(repo, "stopped") == _cancelled_state(claim)


async def _wait_until_blocked(repo, task, *, by):
    """Return the backend that waits for a row lock behind one of these backends."""
    async with asyncio.timeout(10):
        while True:
            assert not task.done()
            # Activity is cached for a transaction, so each look needs a new one.
            async with repo._sf() as observer:
                pid = await observer.scalar(select(column("pid")).select_from(text("pg_stat_activity")).where(text("pid <> ALL(:by) AND pg_blocking_pids(pid) && :by").bindparams(bindparam("by", by, ARRAY(Integer)))))
            if pid is not None:
                return pid
            await asyncio.sleep(0.01)


def _hard_stop(runs, source):
    return runs.finalize_owned(
        source["run_id"],
        owner_worker_id="gateway",
        expected_change_seq=source["change_seq"],
        expected_status="running",
        expected_cancel_action=None,
        require_lease=False,
        status="success",
        stop_reason="model_stream_interrupted",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_repository", ["postgres"], indirect=True)
async def test_terminal_write_waits_for_a_locked_follow_up(batch_repository):
    repo = batch_repository
    await _follow_up_jobs(repo, "items", "stopped")
    runs = RunRepository(repo._sf)
    source = await runs.get("run-stopped", user_id="owner")
    async with repo._sf() as peer:
        await peer.get(SubagentBatchRow, "stopped", with_for_update=True)
        peer_pid = await peer.scalar(text("SELECT pg_backend_pid()"))
        terminal = asyncio.create_task(_hard_stop(runs, source))
        try:
            await _wait_until_blocked(repo, terminal, by=[peer_pid])
            assert (await runs.get("run-stopped", user_id="owner"))["status"] == "running"
            await peer.rollback()
            assert await asyncio.wait_for(terminal, 10)
        finally:
            await peer.rollback()
            await asyncio.gather(terminal, return_exceptions=True)
    assert (await runs.get("run-stopped", user_id="owner"))["stop_reason"] == "model_stream_interrupted"
    assert await _job_state(repo, "stopped") == _cancelled_state("items")


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_repository", ["postgres"], indirect=True)
async def test_suppression_and_terminal_write_lock_batches_in_one_order(batch_repository):
    repo = batch_repository
    runs = RunRepository(repo._sf)
    await runs.put("run", thread_id="thread", user_id="owner", status="running", owner_worker_id="gateway")
    for name in ("a", "b"):
        await _create_named(repo, [{"key": "a", "prompt": "Read"}], batch_id=name, submission_key=name, continuation={"prompt": "Summarize"})
    # Only the later ID has finished, so completion order reverses ID order.
    async with repo._sf.begin() as session:
        await session.execute(update(SubagentBatchRow).where(SubagentBatchRow.id == "b").values(status="completed", completed_at=datetime.now(UTC)))
    source = await runs.get("run", user_id="owner")
    tasks = []
    async with repo._sf() as peer:
        await peer.get(SubagentBatchRow, "b", with_for_update=True)
        peer_pid = await peer.scalar(text("SELECT pg_backend_pid()"))
        try:
            tasks.append(asyncio.create_task(repo.suppress_thread_continuations("thread")))
            suppression_pid = await _wait_until_blocked(repo, tasks[0], by=[peer_pid])
            tasks.append(asyncio.create_task(_hard_stop(runs, source)))
            await _wait_until_blocked(repo, tasks[1], by=[peer_pid, suppression_pid])
            await peer.rollback()
            assert await asyncio.wait_for(asyncio.gather(*tasks), 10) == [None, True]
        finally:
            await peer.rollback()
            await asyncio.gather(*tasks, return_exceptions=True)
    assert (await runs.get("run", user_id="owner"))["stop_reason"] == "model_stream_interrupted"
    for name in ("a", "b"):
        assert (await repo.get_batch(name, user_id="owner"))["continuation_status"] == "suppressed"


@pytest.mark.asyncio
async def test_provider_backoff_migration_keeps_dependencies_and_refuses_pending_delays(batch_repository):
    await _create(batch_repository, count=2)
    engine = get_engine()
    previous = "0074_answer_history"
    async with engine.begin() as conn:
        schema = await conn.scalar(text("SELECT current_schema()")) if engine.dialect.name == "postgresql" else ""
        first, second = (await conn.scalars(text("SELECT id FROM subagent_batch_items ORDER BY id"))).all()
        await conn.execute(text("INSERT INTO subagent_batch_dependencies (item_id, prerequisite_id) VALUES (:second, :first)"), {"first": first, "second": second})
    config = bootstrap._get_alembic_config(engine, postgres_schema=schema)
    await asyncio.to_thread(command.downgrade, config, previous)
    async with engine.connect() as conn:
        columns = await conn.run_sync(lambda sync: inspect(sync).get_columns("subagent_batch_items"))
        assert not {"provider_retries", "not_before"}.intersection(c["name"] for c in columns)
        assert (await conn.execute(text("SELECT item_id, prerequisite_id FROM subagent_batch_dependencies"))).all() == [(second, first)]
    await asyncio.to_thread(command.upgrade, config, "head")
    async with engine.begin() as conn:
        assert (await conn.execute(text("SELECT provider_retries, not_before FROM subagent_batch_items"))).all() == [(0, None), (0, None)]
        await conn.execute(text("UPDATE subagent_batch_items SET provider_retries=1, not_before=CURRENT_TIMESTAMP WHERE id=:first"), {"first": first})
    with pytest.raises(RuntimeError, match="provider backoff"):
        await asyncio.to_thread(command.downgrade, config, previous)
    async with engine.begin() as conn:
        assert await conn.scalar(text("SELECT provider_retries FROM subagent_batch_items WHERE id=:first"), {"first": first}) == 1
        await conn.execute(text("UPDATE subagent_batch_items SET not_before=NULL"))
    # A due item moved to the queue still has a finite provider retry budget.
    with pytest.raises(RuntimeError, match="provider backoff"):
        await asyncio.to_thread(command.downgrade, config, previous)
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE subagent_batch_items SET provider_retries=0"))
        await conn.execute(SubagentBatchRow.__table__.update().values(status="paused", execution_spec={"_provider_unavailable_pause_reason": "Provider unavailable"}))
    with pytest.raises(RuntimeError, match="provider backoff"):
        await asyncio.to_thread(command.downgrade, config, previous)


async def _provider_failure(repo, item, now, *, kind="outage", owner="worker", **evidence):
    return await repo.finalize_item(
        item["id"],
        lease_owner=owner,
        succeeded=False,
        result=None,
        result_preview=None,
        result_truncated=False,
        error="Provider unavailable",
        stop_reason=evidence.pop("stop_reason", None),
        token_usage={"total_tokens": 7},
        model_name="model-a",
        completed_at=now,
        provider_failure=kind,
        **evidence,
    )


async def _claim_ready(repo, now, *, limit=1, owner="worker"):
    return await repo.claim_items(now=now, lease_owner=owner, lease_seconds=60, limit=limit)


@pytest.mark.asyncio
async def test_provider_wait_frees_a_slot_and_cannot_outlive_the_retry_budget(batch_repository):
    repo = batch_repository
    await _create(repo, count=2, max_live=1, max_running=1, max_attempts=1)
    now = datetime.now(UTC)
    (first,) = await _claim_ready(repo, now)
    assert await _provider_failure(repo, first, now, kind="rate_limit", before_tool_dispatch=True)
    (second,) = await _claim_ready(repo, now)
    assert second["id"] != first["id"]
    assert await finalize_item(repo, second["id"], owner="worker", at=now, succeeded=True)

    for retry, wait in enumerate([30, 60, 120, 240, 480, 960, *([1800] * 6)], start=1):
        state = await item_state(repo._sf, first["id"])
        assert (state["status"], state["attempt"], state["provider_retries"]) == ("pending", 0, retry)
        assert state["started_at"] is state["lease_owner"] is state["lease_expires_at"] is None
        now += timedelta(seconds=wait)
        assert state["not_before"].replace(tzinfo=UTC) == now
        repo = SubagentBatchRepository(repo._sf)
        assert await _claim_ready(repo, now - timedelta(microseconds=1)) == []
        (item,) = await _claim_ready(repo, now, owner=f"retry-{retry}")
        assert (item["id"], item["attempt"]) == (first["id"], 1)
        assert (await item_state(repo._sf, item["id"]))["not_before"] is None
        assert await _provider_failure(repo, item, now, owner=f"retry-{retry}", kind="rate_limit", before_tool_dispatch=True)

    state = await item_state(repo._sf, first["id"])
    assert (state["status"], state["attempt"], state["not_before"]) == ("failed", 1, None)
    assert await _claim_ready(repo, now + timedelta(days=1)) == []
    assert await repo.retry_item("batch-1", first["id"], user_id="user-1")
    reset = await item_state(repo._sf, first["id"])
    assert (reset["attempt"], reset["provider_retries"], reset["not_before"]) == (0, 0, None)
    (again,) = await _claim_ready(repo, now)
    assert await finalize_item(repo, again["id"], owner="worker", at=now, succeeded=True)
    usage = await repo.list_item_token_usage(user_id="user-1")
    assert [(entry["model_name"], entry["total_tokens"]) for entry in usage] == [("model-a", 7)] * 13


@pytest.mark.asyncio
async def test_provider_pause_counts_outages_across_rate_limits_and_keeps_delays_after_resume(batch_repository):
    repo = batch_repository
    await _create(repo, count=4, max_live=1, max_attempts=1)
    now = datetime.now(UTC)
    for index, kind in enumerate(("outage", "outage", "rate_limit", "outage")):
        (item,) = await _claim_ready(repo, now)
        assert item["item_key"] == f"item-{index}"
        assert await _provider_failure(repo, item, now, kind=kind, before_tool_dispatch=True)

    paused = await repo.get_batch("batch-1", user_id="user-1")
    assert (paused["status"], paused["counts"]["pending"]) == ("paused", 4)
    assert paused["pause_reason_code"] == "provider_unavailable"
    assert paused["pause_reason"] == "Provider unavailable after 3 consecutive subagent item failures. Resume after the model endpoint recovers."
    assert "execution_spec" not in paused
    assert all({"not_before", "provider_retries"}.isdisjoint(row) for row in await repo.list_items("batch-1", user_id="user-1"))
    assert await repo.resume_batch("batch-1", user_id="other") is None
    due = now + timedelta(seconds=30)
    assert await _claim_ready(repo, due) == []
    resumed = await repo.resume_batch("batch-1", user_id="user-1")
    assert "pause_reason_code" not in resumed
    assert resumed["status"] == "queued" and "pause_reason" not in resumed
    assert await _claim_ready(repo, due - timedelta(seconds=1)) == []
    (again,) = await _claim_ready(repo, due)
    assert (again["item_key"], again["attempt"]) == ("item-0", 1)
    assert await _provider_failure(repo, again, due, before_tool_dispatch=True)
    state = await item_state(repo._sf, again["id"])
    assert state["not_before"].replace(tzinfo=UTC) == due + timedelta(seconds=60)
    batch = await repo.get_batch("batch-1", user_id="user-1")
    assert batch["status"] == "running" and batch["counts"]["queued"] == 0


@pytest.mark.asyncio
async def test_provider_failure_after_dispatch_or_without_proof_never_retries_and_pauses_followup(batch_repository):
    repo = batch_repository
    await _create(repo, count=4, max_live=4, max_running=4, max_attempts=3, continuation={"prompt": "Summarize"})
    now = datetime.now(UTC)
    first, second, third, last = await _claim_ready(repo, now, limit=4)
    assert await _provider_failure(repo, first, now)
    assert await _provider_failure(repo, second, now, before_tool_dispatch=False)
    assert await _provider_failure(repo, third, now, kind="rate_limit", before_tool_dispatch=True, stop_reason="model_stream_interrupted")
    assert await _provider_failure(repo, last, now)
    for row in await repo.list_items("batch-1", user_id="user-1"):
        assert (row["status"], row["attempt"], row["token_usage"]["total_tokens"]) == ("failed", 1, 7)
    paused = await repo.get_batch("batch-1", user_id="user-1")
    assert paused["status"] == "paused" and paused["completed_at"] is None
    assert await repo.claim_continuations(now=now, lease_owner="next", lease_seconds=60) == []
    resumed = await repo.resume_batch("batch-1", user_id="user-1")
    assert resumed["status"] == "failed" and "pause_reason" not in resumed
    assert await _claim_ready(repo, now + timedelta(days=1)) == []
    assert len(await repo.claim_continuations(now=now, lease_owner="next", lease_seconds=60)) == 1


@pytest.mark.asyncio
async def test_provider_outage_pause_survives_a_late_success_and_concurrent_finalizers(batch_repository, monkeypatch):
    repo = batch_repository
    await _create(repo, count=4, max_live=4, max_running=4)
    now = datetime.now(UTC)
    *items, last = await _claim_ready(repo, now, limit=4)
    if get_engine().dialect.name == "sqlite":
        # All three have read the same unprotected parent before the first write.
        barrier = asyncio.Barrier(3)
        original = repo._owned_item_for_update

        async def read(*args, **kwargs):
            rows = await original(*args, **kwargs)
            await asyncio.wait_for(barrier.wait(), 10)
            return rows

        monkeypatch.setattr(repo, "_owned_item_for_update", read)
    results = await asyncio.gather(*(_provider_failure(repo, item, now, before_tool_dispatch=True) for item in items), return_exceptions=True)
    assert results == [True] * 3
    peer = SubagentBatchRepository(repo._sf)
    assert await finalize_item(peer, last["id"], owner="worker", at=now, succeeded=True)
    assert (await repo.get_batch("batch-1", user_id="user-1"))["pause_reason"]
    assert await _claim_ready(peer, now + timedelta(days=1)) == []


@pytest.mark.asyncio
async def test_provider_wait_rejects_stale_owner_and_cancel_clears_delay_for_downgrade(batch_repository):
    repo = batch_repository
    await _create(repo, count=1, max_attempts=2)
    now = datetime.now(UTC)
    (item,) = await _claim_ready(repo, now, owner="stale")
    later = now + timedelta(seconds=61)
    (replacement,) = await _claim_ready(repo, later)
    before = await item_state(repo._sf, item["id"])
    assert not await _provider_failure(repo, item, now, owner="stale", before_tool_dispatch=True)
    assert await item_state(repo._sf, item["id"]) == before
    assert await _provider_failure(repo, replacement, later, before_tool_dispatch=True)
    delayed = await item_state(repo._sf, item["id"])
    assert delayed["attempt"] == 1 and delayed["not_before"] is not None
    assert await repo.cancel_batch("batch-1", user_id="user-1")
    assert not await _provider_failure(repo, replacement, later, before_tool_dispatch=True)
    cancelled = await item_state(repo._sf, item["id"])
    assert (cancelled["status"], cancelled["not_before"], cancelled["provider_retries"]) == ("cancelled", None, 0)
    assert cancelled["token_usage"]["total_tokens"] == 7
    engine = get_engine()
    async with engine.connect() as conn:
        schema = await conn.scalar(text("SELECT current_schema()")) if engine.dialect.name == "postgresql" else ""
    config = bootstrap._get_alembic_config(engine, postgres_schema=schema)
    await asyncio.to_thread(command.downgrade, config, "0074_answer_history")
    await asyncio.to_thread(command.upgrade, config, "head")
    assert (await item_state(repo._sf, item["id"]))["status"] == "cancelled"


@pytest.mark.asyncio
@pytest.mark.parametrize("succeeded", [True, False], ids=["success", "ordinary-failure"])
async def test_an_ordinary_outcome_ends_the_outage_streak_and_the_items_wait(batch_repository, succeeded):
    repo = batch_repository
    await _create(repo, count=5, max_live=5, max_running=1, max_attempts=2)
    now = datetime.now(UTC)
    for _ in range(2):
        (item,) = await _claim_ready(repo, now)
        assert await _provider_failure(repo, item, now, before_tool_dispatch=True)
    due = now + timedelta(seconds=30)
    (retry,) = await _claim_ready(repo, due)
    assert (retry["item_key"], retry["attempt"]) == ("item-0", 1)
    assert await finalize_item(repo, retry["id"], owner="worker", at=due, succeeded=succeeded)
    ended = await item_state(repo._sf, retry["id"])
    assert (ended["status"], ended["not_before"], ended["provider_retries"]) == ("succeeded" if succeeded else "queued", None, 0)

    # Only a third outage in a row pauses the batch. An ordinary failure keeps
    # its usual timing, so that item comes back on the next claim.
    for outages, key in enumerate(("item-1", "item-2", "item-3") if succeeded else ("item-0", "item-1", "item-2"), start=1):
        (item,) = await _claim_ready(repo, due)
        assert item["item_key"] == key
        assert await _provider_failure(repo, item, due, before_tool_dispatch=True)
        batch = await repo.get_batch("batch-1", user_id="user-1")
        assert batch["status"] == ("paused" if outages == 3 else "running")


@pytest.mark.asyncio
async def test_due_provider_retries_share_the_live_window(batch_repository):
    repo = batch_repository
    await _create(repo, count=5, max_live=1, max_running=1)
    now = datetime.now(UTC)
    waiting = []
    for offset in range(5):
        at = now + timedelta(seconds=offset)
        (item,) = await _claim_ready(repo, at)
        waiting.append(item["id"])
        assert await _provider_failure(repo, item, at, kind="rate_limit", before_tool_dispatch=True)
    assert len(set(waiting)) == 5
    assert await _claim_ready(repo, now + timedelta(seconds=29), limit=5) == []

    # All five waits have expired, but only one retry at a time can go live.
    due = now + timedelta(seconds=36)
    for index, item_id in enumerate(waiting):
        (retry,) = await _claim_ready(repo, due, limit=5)
        assert (retry["id"], retry["attempt"]) == (item_id, 1)
        counts = (await repo.get_batch("batch-1", user_id="user-1"))["counts"]
        assert (counts["pending"], counts["queued"], counts["leased"]) == (4 - index, 0, 1)
        assert await finalize_item(repo, item_id, owner="worker", at=due, succeeded=True)


@pytest.mark.asyncio
async def test_a_cancel_during_a_provider_failure_wins_over_the_wait(batch_repository):
    repo = batch_repository
    await _create(repo, count=2, max_live=2)
    now = datetime.now(UTC)
    (first,) = await _claim_ready(repo, now)
    assert await _provider_failure(repo, first, now, before_tool_dispatch=True)
    due = now + timedelta(seconds=30)
    (retry,) = await _claim_ready(repo, due)
    assert retry["id"] == first["id"]
    # The worker still owns the lease when the item's cancellation lands.
    async with repo._sf() as session:
        (await session.get(SubagentBatchItemRow, retry["id"])).cancel_requested_at = due
        await session.commit()
    assert await _provider_failure(repo, retry, due, before_tool_dispatch=True)

    ended = await item_state(repo._sf, retry["id"])
    assert (ended["status"], ended["not_before"], ended["provider_retries"]) == ("cancelled", None, 0)
    assert ended["token_usage"]["total_tokens"] == 14
    async with repo._sf() as session:
        assert (await session.get(SubagentBatchRow, "batch-1")).execution_spec["_provider_unavailable_streak"] == 1
    (other,) = await _claim_ready(repo, due + timedelta(days=1), limit=2)
    assert other["id"] != first["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("max_live", [1, 2], ids=["promotion", "claim"])
async def test_provider_retries_recheck_sqlite_capacity_after_unlocked_count(tmp_path, monkeypatch, max_live):
    repo = await _repo(tmp_path)
    await _create(repo, count=2, max_live=max_live, max_running=1)
    now = datetime.now(UTC)
    (first,) = await _claim_ready(repo, now)
    assert await _provider_failure(repo, first, now, before_tool_dispatch=True)
    due = now + timedelta(seconds=30)
    stale = SubagentBatchRepository(repo._sf)
    original = stale._counts
    winner = []
    calls = 0

    async def claim_after_count(*args):
        nonlocal calls
        counts = await original(*args)
        calls += 1
        # One slot: race promotion after the live count. Two slots: a queued
        # sibling is waiting, so race its claim after the running count.
        if calls == max_live:
            winner.extend(await _claim_ready(repo, due, owner="peer"))
        return counts

    monkeypatch.setattr(stale, "_counts", claim_after_count)
    assert await _claim_ready(stale, due if max_live == 1 else now) == []
    assert [item["id"] for item in winner] == [first["id"]]
    counts = (await repo.get_batch("batch-1", user_id="user-1"))["counts"]
    assert (counts["pending"], counts["queued"], counts["leased"]) == (2 - max_live, max_live - 1, 1)
