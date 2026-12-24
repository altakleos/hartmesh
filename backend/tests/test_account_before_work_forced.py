"""Whoever stores work takes the account before every row of that work, forced on PostgreSQL.

The recovery of schedules holds a schedule in one transaction and takes the run
clock in another. The database can't see that the two belong together, so a circle
through them has no end by itself: it has to be impossible. Here one path is
stopped after each of its locks in turn, the others are started until each has
ended or waits, and then all of them have to finish.
"""

import asyncio
import re
from datetime import UTC, datetime, timedelta
from functools import partial
from itertools import count
from types import SimpleNamespace

import pytest
import pytest_asyncio
import sqlalchemy as sa
import test_bound_batch_lifecycle
from sqlalchemy import event
from sqlalchemy.exc import DBAPIError
from sqlalchemy.util import await_only
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_account_lock_forced import PATH, _Path
from test_batch_dependencies import create as store_job
from test_bound_batch_lifecycle import admit, claim, mark, seed_source, submit

from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.accounts import AccountsCommand
from app.telegram_bots.config import TelegramBotsConfig
from app.telegram_bots.links import BotLinkRepository
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.channel_connections import ChannelConnectionRepository
from deerflow.persistence.channel_connections.model import ChannelConnectionRow
from deerflow.persistence.channel_connections.sql import ChannelCredentialCipher
from deerflow.persistence.mcp_tasks.sql import McpTaskRepository
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.subagent_batches import SubagentBatchRepository
from deerflow.persistence.subagent_batches.model import SubagentBatchItemRow, SubagentBatchRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.scheduler.runtime import ScheduledLaunchClaim

pytestmark = pytest.mark.asyncio

KINDS = [
    (name, re.compile(pattern))
    for name, pattern in (
        ("conversation", r"^UPDATE threads_meta|FROM threads_meta.* FOR "),
        ("account", r"^(UPDATE|INSERT INTO) users|FROM users.* FOR "),
        ("schedule", r"^(UPDATE|INSERT INTO) scheduled_tasks |FROM scheduled_tasks.* FOR "),
        ("occurrence", r"^(UPDATE|INSERT INTO) scheduled_task_runs |FROM scheduled_task_runs.* FOR "),
        ("clock", r"^(UPDATE|INSERT INTO) run_change_clock"),
        ("job", r"^(UPDATE|INSERT INTO) subagent_batch|FROM subagent_batch.* FOR "),
        ("run", r"^(UPDATE|INSERT INTO) runs |FROM runs.* FOR "),
        ("long task", r"^(UPDATE|INSERT INTO) mcp_tasks"),
        ("connection", r"^(UPDATE|INSERT INTO) channel_connections|FROM channel_connections.* FOR "),
        ("bot", r"^(UPDATE|INSERT INTO) telegram_bot_links|FROM telegram_(bot_links|person_settings).* FOR "),
    )
]
OWNER = "6d1c7a3e-0c5b-4f0e-9a51-3f8f0f5c2a10"
NOW = datetime(2026, 3, 2, 9, 1, tzinfo=UTC)


def _after(_connection, _cursor, statement, *_rest):
    path, said = PATH.get(), " ".join(statement.split())
    if path is None or not (name := next((name for name, pattern in KINDS if pattern.search(said)), None)):
        return
    path.locks.append(name)
    if not path.stopped.is_set() and path.stop == len(path.locks):
        path.stopped.set()
        await_only(path.go_on.wait())


@pytest_asyncio.fixture
async def world(installation, monkeypatch):
    if installation.engine.dialect.name != "postgresql":
        pytest.skip("SQLite has one writer at a time")
    sf, users, names = installation.sf, installation.users, count()
    runs, schedules, occurrences, batches = RunRepository(sf), ScheduledTaskRepository(sf), ScheduledTaskRunRepository(sf), SubagentBatchRepository(sf)
    chat = ChannelConnectionRepository(sf, cipher=ChannelCredentialCipher.from_key("test"))
    links = BotLinkRepository(sf, chat, TelegramBotsConfig())
    command = AccountsCommand(users, tokens=None, schedules=None, wait_seconds=0)
    await seed_source(batches)
    # The helpers for a job of a conversation call their owner by a word, which no account has as its id.
    for table, columns in {"users": ["id"], "agent_conversations": ["requester_id"], "threads_meta": ["user_id"], "runs": ["user_id"]}.items():
        for column in columns:
            await installation.write(f"UPDATE {table} SET {column} = :owner WHERE {column} = 'owner'", owner=OWNER)
    await installation.write("UPDATE users SET email = 'owner@example.com'")
    monkeypatch.setattr(test_bound_batch_lifecycle, "CTX", {"thread_id": "thread", "user_id": OWNER})
    monkeypatch.setattr(test_bound_batch_lifecycle, "create", partial(store_job, user_id=OWNER))

    async def run(name, **values):
        async with sf.begin() as session:
            session.add(runs_row(name, **values))

    def runs_row(name, **values):
        from deerflow.persistence.run.model import RunRow

        return RunRow(**{"run_id": name, "thread_id": name, "user_id": OWNER, "status": "running", "metadata_json": {}, "run_incarnation": name, "producer_epoch": name, "producer_state": "open", **values})

    async def schedule(kind="cron", **values):
        name = f"task-{next(names)}"
        spec = {"cron": "0 9 * * 1"} if kind == "cron" else {"run_at": NOW.isoformat()}
        async with sf.begin() as session:
            session.add(
                ScheduledTaskRow(
                    **{
                        **dict(id=name, user_id=OWNER, thread_id=name, context_mode="reuse_thread", title="Weekly", prompt="Go", schedule_type=kind, schedule_spec=spec, timezone="UTC", status="enabled"),
                        "next_run_at": NOW if kind == "cron" else None,
                        "created_at": NOW,
                        "updated_at": NOW,
                        **values,
                    }
                )
            )
        return name

    async def occurrence(task, **values):
        name = f"occurrence-{next(names)}"
        async with sf.begin() as session:
            session.add(ScheduledTaskRunRow(**{**dict(id=name, task_id=task, thread_id=task, scheduled_for=NOW, trigger="scheduled", status="running", launch_accounted=False, created_at=NOW), **values}))
        return name

    async def lost():
        """Two schedules whose runs belong to a process that is gone: the recovery takes their runs over."""
        for kind in ("cron", "once"):
            task = await schedule(kind, status="running" if kind == "once" else "enabled")
            name = f"run-{next(names)}"
            started = await occurrence(task, run_id=name, started_at=NOW)
            await run(name, thread_id=task, owner_worker_id="gone", lease_expires_at=NOW - timedelta(days=1), metadata_json={"scheduled_task_id": task, "scheduled_task_run_id": started})

    async def recover():
        now = datetime.now(UTC)
        return await schedules.reconcile_stuck_once_tasks(error="lost", now=now), await occurrences.reconcile_active_runs(error="lost", now=now)

    async def atomic(name, **values):
        values = {"thread_id": name, "user_id": OWNER, "owner_worker_id": "host", "lease_expires_at": None, **values}
        return await runs.create_thread_operation_atomic(name, **values)

    # --- What each path needs, and the path itself.

    async def a_run():
        return lambda name=f"run-{next(names)}": runs.put(name, thread_id=name, user_id=OWNER, status="running")

    async def a_run_in_a_conversation():
        return lambda name=f"run-{next(names)}": atomic(name)

    async def a_run_that_interrupts():
        older = f"run-{next(names)}"
        await run(older, owner_worker_id="host")
        return lambda: atomic(f"run-{next(names)}", thread_id=older, multitask_strategy="interrupt")

    async def a_scheduled_run():
        task = await schedule()
        started = await occurrence(task, status="launching", lease_owner="host", lease_expires_at=datetime.now(UTC) + timedelta(minutes=5), attempt_count=1)
        return lambda: atomic(f"run-{next(names)}", thread_id=task, scheduled_launch_claim=ScheduledLaunchClaim(started, "host", 1))

    async def job(**values):
        name = f"job-{next(names)}"
        await store_job(batches, [{"key": "one", "prompt": "work"}], batch_id=name, submission_key=name, thread_id=name, user_id=OWNER)
        async with sf.begin() as session:
            await session.execute(sa.update(SubagentBatchRow).where(SubagentBatchRow.id == name).values(**values))
        return name

    async def a_job():
        name = f"job-{next(names)}"
        return lambda: store_job(batches, [{"key": "one", "prompt": "work"}], batch_id=name, submission_key=name, thread_id=name, user_id=OWNER)

    async def a_job_that_goes_on():
        name = await job(status="paused")
        return lambda: batches.resume_batch(name, user_id=OWNER)

    async def a_part_once_more():
        name = await job(status="failed")
        async with sf.begin() as session:
            await session.execute(sa.update(SubagentBatchItemRow).where(SubagentBatchItemRow.batch_id == name).values(status="failed", stop_reason="failed"))
            [item] = await session.scalars(sa.select(SubagentBatchItemRow.id).where(SubagentBatchItemRow.batch_id == name))
        return lambda: batches.retry_item(name, item, user_id=OWNER)

    async def no_job_of_a_conversation():
        async with sf.begin() as session:
            await session.execute(sa.delete(SubagentBatchItemRow))
            await session.execute(sa.delete(SubagentBatchRow))
        await mark(batches, "run", "running")
        await installation.write("DELETE FROM extension_execution_leases")

    async def a_job_of_a_conversation():
        await no_job_of_a_conversation()
        return lambda: submit(batches)

    async def the_answer_to_that_job():
        await no_job_of_a_conversation()
        await submit(batches)
        await claim(batches)
        await mark(batches, "run", "success")
        dispatch = await claim(batches)
        assert dispatch, "it is ready to be answered"
        return lambda: admit(batches, dispatch, f"run-{next(names)}")

    async def an_occurrence():
        task, name = await schedule(), f"occurrence-{next(names)}"
        return lambda: occurrences.create(run_record_id=name, task_id=task, thread_id=task, scheduled_for=NOW, trigger="manual", status="queued", coordinate_with_task=True, expected_task_user_id=OWNER)

    async def a_schedule():
        name = f"task-{next(names)}"
        values = dict(user_id=OWNER, thread_id=None, context_mode="fresh_thread_per_run", assistant_id=None, title="Weekly", prompt="Go", schedule_type="cron", schedule_spec={"cron": "0 9 * * 1"}, timezone="UTC", next_run_at=NOW)
        return lambda: schedules.create(task_id=name, **values)

    async def a_schedule_that_goes_on():
        name = await schedule(status="paused")
        return lambda: schedules.update(name, user_id=OWNER, updates={"status": "enabled"})

    async def a_long_task():
        name = f"long-{next(names)}"
        async with sf.begin() as session:
            session.add(ThreadMetaRow(thread_id=name, user_id=OWNER))
        values = dict(expected_thread_incarnation=None, run_id=None, tool_call_id=None, server_name="files", driver_name="ordinary", task_name="Export", result=None, result_preview=None)
        values |= dict(result_truncated=False, result_artifact=None, error=None, input_required=None, next_poll_at=None)
        return lambda: McpTaskRepository(sf).create(task_id=name, user_id=OWNER, thread_id=name, remote_task_id=name, status="working", **values)

    # --- Who they meet.

    async def confirm_a_code():
        state = f"code-{next(names)}"
        await chat.create_oauth_state(owner_user_id=OWNER, provider="slack", state=state, expires_at=datetime.now(UTC) + timedelta(minutes=10))
        return lambda: chat.confirm_binding(provider="slack", state=state, external_account_id=f"U{next(names)}", workspace_id="T1")

    async def connect_a_bot():
        async def connect():
            async with links._owner_writer(OWNER, hold_account=True) as session:
                await session.execute(sa.select(ChannelConnectionRow.id).where(ChannelConnectionRow.owner_user_id == OWNER).with_for_update())

        return connect

    async def begin_again():
        for rows in ("scheduled_task_runs", "scheduled_tasks", "runs WHERE run_id <> 'run'"):
            await installation.write(f"DELETE FROM {rows}")
        await installation.write("UPDATE users SET released_at = NULL, email_released_from = NULL, email = 'owner@example.com'")
        if (await users.get_user_by_id(OWNER)).disabled_at is not None:
            await users.enable_identity(LOCAL_ACCOUNT_ISSUER, OWNER, actor=OPERATOR)
            # A job of a conversation holds only for the session it was stored in.
            await installation.write("UPDATE users SET token_version = 0")

    async def turn_off():
        return await users.disable_identity(LOCAL_ACCOUNT_ISSUER, OWNER, actor=OPERATOR)

    async def ready(name):
        found = {**stores, **meets}[name]
        return await found()

    async def off():
        return turn_off

    async def recovery():
        await lost()
        return recover

    async def release():
        async def delete():
            await turn_off()
            return await command.run("release-seat", account_id=OWNER)

        return delete

    stores = {
        "a run": a_run,
        "a run in a conversation": a_run_in_a_conversation,
        "a run that interrupts another": a_run_that_interrupts,
        "a scheduled run": a_scheduled_run,
        "a job": a_job,
        "a job that goes on": a_job_that_goes_on,
        "a part of a job once more": a_part_once_more,
        "a job of a conversation": a_job_of_a_conversation,
        "the answer to a job of a conversation": the_answer_to_that_job,
        "an occurrence": an_occurrence,
        "a schedule": a_schedule,
        "a schedule that goes on": a_schedule_that_goes_on,
        "a long task": a_long_task,
    }
    meets = {"off": off, "recovery": recovery, "release": release, "code": confirm_a_code, "bot": connect_a_bot}
    assert list(stores) == STORES
    event.listen(installation.engine.sync_engine, "after_cursor_execute", _after)
    try:
        yield SimpleNamespace(ready=ready, begin_again=begin_again, turn_off=turn_off, engine=installation.engine, installation=installation, occurrences=occurrences, schedule=schedule, occurrence=occurrence, run=run)
    finally:
        event.remove(installation.engine.sync_engine, "after_cursor_execute", _after)


STORES = [
    "a run",
    "a run in a conversation",
    "a run that interrupts another",
    "a scheduled run",
    "a job",
    "a job that goes on",
    "a part of a job once more",
    "a job of a conversation",
    "the answer to a job of a conversation",
    "an occurrence",
    "a schedule",
    "a schedule that goes on",
    "a long task",
]


async def _settled(world, tasks):
    """Until each of them has ended or stands before a lock."""
    async with asyncio.timeout(20):
        while True:
            async with world.engine.connect() as connection:
                blocked = await connection.scalar(sa.text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"))
            if blocked >= sum(not task.done() for task in tasks):
                return
            await asyncio.sleep(0.02)


async def _all_finish(world, caplog, names):
    """The first of ``names`` stops after each lock it takes, in turn; all of them end, and nobody was thrown out for it."""
    for stop in range(1, 25):
        await world.begin_again()
        paths = [_Path(name, await world.ready(name), stop if at == 0 else None) for at, name in enumerate(names)]
        tasks = [asyncio.create_task(paths[0].run())]
        try:
            await asyncio.wait_for(paths[0].stopped.wait(), 20)
            for path in paths[1:]:
                tasks.append(asyncio.create_task(path.run()))
                await _settled(world, tasks[1:] if not tasks[0].done() else tasks)
        finally:
            paths[0].go_on.set()
            # A circle the database can't see lasts for ever, and one it does see ends with an error.
            done, stuck = await asyncio.wait(tasks, timeout=10)
            for task in stuck:
                task.cancel()
            outcomes = await asyncio.gather(*tasks, return_exceptions=True)
        said = (stop, [(path.name, path.locks) for path in paths])
        assert not stuck, said
        assert [outcome for outcome in outcomes if isinstance(outcome, DBAPIError)] == [], said
        assert "Failed to reconcile" not in caplog.text, said
        if len(paths[0].locks) < stop:
            return
    raise AssertionError("no end of locks")


@pytest.mark.parametrize("name", STORES)
async def test_the_account_comes_before_everything_but_the_conversation(world, name):
    path = _Path(name, await world.ready(name))
    outcome = await path.run()
    assert not isinstance(outcome, Exception), repr(outcome)
    assert path.locks[0] == "account" or path.locks[:2] == ["conversation", "account"], path.locks
    assert set(path.locks) - {"account", "conversation"}, "it stored something"


@pytest.mark.parametrize("name", STORES)
@pytest.mark.parametrize("order", ["{0} recovery off", "recovery off {0}", "off {0} recovery"], ids=["stored first", "recovered first", "off first"])
async def test_storing_the_recovery_of_schedules_and_turning_off_all_finish(world, caplog, name, order):
    await _all_finish(world, caplog, [name if part == "{0}" else part for part in order.split()])


@pytest.mark.parametrize("name", ["a run that interrupts another", "the answer to a job of a conversation"])
async def test_two_that_store_and_turning_off_all_finish(world, caplog, name):
    await _all_finish(world, caplog, [name, "a job", "off"])
    await _all_finish(world, caplog, [name, "off", "a run in a conversation"])


@pytest.mark.parametrize("name", STORES)
@pytest.mark.parametrize("meets", ["code", "bot"])
async def test_storing_and_a_new_link_both_finish_while_the_account_is_turned_off(world, caplog, name, meets):
    await _all_finish(world, caplog, [name, meets, "off"])
    await _all_finish(world, caplog, [meets, "off", name])


@pytest.mark.parametrize("name", STORES)
async def test_storing_the_recovery_and_a_deleted_account_all_finish(world, caplog, name):
    await _all_finish(world, caplog, [name, "recovery", "release"])
    await _all_finish(world, caplog, ["release", name, "recovery"])


async def test_a_message_that_interrupts_the_run_whose_job_is_just_stored(world, caplog):
    """Both want the run of the conversation, and both hold the account."""
    from deerflow.persistence.run.sql import RunRepository

    async def interrupt():
        runs = RunRepository(world.installation.sf)
        return lambda: runs.create_thread_operation_atomic("newer", thread_id="thread", user_id=OWNER, owner_worker_id="host", lease_expires_at=None, multitask_strategy="interrupt")

    ready = world.ready
    world.ready = lambda name: interrupt() if name == "interrupt" else ready(name)
    await _all_finish(world, caplog, ["a job of a conversation", "interrupt", "off"])
    await _all_finish(world, caplog, ["interrupt", "a job of a conversation", "off"])


async def test_a_schedule_held_while_its_run_was_starting_stays_held_when_the_run_is_found(world):
    """Its process ended between the run and the note of it; the note may not turn the schedule on again."""
    task = await world.schedule()
    started = await world.occurrence(task, status="launching")
    later = datetime.now(UTC) + timedelta(hours=1)
    await world.run("found", thread_id=task, owner_worker_id="host", lease_expires_at=later, metadata_json={"scheduled_task_id": task, "scheduled_task_run_id": started})
    await world.turn_off()
    await world.occurrences.reconcile_active_runs(error="lost", now=datetime.now(UTC))
    [row] = [row for row in await world.installation.rows("scheduled_tasks") if row["id"] == task]
    assert (row["status"], row["last_run_id"]) == ("paused", "found")


async def test_the_answer_to_a_job_whose_conversation_loses_its_history(world, caplog):
    """The answer holds the conversation and wants the run clock; so whoever removes the history takes them in the same order."""
    from deerflow.runtime.events.store.db import DbRunEventStore

    async def history_goes():
        return lambda: DbRunEventStore(world.installation.sf).delete_by_thread("thread", user_id=OWNER, require_complete=True)

    ready, answer = world.ready, "the answer to a job of a conversation"
    world.ready = lambda name: history_goes() if name == "history goes" else ready(name)
    await _all_finish(world, caplog, [answer, "history goes"])
    await _all_finish(world, caplog, ["history goes", answer])
