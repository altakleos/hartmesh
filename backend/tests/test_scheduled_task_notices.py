import os
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import pytest_asyncio
from _router_auth_helpers import make_authed_test_app
from _scheduled_rows import BASE, create_task, occurrence
from sqlalchemy import text

from app.gateway.auth.models import User
from app.gateway.routers.scheduled_tasks import router
from deerflow.config.database_config import DatabaseConfig
from deerflow.persistence.engine import close_engine, get_engine, get_session_factory, init_engine_from_config
from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
from deerflow.persistence.scheduled_task_runs.finalization import AUTO_PAUSE_LAST_ERROR
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.scheduler.host_notes import RUN_ERROR_LEASE_LOST, RUN_ERROR_QUEUE_TIMEOUT, RUN_ERROR_RESTARTED
from deerflow.scheduler.schedules import UNSCHEDULABLE_ERROR_PREFIX


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def repositories(request, tmp_path):
    schema = None
    if request.param == "postgres":
        url = os.environ.get("TEST_POSTGRES_URI")
        if not url:
            pytest.skip("requires TEST_POSTGRES_URI")
        schema = f"task_notices_{uuid.uuid4().hex}"
        config = DatabaseConfig(backend="postgres", postgres_url=url, postgres_schema=schema)
    else:
        config = DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path))
    await init_engine_from_config(config)
    factory = get_session_factory()
    try:
        yield factory, ScheduledTaskRepository(factory), ScheduledTaskRunRepository(factory)
    finally:
        if schema:
            async with get_engine().begin() as connection:
                await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await close_engine()


async def finish(tasks, runs, name, *, offset, status, error=None, trigger="scheduled", stop_reason=None, user_id="user-1"):
    when = BASE + timedelta(hours=offset)
    await runs.create(run_record_id=name, task_id="task-1", thread_id=f"thread-{name}", scheduled_for=when, trigger=trigger, status="running")
    assert await tasks.complete_run(
        "task-1",
        user_id=user_id,
        task_run_id=name,
        run_id=f"run-{name}",
        status=status,
        error=error,
        finished_at=when,
        stop_reason=stop_reason,
    )
    return when


@pytest.mark.asyncio
async def test_failures_group_for_the_owner_and_a_stale_dismissal_preserves_new_failures(repositories):
    factory, tasks, runs = repositories
    await create_task(tasks)
    await finish(tasks, runs, "first", offset=1, status="failed", error="Could not run.")
    browser_one = (await tasks.list_web_notices("user-1"))[0]
    await finish(tasks, runs, "restart", offset=2, status="interrupted", error=RUN_ERROR_RESTARTED)
    when = await finish(tasks, runs, "lost-lease", offset=3, status="interrupted", error=RUN_ERROR_LEASE_LOST)
    browser_two = ScheduledTaskRepository(factory)
    assert await browser_two.list_web_notices("user-2") == []
    (notice,) = await browser_two.list_web_notices("user-1")
    assert notice["task_id"] == "task-1"
    assert notice["title"] == "task-1"
    assert notice["failures"] == 3
    assert notice["last_failure_at"] == when.isoformat()
    assert not await tasks.acknowledge_web_notice("user-2", "task-1", notice["id"])
    assert not await tasks.acknowledge_web_notice("user-1", "task-1", browser_one["id"])
    assert await tasks.acknowledge_web_notice("user-1", "task-1", notice["id"])
    assert await browser_two.list_web_notices("user-1") == []
    assert (await tasks.get("task-1", user_id="user-1"))["status"] == "enabled"


@pytest.mark.asyncio
async def test_old_failure_marks_the_row_without_notifying_and_neutral_runs_do_not_change_it(repositories):
    factory, tasks, runs = repositories
    await create_task(tasks)
    async with factory() as session:
        row = occurrence("old-failure", seq=None, status="failed", error="Could not run.")
        row.finished_at = BASE
        session.add(row)
        await session.commit()
    assert await tasks.list_web_notices("user-1") == []
    assert (await tasks.latest_scheduled_run_for(["task-1"]))["task-1"]["status"] == "failed"
    await finish(tasks, runs, "stopped", offset=1, status="interrupted", error="run was interrupted before completion")
    await finish(tasks, runs, "trial", offset=2, status="failed", error="Could not run.", trigger="manual")
    await finish(tasks, runs, "unmet", offset=3, status="unmet")
    assert await tasks.list_web_notices("user-1") == []
    assert (await tasks.latest_scheduled_run_for(["task-1"]))["task-1"]["status"] == "failed"
    await finish(tasks, runs, "recovered", offset=4, status="success")
    assert (await tasks.latest_scheduled_run_for(["task-1"]))["task-1"]["status"] == "success"


@pytest.mark.asyncio
async def test_queue_timeout_and_unrecorded_scheduled_failure_both_notify(repositories):
    _, tasks, runs = repositories
    await create_task(tasks)
    await runs.create(run_record_id="queued", task_id="task-1", thread_id="queue-thread", scheduled_for=BASE, trigger="scheduled", status="queued")
    when = datetime.now(UTC) + timedelta(seconds=1)
    result = await runs.expire_queued_runs(created_before=when, error=RUN_ERROR_QUEUE_TIMEOUT, now=when)
    assert [row["id"] for row in result] == ["queued"]
    assert result[0]["run_id"] is None
    assert (await tasks.list_web_notices("user-1"))[0]["failures"] == 1
    assert await tasks.update_after_launch(
        "task-1",
        status="enabled",
        next_run_at=when + timedelta(hours=3),
        last_run_at=when + timedelta(hours=2),
        last_run_id=None,
        last_thread_id="invalid.thread",
        last_error="This conversation address is invalid.",
        increment_run_count=False,
        unrecorded_scheduled_failure=True,
    )
    assert (await tasks.list_web_notices("user-1"))[0]["failures"] == 2
    assert (await tasks.latest_scheduled_run_for(["task-1"]))["task-1"]["error"] == "This conversation address is invalid."


@pytest.mark.asyncio
async def test_third_scheduled_goal_miss_notifies_of_the_automatic_pause(repositories):
    _, tasks, runs = repositories
    await create_task(tasks, goal_objective="All checklist items done")
    for index in range(1, 3):
        await finish(tasks, runs, f"miss-{index}", offset=index, status="unmet")
        assert await tasks.list_web_notices("user-1") == []
    when = await finish(tasks, runs, "miss-3", offset=3, status="unmet")
    (notice,) = await tasks.list_web_notices("user-1")
    assert notice["failures"] == 0
    assert notice["pause"] == {"reason": "consecutive_unmet", "at": when.isoformat()}
    task = await tasks.get("task-1", user_id="user-1")
    assert task["status"] == "paused"
    assert task["last_error"] == "paused after 3 unmet scheduled goal runs"


@pytest.mark.asyncio
async def test_failed_launch_and_early_stop_are_failures_but_a_trial_is_silent(repositories):
    _, tasks, runs = repositories
    await create_task(tasks)
    now = datetime.now(UTC)
    for trigger in ("manual", "scheduled"):
        await runs.create(run_record_id=trigger, task_id="task-1", thread_id=f"thread-{trigger}", scheduled_for=now, trigger=trigger, status="queued")
        assert await runs.claim_queued_run(trigger, lease_owner="worker", now=now, lease_seconds=60, global_max_concurrent_runs=1)
        assert await runs.fail_launching_run(trigger, task_id="task-1", lease_owner="worker", error="The run could not start.", now=now)
        if trigger == "manual":
            assert await tasks.list_web_notices("user-1") == []
    assert (await tasks.list_web_notices("user-1"))[0]["failures"] == 1
    await finish(tasks, runs, "early-stop", offset=2, status="success", stop_reason="loop_capped")
    assert (await tasks.list_web_notices("user-1"))[0]["failures"] == 2


@pytest.mark.asyncio
async def test_schedule_pause_reason_survives_the_running_occurrence_finishing(repositories):
    _, tasks, runs = repositories
    await create_task(tasks)
    await runs.create(run_record_id="running", task_id="task-1", thread_id="thread-now", scheduled_for=BASE, trigger="scheduled", status="running")
    error = f"{UNSCHEDULABLE_ERROR_PREFIX}unknown time zone"
    assert await tasks.update_after_launch(
        "task-1",
        status="paused",
        next_run_at=None,
        last_run_at=BASE,
        last_run_id="run-now",
        last_thread_id="thread-now",
        last_error=error,
        increment_run_count=True,
        task_run_id="running",
    )
    assert await tasks.complete_run("task-1", user_id="user-1", task_run_id="running", run_id="run-now", status="success", error=None, finished_at=BASE + timedelta(minutes=1))
    task = await tasks.get("task-1", user_id="user-1")
    assert task["status"] == "paused"
    assert task["last_error"] == error
    (notice,) = await tasks.list_web_notices("user-1")
    assert notice["pause"] == {"reason": "schedule_invalid", "at": BASE.isoformat()}
    assert notice["failures"] == 0


@pytest.mark.asyncio
async def test_a_failed_startup_repair_stores_its_failure_notice_once_and_only_for_its_own_task(repositories):
    _, tasks, runs = repositories
    for name in ("damaged", "healthy"):
        await create_task(tasks, name)
        await runs.create(run_record_id=f"run-of-{name}", task_id=name, thread_id=f"thread-{name}", scheduled_for=BASE, trigger="scheduled", status="running")

    async def refuse_the_damaged_task(_session, task, _occurrence, _previous):
        if task.id == "damaged":
            raise RuntimeError("the notice could not be published")

    async def notified():
        return {notice["task_id"]: notice["failures"] for notice in await tasks.list_web_notices("user-1")}

    runs.set_web_notice_observer(refuse_the_damaged_task)
    assert await runs.mark_stale_active_runs(error=RUN_ERROR_RESTARTED) == 1
    # The failure and its notice are one write: neither was kept.
    assert await notified() == {"healthy": 1}
    assert (await runs.get_active_run("damaged"))["status"] == "running"

    runs.set_web_notice_observer(None)
    assert await runs.retry_pending_startup_recovery(error=RUN_ERROR_RESTARTED, now=datetime.now(UTC)) == 1
    assert await notified() == {"healthy": 1, "damaged": 1}
    assert await runs.get_active_run("damaged") is None
    assert await runs.retry_pending_startup_recovery(error=RUN_ERROR_RESTARTED, now=datetime.now(UTC)) == 0
    assert await notified() == {"healthy": 1, "damaged": 1}


@pytest.mark.asyncio
async def test_a_startup_retry_keeps_the_pause_and_cadence_around_a_manual_trial(repositories, monkeypatch):
    _, tasks, runs = repositories
    await create_task(tasks)
    await tasks.update("task-1", user_id="user-1", updates={"status": "paused", "last_error": AUTO_PAUSE_LAST_ERROR})
    before = await tasks.get("task-1", user_id="user-1")
    await runs.create(run_record_id="trial", task_id="task-1", thread_id="thread-trial", scheduled_for=BASE, trigger="manual", status="running")

    find_underlying_run = runs._find_underlying_run

    async def unreadable(*_args):
        raise RuntimeError("the stored run could not be read")

    monkeypatch.setattr(runs, "_find_underlying_run", unreadable)
    assert await runs.mark_stale_active_runs(error=RUN_ERROR_RESTARTED) == 0
    monkeypatch.setattr(runs, "_find_underlying_run", find_underlying_run)
    assert await runs.retry_pending_startup_recovery(error=RUN_ERROR_RESTARTED, now=datetime.now(UTC)) == 1

    task = await tasks.get("task-1", user_id="user-1")
    assert (task["status"], task["last_error"], task["next_run_at"]) == ("paused", AUTO_PAUSE_LAST_ERROR, before["next_run_at"])
    assert await tasks.list_web_notices("user-1") == []
    assert (await runs.list_by_task("task-1"))[0]["status"] == "interrupted"


@asynccontextmanager
async def notice_client(repo, user):
    app = make_authed_test_app(user_factory=lambda: user, bind_current_user=True, signed_in=True)
    app.state.scheduled_task_repo = repo
    app.include_router(router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gateway.test") as client:
        yield client


@pytest.mark.asyncio
async def test_notice_routes_are_owner_scoped_and_task_list_keeps_its_stored_status(repositories):
    factory, tasks, runs = repositories
    owner = User(id=uuid.uuid4(), email="summary@example.com", password_hash="unused", system_role="user")
    other = User(id=uuid.uuid4(), email="other@example.com", password_hash="unused", system_role="user")
    await create_task(tasks, user_id=str(owner.id))
    await tasks.update("task-1", user_id=str(owner.id), updates={"timezone": "America/Toronto"})
    await finish(tasks, runs, "first", offset=1, status="failed", error="Could not run.", user_id=str(owner.id))
    async with notice_client(tasks, owner) as first, notice_client(ScheduledTaskRepository(factory), owner) as second, notice_client(tasks, other) as unrelated:
        response = await first.get("/api/scheduled-tasks/notices")
        assert response.status_code == 200
        (notice,) = response.json()
        assert notice["timezone"] == "America/Toronto"
        assert (await unrelated.get("/api/scheduled-tasks/notices")).json() == []
        acknowledgment = {"notice_id": notice["id"]}
        address = "/api/scheduled-tasks/task-1/notice/read"
        assert (await unrelated.post(address, json=acknowledgment)).status_code == 204
        assert (await second.get("/api/scheduled-tasks/notices")).json() == [notice]
        assert (await first.post(address, json=acknowledgment)).status_code == 204
        assert (await second.get("/api/scheduled-tasks/notices")).json() == []
        (task,) = (await second.get("/api/scheduled-tasks")).json()
        assert task["status"] == "enabled"
        # An error the host did not write is its own text, which a person reads as none.
        assert task["latest_scheduled_run"] == {"status": "failed", "error": None, "finished_at": (BASE + timedelta(hours=1)).isoformat()}
        assert "web_notice" not in task and "unrecorded_scheduled_failure" not in task
