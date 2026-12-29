"""A synth's task keeps the clock of the scheduled tasks and has its own rows beside it.

It shares the limit of active tasks with the person's other schedules. Nothing
released shows, changes or speaks of it: whoever wants it names its kind.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from _router_auth_helpers import make_authed_test_app
from sqlalchemy import event, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema
from support.postgres import asyncpg_test_url

from app.gateway.auth.models import User
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.routers import scheduled_tasks
from app.scheduler import ScheduledTaskService
from app.scheduler.workers import RunWorker
from deerflow.agent_instances.contract import AgentConflict
from deerflow.persistence.base import Base
from deerflow.persistence.run.model import RunChangeClockRow, RunRow
from deerflow.persistence.scheduled_task_details import NewTaskDetails, ScheduledTaskDetailsRepository
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskActRow, ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_details.sql import first_answer, keep_act
from deerflow.persistence.scheduled_task_events.model import ScheduledTaskEventRow
from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_task_runs.retirement import EXECUTION_RETIREMENT_PENDING
from deerflow.persistence.scheduled_tasks import ScheduledTaskQuotaExceeded, ScheduledTaskRepository, ScheduledTaskTooOften
from deerflow.persistence.scheduled_tasks.model import RUN_CONTEXT_MODES, SYNTH_CONTEXT_MODE, ScheduledTaskRow
from deerflow.persistence.user.access import DisabledIdentityRow, IdentityHoldRow
from deerflow.persistence.user.model import UserRow
from deerflow.scheduler.schedules import synth_schedule_allowed

OWNER = "00000000-0000-0000-0000-000000000111"
SYNTH = frozenset({SYNTH_CONTEXT_MODE})
RUN = "fresh_thread_per_run"
CHAT = "chat-one"
MONDAYS = {"cron": "0 9 * * 1"}
HOURLY = {"cron": "0 * * * *"}
ROWS = (ScheduledTaskRow, ScheduledTaskRunRow, ScheduledTaskDetailsRow, ScheduledTaskPieceRow, ScheduledTaskActRow, ScheduledTaskEventRow, RunRow, RunChangeClockRow)
# Asked before a task is stored; nobody here has an account.
ACCOUNTS = (UserRow, DisabledIdentityRow, IdentityHoldRow)


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def stores(request, tmp_path):
    schema = admin = None
    if request.param == "sqlite":
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'scheduler.db'}")

        @event.listens_for(engine.sync_engine, "connect")
        def configure(connection, _record):
            for pragma in ("journal_mode=WAL", "synchronous=OFF", "busy_timeout=10000", "foreign_keys=ON"):
                connection.execute(f"PRAGMA {pragma}")
    else:
        uri = os.environ.get("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("TEST_POSTGRES_URI is not set")
        schema = f"task_details_{uuid.uuid4().hex}"
        admin = create_async_engine(asyncpg_test_url(uri))
        async with admin.begin() as connection:
            await connection.execute(CreateSchema(schema))
        engine = create_async_engine(asyncpg_test_url(uri), connect_args={"server_settings": {"search_path": schema}})
    try:
        async with engine.begin() as connection:
            await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[row.__table__ for row in (*ROWS, *ACCOUNTS)]))
        sf = async_sessionmaker(engine, expire_on_commit=False)
        yield SimpleNamespace(sf=sf, tasks=ScheduledTaskRepository(sf), times=ScheduledTaskRunRepository(sf), details=ScheduledTaskDetailsRepository(sf))
    finally:
        await engine.dispose()
        if admin is not None:
            async with admin.begin() as connection:
                await connection.execute(DropSchema(schema, cascade=True, if_exists=True))
            await admin.dispose()


def _details(**changes) -> NewTaskDetails:
    return NewTaskDetails(**{"given_by": OWNER, "instance_id": "maya", "own_name": False, **changes})


async def _give(tasks, task_id: str, *, details: NewTaskDetails | None = None, **changes) -> dict:
    """A task for the synth, unless ``changes`` name another kind."""
    kind = changes.get("context_mode", SYNTH_CONTEXT_MODE)
    values = {
        "user_id": OWNER,
        "thread_id": None,
        "origin_thread_id": CHAT,
        "context_mode": kind,
        "assistant_id": None,
        "title": task_id,
        "prompt": "Write the report.",
        "schedule_type": "cron",
        "schedule_spec": MONDAYS,
        "timezone": "UTC",
        "next_run_at": datetime.now(UTC) + timedelta(days=1),
        **changes,
    }
    return await tasks.create(task_id=task_id, details=details or (_details() if kind == SYNTH_CONTEXT_MODE else None), **values)


async def _time(stores, name: str, *, status: str = "queued", trigger: str = "scheduled", details: NewTaskDetails | None = None, schedule_type: str = "cron", **values) -> None:
    """A synth's task and one time of it, both called ``name``."""
    now = datetime.now(UTC)
    spec = MONDAYS if schedule_type == "cron" else {"run_at": now.isoformat()}
    await _give(stores.tasks, name, details=details, schedule_type=schedule_type, schedule_spec=spec)
    await stores.times.create(run_record_id=name, task_id=name, thread_id=CHAT, scheduled_for=now, trigger=trigger, status="queued")
    async with stores.sf() as session:
        await session.execute(update(ScheduledTaskRunRow).where(ScheduledTaskRunRow.id == name).values(status=status, **values))
        await session.commit()


async def _everything(stores) -> dict:
    async with stores.sf() as session:
        return {row.__tablename__: sorted(repr(sorted(found.to_dict().items(), key=lambda pair: pair[0])) for found in (await session.scalars(select(row))).all()) for row in ROWS}


# ── When it may come ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("schedule_type", "spec", "allowed"),
    [
        ("once", {"run_at": "2030-01-01T09:00:00"}, True),
        ("cron", {"cron": "0 9 * * *"}, True),
        ("cron", {"cron": "05 09 * * 1-5"}, True),
        ("cron", {"cron": "30 16 * * mon,thu"}, True),
        ("cron", {"cron": "0 8 1 * *"}, True),
        ("cron", {"cron": " 0  8 31 * * "}, True),
        ("cron", HOURLY, False),
        ("cron", {"cron": "0 9,17 * * *"}, False),
        ("cron", {"cron": "0,30 9 * * *"}, False),
        ("cron", {"cron": "0 9-17 * * *"}, False),
        ("cron", {"cron": "*/15 9 * * *"}, False),
        ("cron", {"cron": "0 */6 * * *"}, False),
        # One hour written as a range: autumn would bring it twice.
        ("cron", {"cron": "0 2-2 * * *"}, False),
        ("cron", {"cron": "0 9 1,15 * *"}, False),
        ("cron", {"cron": "0 9 1 * 1"}, False),
        ("cron", {"cron": "0 9 1 6 *"}, False),
        ("cron", {"cron": "0 9 * * 1#2"}, False),
        ("cron", {"cron": "0 25 * * *"}, False),
        ("cron", {"cron": "0 9 * *"}, False),
        ("cron", {}, False),
        ("cron", None, False),
        ("interval", {"every_seconds": 86400}, False),
        ("daily", {}, False),
    ],
)
def test_a_synth_works_at_most_once_on_a_day(schedule_type, spec, allowed):
    assert synth_schedule_allowed(schedule_type, spec) is allowed


@pytest.mark.asyncio
async def test_only_the_assistant_may_come_every_hour(stores):
    with pytest.raises(ScheduledTaskTooOften):
        await _give(stores.tasks, "hourly", schedule_spec=HOURLY)
    assert await _everything(stores) == dict.fromkeys((row.__tablename__ for row in ROWS), [])
    await _give(stores.tasks, "hourly", schedule_spec=HOURLY, context_mode=RUN)

    await _give(stores.tasks, "weekly")
    before = await _everything(stores)
    with pytest.raises(ScheduledTaskTooOften):
        await stores.tasks.update("weekly", user_id=OWNER, updates={"schedule_spec": HOURLY}, kinds=SYNTH)
    with pytest.raises(ScheduledTaskTooOften):
        await stores.tasks.update("weekly", user_id=OWNER, updates={"schedule_type": "interval", "schedule_spec": {"every_seconds": 3600}}, kinds=SYNTH)
    assert await _everything(stores) == before
    assert (await stores.tasks.update("hourly", user_id=OWNER, updates={"schedule_spec": {"cron": "30 * * * *"}}))["schedule_spec"] == {"cron": "30 * * * *"}


# ── One commit ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_the_task_and_its_details_are_one_commit(stores):
    made = await _give(stores.tasks, "weekly", details=_details(done_when="One page.", sources=[{"path": "a.md"}], responsibility="reports", review=True, own_name=True))
    kept = await stores.details.get("weekly")
    assert (made["context_mode"], made["status"]) == (SYNTH_CONTEXT_MODE, "enabled")
    assert {key: kept[key] for key in ("instance_id", "done_when", "sources", "responsibility", "review", "own_name", "given_by", "revision")} == {
        "instance_id": "maya",
        "done_when": "One page.",
        "sources": [{"path": "a.md"}],
        "responsibility": "reports",
        "review": True,
        "own_name": True,
        "given_by": OWNER,
        "revision": 1,
    }
    assert kept["given_at"] == kept["results_from"] == made["created_at"]
    assert not any(kept[key] for key in ("off_reason", "off_at", "previous_owner", "withdrawn_by", "withdrawn_at", "opened_key", "opened_by", "opened_at"))

    # The same key again: neither half of the second one stays.
    before = await _everything(stores)
    with pytest.raises(Exception, match="(?i)unique|duplicate"):
        await _give(stores.tasks, "weekly", details=_details(instance_id="noor"))
    assert await _everything(stores) == before
    assert await stores.details.get("unknown") is None


@pytest.mark.asyncio
async def test_a_task_is_not_made_without_the_rows_of_its_kind(stores):
    values = dict(user_id=OWNER, thread_id=None, assistant_id=None, title="a", prompt="b", schedule_type="cron", schedule_spec=MONDAYS, timezone="UTC", next_run_at=None)
    for kind, details in ((SYNTH_CONTEXT_MODE, None), (SYNTH_CONTEXT_MODE, _details(instance_id=None)), (RUN, _details())):
        with pytest.raises(ValueError, match="synth"):
            await stores.tasks.create(task_id="wrong", context_mode=kind, details=details, **values)
    # The assistant's task has details only once something in them is needed.
    await stores.tasks.create(task_id="plain", context_mode=RUN, **values)
    await stores.tasks.create(task_id="more", context_mode=RUN, details=_details(instance_id=None, done_when="A page"), **values)
    assert (await stores.details.get("plain"), (await stores.details.get("more"))["done_when"]) == (None, "A page")


@pytest.mark.asyncio
async def test_neither_half_stays_when_the_second_cannot_be_written(stores, monkeypatch):
    await _give(stores.tasks, "weekly")
    before = await _everything(stores)
    with pytest.raises(IntegrityError):
        await _give(stores.tasks, "broken", details=_details(own_name=None))
    monkeypatch.setattr("deerflow.persistence.scheduled_task_runs.sql.ScheduledTaskPieceRow", lambda **values: ScheduledTaskPieceRow(**{**values, "repeats": None}))
    with pytest.raises(IntegrityError):
        await stores.times.create(run_record_id="broken", task_id="weekly", thread_id="t", scheduled_for=NOW, trigger="scheduled", status="success")
    assert await _everything(stores) == before


@pytest.mark.asyncio
async def test_a_kind_nobody_knows_is_shown_with_the_runs_and_never_with_the_synths(stores):
    await _give(stores.tasks, "weekly")
    await _give(stores.tasks, "old", context_mode="of_old")
    both = SYNTH | RUN_CONTEXT_MODES
    for kinds, shown in ((RUN_CONTEXT_MODES, {"old"}), (SYNTH, {"weekly"}), (both, {"old", "weekly"})):
        assert {task["id"] for task in await stores.tasks.list_by_user(OWNER, kinds=kinds)} == shown
        assert {name for name in ("old", "weekly") if await stores.tasks.get(name, user_id=OWNER, kinds=kinds)} == shown


@pytest.mark.asyncio
async def test_a_task_does_not_change_sides(stores):
    await _give(stores.tasks, "weekly")
    await _give(stores.tasks, "mine", context_mode=RUN)
    before = await _everything(stores)
    with pytest.raises(ValueError, match="synth"):
        await stores.tasks.update("weekly", user_id=OWNER, updates={"context_mode": RUN}, kinds=SYNTH)
    with pytest.raises(ValueError, match="synth"):
        await stores.tasks.update("mine", user_id=OWNER, updates={"context_mode": SYNTH_CONTEXT_MODE})
    assert await _everything(stores) == before


@pytest.mark.asyncio
async def test_a_change_of_words_or_times_gives_the_task_a_new_revision(stores):
    await _give(stores.tasks, "weekly")

    async def revision(**updates):
        await stores.tasks.update("weekly", user_id=OWNER, updates=updates, kinds=SYNTH)
        return (await stores.details.get("weekly"))["revision"]

    assert await revision(status="paused") == 1
    assert await revision(prompt="Write two pages.") == 2
    assert await revision(prompt="Write two pages.") == 2
    assert await revision(schedule_spec={"cron": "0 10 * * 1"}, title="Later") == 3
    assert await revision(status="enabled") == 3


@pytest.mark.asyncio
async def test_a_time_of_a_synths_task_has_its_own_row_from_the_first_moment(stores):
    due = datetime(2026, 1, 5, 9, tzinfo=UTC)
    late = due + timedelta(hours=3)
    await _give(stores.tasks, "weekly", next_run_at=due)
    await _give(stores.tasks, "once", schedule_type="once", schedule_spec={"run_at": due.isoformat()}, next_run_at=due)
    await _give(stores.tasks, "mine", context_mode=RUN)
    common = dict(thread_id="t", scheduled_for=late, status="queued")
    await stores.times.create(run_record_id="monday", task_id="weekly", trigger="scheduled", **common)
    await stores.times.create(run_record_id="pressed", task_id="once", trigger="manual", **common)
    await stores.times.create(run_record_id="released", task_id="mine", trigger="scheduled", **common)

    monday, pressed = await stores.details.get_time("monday"), await stores.details.get_time("pressed")
    assert [datetime.fromisoformat(time["due_at"]) for time in (monday, pressed)] == [due, late]
    assert [(time["task_id"], time["repeats"], time["pressed_by"], time["work_id"], time["starts"], time["skipped"], time["outcome"]) for time in (monday, pressed)] == [
        ("weekly", True, None, None, 0, 0, None),
        ("once", False, OWNER, None, 0, 0, None),
    ]
    assert await stores.details.get_time("released") is None

    # A second one while the first waits leaves nothing behind.
    before = await _everything(stores)
    with pytest.raises(Exception, match="active"):
        await stores.times.create(run_record_id="again", task_id="weekly", trigger="manual", **common)
    assert await _everything(stores) == before


# ── One limit for both kinds ──────────────────────────────────────────────


async def _count(stores) -> int:
    async with stores.sf() as session:
        return await session.scalar(select(func.count()).select_from(ScheduledTaskRow).where(ScheduledTaskRow.status == "enabled"))


@pytest.mark.asyncio
async def test_the_limit_counts_both_kinds_also_for_two_at_once(stores):
    for number in range(19):
        await _give(stores.tasks, f"task-{number}", **({"context_mode": RUN} if number % 2 else {}))
    other = ScheduledTaskRepository(stores.sf)
    ends = await asyncio.gather(_give(stores.tasks, "synths"), _give(other, "mine", context_mode=RUN), return_exceptions=True)
    assert sorted(isinstance(end, ScheduledTaskQuotaExceeded) for end in ends) == [False, True], ends
    assert await _count(stores) == 20
    # A refused one leaves no details either.
    async with stores.sf() as session:
        assert set(await session.scalars(select(ScheduledTaskDetailsRow.task_id))) == set(await session.scalars(select(ScheduledTaskRow.id).where(ScheduledTaskRow.context_mode == SYNTH_CONTEXT_MODE)))
    await _give(stores.tasks, "somebody-else", user_id="another")


@pytest.mark.asyncio
async def test_the_limit_holds_for_two_resumed_at_once(stores):
    for name, kinds in (("synths", SYNTH), ("mine", RUN_CONTEXT_MODES)):
        await _give(stores.tasks, name, context_mode=SYNTH_CONTEXT_MODE if kinds is SYNTH else RUN)
        await stores.tasks.update(name, user_id=OWNER, updates={"status": "paused"}, kinds=kinds)
    for number in range(19):
        await _give(stores.tasks, f"task-{number}", **({"context_mode": RUN} if number % 2 else {}))
    other = ScheduledTaskRepository(stores.sf)
    ends = await asyncio.gather(
        stores.tasks.update("synths", user_id=OWNER, updates={"status": "enabled"}, kinds=SYNTH),
        other.update("mine", user_id=OWNER, updates={"status": "enabled"}),
        return_exceptions=True,
    )
    assert sorted(isinstance(end, ScheduledTaskQuotaExceeded) for end in ends) == [False, True], ends
    assert await _count(stores) == 20


# ── Nothing released reaches it ───────────────────────────────────────────

NOW = datetime(2100, 1, 1, tzinfo=UTC)
NOTICE = "a" * 32
#: Every public method, and how it must be asked so that a synth's task would
#: come back or change if the method took it. ``None``: the scheduler's own
#: doors to one task or time it already has, which every kind goes through.
TASK_METHODS = {
    "create": None,
    # They find a task by the request that made it. That of a synth's is kept
    # under the synth, and the page's own names none.
    "create_once": None,
    "made_before": None,
    "set_finalization_observer": None,
    "set_web_notice_observer": None,
    "get_internal": None,
    "get_active_run_status": None,
    "active_run_status_for": None,
    "automatic_runs_used_for": None,
    "latest_scheduled_run_for": None,
    "release_dispatch_lease": None,
    "release_queued_admission_lease": None,
    "update_after_launch": None,
    "complete_run": None,
    "complete_if_ended": None,
    "authority_now": None,
    "claim_dispatch_lease": None,
    # Turning an account off or on stops and counts both kinds.
    "restore_held": None,
    "list_queued_occurrences": None,
    "end_queued_occurrences": None,
    "count_launching_occurrences": None,
    "get": lambda repo, name: repo.get(name, user_id=OWNER),
    "list_by_user": lambda repo, name: repo.list_by_user(OWNER),
    # The download of a person's data, once synths have tasks.
    "list_by_user_with_synths": None,
    # It finds no task itself: it adds two words to those its caller has read already.
    "words_beside": None,
    "pause_with_queue_cancellation": lambda repo, name: repo.pause_with_queue_cancellation(name, user_id=OWNER, error="e", now=NOW),
    "delete_with_queue_cancellation": lambda repo, name: repo.delete_with_queue_cancellation(name, user_id=OWNER, error="e", now=NOW),
    "update": lambda repo, name: repo.update(name, user_id=OWNER, updates={"title": "Mine now"}),
    "claim_due_tasks": lambda repo, name: repo.claim_due_tasks(now=NOW, lease_owner="p", lease_seconds=60, limit=9),
    "list_web_notices": lambda repo, name: repo.list_web_notices(OWNER),
    "acknowledge_web_notice": lambda repo, name: repo.acknowledge_web_notice(OWNER, name, NOTICE),
    "list_by_user_and_thread": lambda repo, name: repo.list_by_user_and_thread(OWNER, CHAT),
    "list_by_origin_thread": lambda repo, name: repo.list_by_origin_thread(OWNER, CHAT),
    "list_manageable_from_thread": lambda repo, name: repo.list_manageable_from_thread(OWNER, CHAT),
    "append_standing_note": lambda repo, name: repo.append_standing_note(name, user_id=OWNER, note="Short."),
    "conversation_began": None,
    "conversations_began": None,
    "reconcile_terminal_runs": lambda repo, name: repo.reconcile_terminal_runs(now=NOW),
    "cancel_stuck_once_tasks": lambda repo, name: repo.cancel_stuck_once_tasks(error="e"),
    "retry_pending_startup_once_tasks": lambda repo, name: repo.retry_pending_startup_once_tasks(error="e", now=NOW),
    "reconcile_stuck_once_tasks": lambda repo, name: repo.reconcile_stuck_once_tasks(error="e", now=NOW),
}
TIME_METHODS = {
    "create": None,
    "set_finalization_observer": None,
    "set_web_notice_observer": None,
    "set_time_observer": None,
    "previous_occurrence": None,
    "list_by_task": None,
    "run_number": None,
    "confirm_execution_retirement": None,
    "count_active_runs": None,
    "get_active_run": None,
    "has_active_runs": None,
    "claim_queued_run": None,
    "requeue_claimed_run": None,
    "fail_launching_run": None,
    "end_if_held": None,
    "reconcile_launched_run": None,
    "update_status": None,
    "request_stop": lambda repo, name: repo.request_stop(name, task_id=name, run_id=f"run-{name}", user_id=OWNER),
    "task_ids_for_thread": lambda repo, name: repo.task_ids_for_thread(CHAT, user_id=OWNER),
    "list_overdue_running": lambda repo, name: repo.list_overdue_running(started_before=NOW, limit=9),
    "list_retirement_pending": lambda repo, name: repo.list_retirement_pending(),
    "list_queued_runs": lambda repo, name: repo.list_queued_runs(limit=9),
    "expire_queued_runs": lambda repo, name: repo.expire_queued_runs(created_before=NOW, error="e", now=NOW),
    "recover_expired_launch_claims": lambda repo, name: repo.recover_expired_launch_claims(error="e", now=NOW),
    "mark_stale_active_runs": lambda repo, name: repo.mark_stale_active_runs(error="e"),
    "retry_pending_startup_recovery": lambda repo, name: repo.retry_pending_startup_recovery(error="e", now=NOW),
    "reconcile_active_runs": lambda repo, name: repo.reconcile_active_runs(error="e", now=NOW),
}


@pytest.mark.parametrize(("repository", "known"), [(ScheduledTaskRepository, TASK_METHODS), (ScheduledTaskRunRepository, TIME_METHODS)])
def test_every_public_method_is_decided_for_a_synths_task(repository, known):
    public = {name for name, _method in inspect.getmembers(repository, inspect.isfunction) if not name.startswith("_")}
    assert public == set(known), "decide for a new method whether it may see a synth's task"


async def _one_of_every_sort(stores, *, kind: str) -> list[str]:
    """Tasks of ``kind`` in every state a released method looks for."""
    past = datetime(2026, 1, 1, tzinfo=UTC)
    notice = {"id": NOTICE, "failures": 1, "last_failure_at": past.isoformat()}
    details = _details() if kind == SYNTH_CONTEXT_MODE else None
    names = []
    for name, schedule_type, task, time in (
        ("due", "cron", {"next_run_at": past, "web_notice": notice}, None),
        ("waiting", "cron", {}, {"status": "queued", "created_at": past, "thread_id": "chat-of-its-own"}),
        ("starting", "cron", {}, {"status": "launching", "lease_owner": "gone", "lease_expires_at": past}),
        ("working", "cron", {}, {"status": "running", "started_at": past, "run_id": "run-working"}),
        ("orphan", "cron", {}, {"status": "running", "started_at": past}),
        ("retiring", "cron", {}, {"status": "failed", "lease_owner": EXECUTION_RETIREMENT_PENDING, "run_id": "run-retiring"}),
        ("stuck", "once", {"status": "running", "next_run_at": None}, None),
    ):
        await _give(stores.tasks, name, context_mode=kind, details=details, schedule_type=schedule_type, schedule_spec=MONDAYS if schedule_type == "cron" else {"run_at": past.isoformat()})
        if time is not None:
            await stores.times.create(run_record_id=name, task_id=name, thread_id=CHAT, scheduled_for=past, trigger="scheduled", status="queued")
        async with stores.sf() as session:
            if task:
                await session.execute(update(ScheduledTaskRow).where(ScheduledTaskRow.id == name).values(**task))
            if time is not None:
                await session.execute(update(ScheduledTaskRunRow).where(ScheduledTaskRunRow.id == name).values(**time))
                if time.get("run_id"):
                    status = "running" if name == "working" else "error"
                    session.add(RunRow(run_id=time["run_id"], thread_id=CHAT, user_id=OWNER, status=status, metadata_json={"scheduled_task_id": name, "scheduled_task_run_id": name}))
            await session.commit()
        names.append(name)
    return names


ASKED = [("tasks", name) for name, ask in TASK_METHODS.items() if ask] + [("times", name) for name, ask in TIME_METHODS.items() if ask]
#: These do nothing before an earlier failure; the test of the two kinds below covers them.
QUIET = {"retry_pending_startup_once_tasks", "retry_pending_startup_recovery"}


@pytest.mark.asyncio
async def test_no_released_method_shows_or_changes_a_synths_task(stores):
    names = await _one_of_every_sort(stores, kind=SYNTH_CONTEXT_MODE)
    before = await _everything(stores)
    for store, method in ASKED:
        ask = (TASK_METHODS if store == "tasks" else TIME_METHODS)[method]
        for name in names:
            answer = await ask(getattr(stores, store), name)
            assert not answer or answer == "not_found", (method, name, answer)
        assert await _everything(stores) == before, method


@pytest.mark.asyncio
@pytest.mark.parametrize(("store", "method"), [asked for asked in ASKED if asked[1] not in QUIET])
async def test_the_same_question_finds_a_released_task(stores, store, method):
    """Otherwise the test above would pass for a question that finds nothing at all."""
    names = await _one_of_every_sort(stores, kind=RUN)
    ask = (TASK_METHODS if store == "tasks" else TIME_METHODS)[method]
    if method == "reconcile_terminal_runs":
        async with stores.sf() as session:
            await session.execute(update(RunRow).values(status="success"))
            await session.commit()
    answers = []
    for name in names:
        try:
            answers.append(await ask(getattr(stores, store), name))
        except Exception as exc:  # noqa: BLE001 - a refusal for a task in work has seen the task
            answers.append(exc)
    assert any(answer and answer != "not_found" for answer in answers), answers


def _gateway(stores) -> httpx.AsyncClient:
    from uuid import UUID

    user = User(email="ana@example.com", password_hash="test", system_role="user", id=UUID(OWNER))
    app = make_authed_test_app(user_factory=lambda: user, bind_current_user=True)

    @app.middleware("http")
    async def session_source(request, call_next):
        request.state.auth_source = AUTH_SOURCE_SESSION
        return await call_next(request)

    app.state.scheduled_task_repo, app.state.scheduled_task_run_repo = stores.tasks, stores.times
    app.state.scheduled_task_service = _scheduler(stores)
    app.state.scheduled_task_event_repo = SimpleNamespace(list_for_thread=AsyncMock(return_value=[]))
    app.include_router(scheduled_tasks.router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _scheduler(stores, **options) -> ScheduledTaskService:
    return ScheduledTaskService(task_repo=stores.tasks, task_run_repo=stores.times, launch_run=AsyncMock(side_effect=AssertionError("a run was started")), poll_interval_seconds=60, lease_seconds=120, max_concurrent_runs=9, **options)


@pytest.mark.asyncio
async def test_no_released_route_shows_or_changes_a_synths_task(stores, monkeypatch):
    monkeypatch.setattr(scheduled_tasks, "get_config", lambda: SimpleNamespace(scheduler=SimpleNamespace(min_once_delay_seconds=60)))
    names = await _one_of_every_sort(stores, kind=SYNTH_CONTEXT_MODE)
    before = await _everything(stores)
    of_one, lists = 0, 0
    async with _gateway(stores) as client:
        for route in scheduled_tasks.router.routes:
            (method,) = route.methods
            if "{task_id}" in route.path:
                for name in names:
                    path = route.path.replace("{task_id}", name)
                    body = {"title": "Mine now"} if method == "PATCH" else {"notice_id": NOTICE} if "/notice/" in path else None
                    answer = await client.request(method, path, json=body)
                    assert answer.status_code == (204 if "/notice/" in path else 404), (method, path, answer.text)
                of_one += 1
            elif method == "GET":
                answer = await client.get(route.path.replace("{thread_id}", CHAT))
                assert answer.status_code == 200 and answer.json() in ([], {"events": []}), (route.path, answer.text)
                lists += 1
        made = await client.post("/api/scheduled-tasks", json={"title": "a", "prompt": "b", "schedule_type": "cron", "schedule_spec": MONDAYS, "timezone": "UTC", "context_mode": SYNTH_CONTEXT_MODE})
        assert made.status_code == 422
    assert (of_one, lists) == (8, 4)
    assert await _everything(stores) == before


@pytest.mark.asyncio
async def test_no_chat_tool_shows_or_changes_a_synths_task(stores, monkeypatch):
    from app.gateway import scheduled_task_access as access

    monkeypatch.setattr(access._SchedulerCapability, "_require", AsyncMock())
    names = await _one_of_every_sort(stores, kind=SYNTH_CONTEXT_MODE)
    before = await _everything(stores)
    common = dict(_owner_id=OWNER, _token_version=0, _auth_disabled_owner=False, _permission_ceiling=frozenset(), _assistant_id="lead_agent", _original_user_text="Short.")
    common |= dict(_task_repo=stores.tasks, _task_run_repo=stores.times, _thread_store=None, _service=None)
    chat = access._SchedulerCapability(mode="interactive", _origin_thread_id=CHAT, _run_id="now", **common)
    assert (await chat.manage(action="list", request={}))["tasks"] == []
    for action in access._MANAGE_PERMISSIONS.keys() - {"list", "create"}:
        for name in names:
            answer = await chat.manage(action=action, request={"task_id": name, **({"note": "Short."} if action == "note" else {})})
            assert "task_not_found" in str(answer), (action, name, answer)
    for name in names:
        run = access._SchedulerCapability(mode="scheduled", _origin_thread_id=None, _run_id=f"run-{name}", _task_id=name, _occurrence_id=name, **common)
        assert "task_not_found" in str(await run.stop_current_schedule())
    assert await _everything(stores) == before


@pytest.mark.asyncio
async def test_a_synths_task_that_fails_or_ends_sends_no_released_notice(stores):
    service = _scheduler(stores)
    seen = AsyncMock()
    stores.tasks.set_web_notice_observer(seen)
    stores.times.set_web_notice_observer(seen)
    service._record_chat_events = chat = AsyncMock()
    now = datetime.now(UTC)
    await _time(stores, "fails", status="running", run_id="run-fails", started_at=now)
    await _time(stores, "waits")
    await _time(stores, "ends", status="running", run_id="run-ends", started_at=now)
    async with stores.sf() as session:
        await session.execute(update(ScheduledTaskRow).where(ScheduledTaskRow.id == "ends").values(end_at=now - timedelta(days=1)))
        await session.execute(update(ScheduledTaskRow).where(ScheduledTaskRow.id == "waits").values(schedule_spec={"cron": "never"}))
        await session.commit()

    assert await stores.tasks.complete_run("fails", user_id=OWNER, task_run_id="fails", run_id="run-fails", status="failed", error="broken", finished_at=now)
    assert await stores.tasks.complete_run("ends", user_id=OWNER, task_run_id="ends", run_id="run-ends", status="success", error=None, finished_at=now)
    assert len(await stores.times.expire_queued_runs(created_before=NOW, error="late", now=now, kinds=SYNTH)) == 1

    async with stores.sf() as session:
        rows = {row.id: (row.status, row.web_notice) for row in await session.scalars(select(ScheduledTaskRow))}
    assert rows == {"fails": ("enabled", None), "ends": ("completed", None), "waits": ("enabled", None)}

    # A date that no longer computes pauses the task when its next time enters the queue.
    await stores.times.create(run_record_id="again", task_id="waits", thread_id="t", scheduled_for=now, trigger="scheduled", status="queued")
    async with stores.sf() as session:
        broken = await session.get(ScheduledTaskRow, "waits")
        assert (broken.status, broken.next_run_at, broken.web_notice) == ("paused", None, None)
    assert (seen.await_count, chat.await_count) == (0, 0)


# ── Two workers beside each other ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_failed_repair_at_startup_is_kept_for_the_kind_it_belongs_to(stores, monkeypatch):
    """Both workers sweep at startup; neither may drop what the other has to try again."""
    now = datetime.now(UTC)
    for kind, name in ((SYNTH_CONTEXT_MODE, "synths"), (RUN, "mine")):
        await _give(stores.tasks, name, context_mode=kind)
        await stores.times.create(run_record_id=name, task_id=name, thread_id=CHAT, scheduled_for=now, trigger="scheduled", status="queued")
        await _give(stores.tasks, f"{name}-once", context_mode=kind, schedule_type="once", schedule_spec={"run_at": now.isoformat()})
    async with stores.sf() as session:
        await session.execute(update(ScheduledTaskRunRow).values(status="running", started_at=now))
        await session.execute(update(ScheduledTaskRow).where(ScheduledTaskRow.schedule_type == "once").values(status="running", next_run_at=None))
        await session.commit()

    broken = AsyncMock(side_effect=RuntimeError("the disk is away"))
    with monkeypatch.context() as patched:
        patched.setattr(stores.times, "_lock_task", broken)
        patched.setattr(stores.tasks, "_fetch_latest_run", broken)
        for kinds in (RUN_CONTEXT_MODES, SYNTH):
            assert await stores.times.mark_stale_active_runs(error="gone", kinds=kinds) == 0
            assert await stores.tasks.cancel_stuck_once_tasks(error="gone", kinds=kinds) == 0

    async def ended() -> set[str]:
        async with stores.sf() as session:
            return {*await session.scalars(select(ScheduledTaskRunRow.id).where(ScheduledTaskRunRow.status == "interrupted")), *await session.scalars(select(ScheduledTaskRow.id).where(ScheduledTaskRow.status == "cancelled"))}

    async def again(**kinds) -> tuple[int, int]:
        return await stores.times.retry_pending_startup_recovery(error="gone", now=now, **kinds), await stores.tasks.retry_pending_startup_once_tasks(error="gone", now=now, **kinds)

    assert await again() == (1, 1)
    assert await ended() == {"mine", "mine-once"}
    assert await again(kinds=SYNTH) == (1, 1)
    assert await ended() == {"mine", "mine-once", "synths", "synths-once"}
    assert await again() == await again(kinds=SYNTH) == (0, 0)


class SynthWorker:
    """Recovers through the released repositories, for its own kind."""

    kinds = SYNTH
    max_run_seconds = None

    def __init__(self, stores) -> None:
        self.stores = stores

    async def preflight(self) -> None: ...

    async def recover(self, *, now, starting: bool = False) -> None:
        if starting:
            await self.stores.times.mark_stale_active_runs(error="synth gone", kinds=self.kinds)
            await self.stores.tasks.cancel_stuck_once_tasks(error="synth gone", kinds=self.kinds)
            return
        await self.stores.times.retry_pending_startup_recovery(error="synth gone", now=now, kinds=self.kinds)
        await self.stores.tasks.retry_pending_startup_once_tasks(error="synth gone", now=now, kinds=self.kinds)


@pytest.mark.asyncio
async def test_each_worker_recovers_the_times_of_its_own_kinds(stores):
    """The first worker is served by the default, so the default has to be its kinds."""
    assert RunWorker.kinds == RUN_CONTEXT_MODES
    now = datetime.now(UTC)
    for kind, name in ((SYNTH_CONTEXT_MODE, "synths"), (RUN, "mine")):
        await _give(stores.tasks, name, context_mode=kind)
        await stores.times.create(run_record_id=name, task_id=name, thread_id=CHAT, scheduled_for=now, trigger="scheduled", status="queued")
    async with stores.sf() as session:
        await session.execute(update(ScheduledTaskRunRow).values(status="running", started_at=now))
        await session.commit()
    service = _scheduler(stores, workers=(SynthWorker(stores),))
    for worker in service._workers:
        await worker.recover(now=now, starting=True)
    async with stores.sf() as session:
        errors = {row.id: (row.status, row.error) for row in await session.scalars(select(ScheduledTaskRunRow))}
    assert errors["synths"] == ("interrupted", "synth gone")
    assert errors["mine"][0] == "interrupted" and errors["mine"][1] != "synth gone"


@pytest.mark.asyncio
async def test_a_busy_synths_time_can_be_left_out_and_the_others_are_reached(stores):
    for index, synth in enumerate(("maya", "maya", "noor")):
        await _time(stores, f"time-{index}", details=_details(instance_id=synth))
    await _give(stores.tasks, "mine", context_mode=RUN)
    await stores.times.create(run_record_id="mine", task_id="mine", thread_id="t", scheduled_for=datetime.now(UTC), trigger="scheduled", status="queued")
    async with stores.sf() as session:
        for index in range(3):
            await session.execute(update(ScheduledTaskRunRow).where(ScheduledTaskRunRow.id == f"time-{index}").values(thread_id=f"thread-{index}", created_at=datetime.now(UTC) - timedelta(minutes=9 - index)))
        await session.commit()

    waiting = await stores.details.list_waiting()
    assert [(time["occurrence_id"], time["task_id"], time["instance_id"]) for time in waiting] == [("time-0", "time-0", "maya"), ("time-1", "time-1", "maya"), ("time-2", "time-2", "noor")]
    assert all(datetime.fromisoformat(time["due_at"]) for time in waiting)

    busy = {time["occurrence_id"] for time in waiting if time["instance_id"] == "maya"}
    both = SYNTH | RUN_CONTEXT_MODES
    assert {row["id"] for row in await stores.times.list_queued_runs(limit=2, kinds=both, leave_out=busy)} == {"time-2", "mine"}
    assert len(await stores.times.list_queued_runs(limit=9, kinds=both)) == 4


@pytest.mark.asyncio
async def test_a_deleted_task_takes_its_details_and_a_deleted_time_its_row(stores):
    await _time(stores, "weekly")
    async with stores.sf() as session:
        await session.delete(await session.get(ScheduledTaskRunRow, "weekly"))
        await session.commit()
    assert (await stores.details.get_time("weekly"), (await stores.details.get("weekly"))["instance_id"]) == (None, "maya")
    async with stores.sf() as session:
        await session.delete(await session.get(ScheduledTaskRow, "weekly"))
        await session.commit()
    assert await stores.details.get("weekly") is None


@pytest.mark.asyncio
async def test_a_deleted_task_takes_the_rows_of_its_times_and_acts_and_nobody_elses(stores):
    for name in ("weekly", "monthly"):
        await _time(stores, name, trigger="manual", status="success")
        async with stores.sf() as session, session.begin():
            await keep_act(session, **_act(task_id=name, operation_id=name), result={"id": name})
    assert (await stores.details.get_time("weekly"))["pressed_by"] == OWNER

    async with stores.sf() as session, session.begin():
        await session.delete(await session.get(ScheduledTaskRow, "weekly"))

    async with stores.sf() as session:
        assert list(await session.scalars(select(ScheduledTaskPieceRow.task_id))) == ["monthly"]
        assert list(await session.scalars(select(ScheduledTaskActRow.task_id))) == ["monthly"]
        # The history of runs stays, as after every deleted schedule.
        assert await session.get(ScheduledTaskRunRow, "weekly") is not None


@pytest.mark.asyncio
async def test_a_skipped_time_says_which_question_of_an_assignment_it_waits_for(stores):
    for name, question in (("first", "q1"), ("second", "q2")):
        await _time(stores, name, status="skipped")
        async with stores.sf() as session, session.begin():
            await session.execute(update(ScheduledTaskPieceRow).where(ScheduledTaskPieceRow.occurrence_id == name).values(outcome="question", held_by="piece", held_on=question))
    times = [await stores.details.get_time(name) for name in ("first", "second")]
    assert [(time["held_by"], time["held_on"]) for time in times] == [("piece", "q1"), ("piece", "q2")]


# ── What a person did, once ───────────────────────────────────────────────


def _act(**changes) -> dict:
    return {"instance_id": "maya", "operation_id": "op", "actor_id": OWNER, "action": "change", "request": {"revision": 1, "words": "New"}, "task_id": "weekly"} | changes


@pytest.mark.asyncio
async def test_a_repeated_act_gets_its_first_answer_also_after_later_changes(stores):
    await _give(stores.tasks, "weekly")
    first = {"revision": 2, "words": "New"}
    async with stores.sf() as session, session.begin():
        assert await first_answer(session, **_act()) is None
        await keep_act(session, **_act(), result=first)
    await stores.tasks.update("weekly", user_id=OWNER, updates={"prompt": "Newer"}, kinds=SYNTH)

    async with stores.sf() as session:
        assert await first_answer(session, **_act()) == first
        # Whoever makes a task again does not know its id yet.
        assert await first_answer(session, **_act(task_id=None)) == first
        # The same id at another synth is another act.
        assert await first_answer(session, **_act(instance_id="other")) is None
        for other in ({"actor_id": "somebody"}, {"action": "pause"}, {"request": {"revision": 2}}, {"task_id": "monthly"}):
            with pytest.raises(AgentConflict) as refused:
                await first_answer(session, **_act(**other))
            assert refused.value.reason == "operation-mismatch"


@pytest.mark.asyncio
async def test_an_act_sent_twice_at_once_is_kept_once_with_its_change(stores):
    await _give(stores.tasks, "weekly")

    async def change(words):
        async with stores.sf() as session, session.begin():
            await session.execute(update(ScheduledTaskRow).where(ScheduledTaskRow.id == "weekly").values(prompt=words))
            await keep_act(session, **_act(), result={"words": words})

    done = await asyncio.gather(change("one"), change("two"), return_exceptions=True)
    assert sorted(type(result).__name__ for result in done) == ["IntegrityError", "NoneType"]
    async with stores.sf() as session:
        kept = await first_answer(session, **_act())
        assert kept == {"words": (await session.get(ScheduledTaskRow, "weekly")).prompt}
