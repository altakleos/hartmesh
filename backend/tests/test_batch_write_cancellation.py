"""A shutdown inside a batch transaction must not keep SQLite locked."""

import asyncio
import threading
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import event, text
from test_batch_continuation import completed_batch
from test_batch_dependencies import claim, create
from test_bound_batch_lifecycle import CTX, admit, mark, seed_source, submit
from test_bound_batch_lifecycle import claim as claim_job

from deerflow.config.database_config import DatabaseConfig
from deerflow.persistence.engine import close_engine, get_engine, get_session_factory, init_engine_from_config
from deerflow.persistence.subagent_batches import cancellation
from deerflow.persistence.subagent_batches.cancellation import finish_before_cancelling
from deerflow.persistence.subagent_batches.sql import SubagentBatchRepository
from deerflow.runtime.runs.schemas import MODEL_STREAM_INTERRUPTED_STOP_REASON


class Database:
    """Hold the database thread inside one chosen statement of a write transaction."""

    def __init__(self, repo):
        self.repo = repo
        self.release = threading.Event()
        self.reached = None
        self.skip = None
        self.kind = "SELECT"
        self.writing = False

    def trace(self, statement):
        if self.skip is None or self.release.is_set():
            return
        sql = statement.lstrip().upper()
        if sql.startswith(("UPDATE", "INSERT", "BEGIN IMMEDIATE")):
            self.writing = True
        if sql.startswith(self.kind) and (self.writing or self.kind != "SELECT"):
            if self.skip:
                self.skip -= 1
                return
            self.loop.call_soon_threadsafe(self.reached.set)
            self.release.wait(10)

    async def cancel_inside(self, work, *, kind="SELECT", skip=0):
        """Cancel ``work`` in one statement, by default its read after a write, and return the held error."""
        self.kind = kind
        self.loop = asyncio.get_running_loop()
        self.reached = asyncio.Event()
        self.writing = False
        self.skip = skip
        task = asyncio.create_task(work)
        try:
            await asyncio.wait_for(self.reached.wait(), 5)
            task.cancel()
            await asyncio.wait({task}, timeout=0.1)
        finally:
            self.release.set()
        await asyncio.wait({task}, timeout=5)
        assert task.cancelled()
        # Callers keep the error while they clean up, and with it the statement.
        with pytest.raises(asyncio.CancelledError) as error:
            task.result()
        return error

    async def assert_writable(self):
        async with self.repo._sf() as session:
            await session.execute(text("PRAGMA busy_timeout=200"))
            await session.execute(text("BEGIN IMMEDIATE"))
            await session.rollback()


@pytest_asyncio.fixture
async def database(tmp_path):
    await init_engine_from_config(DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path)))
    held = Database(SubagentBatchRepository(get_session_factory()))
    engine = get_engine()
    await engine.dispose()

    @event.listens_for(engine.sync_engine, "connect")
    def observe(connection, _record):
        connection.run_async(lambda driver: driver.set_trace_callback(held.trace))

    try:
        yield held
    finally:
        held.release.set()
        await close_engine()


SETTLEMENT = dict(succeeded=False, result="Partial", result_preview="Partial", result_truncated=False, error="Interrupted", stop_reason=MODEL_STREAM_INTERRUPTED_STOP_REASON, token_usage=None, model_name=None)


@pytest.mark.asyncio
@pytest.mark.parametrize("read", [0, 1])
async def test_a_result_being_saved_survives_shutdown(database, read):
    repo = database.repo
    await create(repo, [{"key": "first", "prompt": "Write"}], max_attempts=3)
    (item,) = await claim(repo)
    error = await database.cancel_inside(repo.finalize_item(item["id"], lease_owner="worker", completed_at=datetime.now(UTC), **SETTLEMENT), skip=read)
    await database.assert_writable()
    assert error
    (row,) = await repo.list_items("batch", user_id="owner", include_result=True)
    assert (row["status"], row["stop_reason"], row["result"]) == ("failed", MODEL_STREAM_INTERRUPTED_STOP_REASON, "Partial")
    assert not await claim(repo, now=datetime.now(UTC) + timedelta(days=1))


@pytest.mark.asyncio
async def test_a_claim_stopped_by_shutdown_charges_no_attempt(database):
    repo = database.repo
    await create(repo, [{"key": "first", "prompt": "Write"}], max_attempts=1)
    error = await database.cancel_inside(claim(repo))
    await database.assert_writable()
    assert error
    (item,) = await claim(repo)
    assert item["attempt"] == 1


async def _finished_batch(database):
    repo = database.repo
    now = await completed_batch(repo, succeeded=False)
    (batch,) = await repo.claim_continuations(now=now, lease_owner="worker", lease_seconds=30)
    assert batch["continuation"]
    return repo


@pytest.mark.asyncio
async def test_a_follow_up_decision_being_saved_survives_shutdown(database):
    repo = await _finished_batch(database)
    error = await database.cancel_inside(repo.finish_continuation("batch", lease_owner="worker", status="pending"), kind="UPDATE")
    await database.assert_writable()
    assert error
    assert (await repo.get_batch("batch", user_id="owner"))["continuation_status"] == "pending"


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["cancel", "retry", "suppress"])
async def test_a_change_to_a_batch_with_a_follow_up_leaves_no_lock(database, action):
    repo = await _finished_batch(database)
    if action == "cancel":
        work = repo.cancel_batch("batch", user_id="owner")
    elif action == "retry":
        (item,) = await repo.list_items("batch", user_id="owner")
        work = repo.retry_item("batch", item["id"], user_id="owner")
    else:
        work = repo.suppress_thread_continuations("thread")
    error = await database.cancel_inside(work, kind="UPDATE" if action == "suppress" else "SELECT")
    await database.assert_writable()
    assert error
    batch = await repo.get_batch("batch", user_id="owner")
    assert batch["continuation_status"] == {"cancel": "cancelled", "retry": "pending", "suppress": "suppressed"}[action]


async def _job(database):
    repo = database.repo
    await seed_source(repo)
    await submit(repo, items=[{"key": "first", "prompt": "A"}, {"key": "second", "prompt": "B"}], max_attempts=1)
    await mark(repo, "run", "success")
    await admit(repo, await claim_job(repo), "first-run")
    return repo, dict(run_id="first-run", **CTX)


@pytest.mark.asyncio
async def test_a_job_poll_stopped_by_shutdown_leaves_room_to_save_evidence(database):
    repo, identity = await _job(database)
    error = await database.cancel_inside(repo.get_bound_run("batch", **identity))
    await database.assert_writable()
    assert error
    assert await repo.get_bound_run("batch", **identity)


@pytest.mark.asyncio
async def test_a_job_claim_stopped_by_shutdown_charges_no_attempt(database):
    repo, identity = await _job(database)
    error = await database.cancel_inside(repo.claim_bound_items("batch", **identity, lease_owner="worker", now=datetime.now(UTC), limit=1), skip=2)
    await database.assert_writable()
    assert error
    assert {row["attempt"] for row in await repo.list_items("batch", user_id="owner")} == {0}


@pytest.mark.asyncio
async def test_a_job_result_being_saved_survives_shutdown(database):
    repo, identity = await _job(database)
    await repo.get_bound_run("batch", **identity)
    (item,) = await repo.claim_bound_items("batch", **identity, lease_owner="worker", now=datetime.now(UTC), limit=1)
    error = await database.cancel_inside(repo.finish_bound_item("batch", item["id"], **identity, lease_owner="worker", completed_at=datetime.now(UTC), **SETTLEMENT))
    await database.assert_writable()
    assert error
    row = next(row for row in await repo.list_items("batch", user_id="owner", include_result=True) if row["id"] == item["id"])
    assert (row["status"], row["result"]) == ("failed", "Partial")


@pytest.mark.asyncio
async def test_a_blocked_write_does_not_hold_shutdown_open(monkeypatch):
    monkeypatch.setattr(cancellation, "CANCELLATION_GRACE_SECONDS", 0.05)
    stopped = asyncio.Event()

    @cancellation.finish_before_cancelling
    async def blocked():
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    task = asyncio.create_task(blocked())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    task.cancel()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 2)
    assert stopped.is_set()


@pytest.mark.asyncio
async def test_a_write_error_behind_a_cancellation_is_logged(caplog):
    started, release = asyncio.Event(), asyncio.Event()

    @finish_before_cancelling
    async def write():
        started.set()
        await release.wait()
        raise RuntimeError("disk full")

    task = asyncio.create_task(write())
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert "disk full" in caplog.text
