"""The Gateways keep ending somebody's work until none of it is left, however often a process stops, on both databases."""

import asyncio
import json
import os
import subprocess
import sys
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from support.account_installation import ISSUER, unasked
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway.auth import account_work
from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.accounts import EXIT_UNCONFIRMED_RUNS, AccountsCommand
from app.gateway.auth.models import User
from deerflow.persistence.channel_connections import ChannelConnectionRepository
from deerflow.persistence.mcp_tasks import McpTaskRepository
from deerflow.persistence.run import RunRepository
from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.subagent_batches import SubagentBatchItemRow, SubagentBatchRepository

pytestmark = pytest.mark.asyncio
BACKEND = Path(__file__).parents[1]
SUBJECT = "sub-pat"
STOPPING = {"state": "stopping", "can_retry": False, "repeated": False}


class _Killed(BaseException):
    """The process ends here: nothing after it runs."""


class _Sandboxes:
    """A provider that can stop one person's sandboxes, or can't."""

    def __init__(self, left=0):
        self.left, self.asked = left, []

    def stop_for_user(self, user_id):
        self.asked.append(user_id)
        return self.left


@pytest_asyncio.fixture
async def pat(installation):
    users, sf = installation.users, installation.sf
    account = await users.create_user(User(email="pat@example.com", oauth_provider="sso", oauth_id=SUBJECT, oauth_issuer=ISSUER))
    owner = str(account.id)
    sandboxes = _Sandboxes()
    reach = account_work.Reach(
        sf=sf,
        users=users,
        runs=RunRepository(sf),
        schedules=ScheduledTaskRepository(sf),
        batches=SubagentBatchRepository(sf),
        tasks=McpTaskRepository(sf),
        connections=ChannelConnectionRepository(sf),
        sandboxes=lambda _start: sandboxes,
    )

    async def run(run_id=None, *, user=owner):
        run_id = run_id or f"run-{uuid4().hex}"
        await reach.runs.put(run_id, thread_id=f"thread-{run_id}", user_id=user, status="running")
        return run_id

    async def run_ends(run_id):
        await reach.runs.update_status(run_id, "interrupted")

    async def schedule():
        task_id = str(uuid4())
        await reach.schedules.create(
            task_id=task_id,
            user_id=owner,
            thread_id=f"thread-{task_id}",
            context_mode="reuse_thread",
            assistant_id="lead_agent",
            title="Weekly numbers",
            prompt="Send me the weekly numbers",
            schedule_type="cron",
            schedule_spec={"cron": "0 9 * * 1"},
            timezone="UTC",
            next_run_at=datetime.now(UTC) + timedelta(days=1),
        )
        return task_id

    async def occurrence(task_id, status="queued"):
        run_id = str(uuid4())
        await ScheduledTaskRunRepository(sf).create(run_record_id=run_id, task_id=task_id, thread_id="thread", scheduled_for=datetime.now(UTC), trigger="manual", status=status)
        return run_id

    async def job(*, running=False):
        batch_id = f"batch-{uuid4().hex}"
        await reach.batches.create_batch(
            batch_id=batch_id,
            user_id=owner,
            thread_id=f"thread-{batch_id}",
            run_id=None,
            tool_call_id=None,
            submission_key=batch_id,
            title="Work",
            subagent_type="general-purpose",
            items=[{"key": "one", "prompt": "work"}],
            max_live_items=1,
            max_running_items=1,
            max_attempts=1,
            execution_spec={"subagent_config": {"name": "general-purpose", "description": "Work", "system_prompt": "Work"}, "user_role": "user", "oauth_provider": "oidc", "oauth_id": "owner"},
        )
        if running:
            [item] = await reach.batches.claim_items(now=datetime.now(UTC), lease_owner="worker", lease_seconds=60, limit=1)
            await reach.batches.mark_item_running(item["id"], lease_owner="worker", now=datetime.now(UTC))
        return batch_id

    async def task():
        now, task_id = datetime.now(UTC), f"task-{uuid4().hex}"
        values = {"id": task_id, "user_id": owner, "thread_id": "gone", "server_name": "files", "driver_name": "ordinary", "remote_task_id": task_id, "task_name": "Export", "status": "working"}
        from deerflow.persistence.mcp_tasks.model import McpTaskRow

        async with sf() as session, session.begin():
            session.add(McpTaskRow(**values, driver_data={}, created_at=now, updated_at=now))
        return task_id

    async def work():
        async with sf() as session:
            return (await account_work.standing(session, [owner])).get(owner)

    async def row():
        return next((row for row in await installation.rows("account_work") if row["account_id"] == owner), None)

    async def value(table, target, column="status", key="id"):
        return next(row for row in await installation.rows(table) if row[key] == target)[column]

    async def lease_runs_out():
        await installation.write("UPDATE account_work SET lease_expires_at = 0")

    async def limit_passes():
        await installation.write("UPDATE account_work SET lease_expires_at = 0, deadline_at = 1, asked_at = 1")

    async def look(worker=None):
        """What the loop does when the row is due again."""
        await lease_runs_out()
        await (worker or server()).look()

    def server(**changes):
        return account_work.AccountWork(SimpleNamespace(**{**vars(reach), **changes}) if changes else reach)

    return SimpleNamespace(
        id=owner,
        users=users,
        reach=reach,
        sandboxes=sandboxes,
        run=run,
        run_ends=run_ends,
        schedule=schedule,
        occurrence=occurrence,
        job=job,
        task=task,
        work=work,
        row=row,
        value=value,
        look=look,
        server=server,
        lease_runs_out=lease_runs_out,
        limit_passes=limit_passes,
        off=lambda **options: users.disable_identity(ISSUER, SUBJECT, actor=OPERATOR, **options),
        on=lambda **options: users.enable_identity(ISSUER, SUBJECT, actor=OPERATOR, **options),
        command=AccountsCommand(users, tokens=None, schedules=reach.schedules, runs=reach.runs, batches=reach.batches, channel_connections=reach.connections, wait_seconds=0),
    )


async def _long_ago(installation, *tables):
    for table in tables:
        await installation.write(f"UPDATE {table} SET updated_at = :then", then=datetime(2020, 1, 1, tzinfo=UTC) if installation.engine.dialect.name == "postgresql" else "2020-01-01 00:00:00.000000")


async def test_turning_off_answers_at_once_while_a_run_does_not_stop(pat):
    run = await pat.run()
    started = time.monotonic()
    await pat.off()
    assert time.monotonic() - started < 2
    assert await pat.work() == STOPPING

    await pat.look()
    assert await pat.value("runs", run, "cancel_action", "run_id") == "interrupt", "the server asked, and nobody waited"
    assert await pat.work() == STOPPING

    await pat.run_ends(run)
    await pat.limit_passes()
    await pat.look()
    assert await pat.work() is None and await pat.row() is None


async def test_everything_of_theirs_is_asked_to_end_and_nothing_of_anybody_else(pat):
    task = await pat.schedule()
    waiting, starting = await pat.occurrence(task), await pat.occurrence(await pat.schedule(), "launching")
    job, long_task, run = await pat.job(), await pat.task(), await pat.run()
    others = await pat.run(user="somebody-else")
    await pat.off()
    await pat.look()

    assert await pat.value("scheduled_task_runs", waiting) == "interrupted"
    assert await pat.value("subagent_batches", job) == "cancelled"
    assert await pat.value("mcp_tasks", long_task, "cancel_requested_at") is not None
    assert await pat.value("runs", run, "cancel_action", "run_id") == "interrupt"
    assert await pat.value("runs", others, "cancel_action", "run_id") is None
    assert (await pat.row())["detail"] == {"runs": 1, "occurrences": 1, "long_tasks": 1, "sandboxes": 1}
    assert await pat.value("scheduled_task_runs", starting) == "launching", "its own launch meets the refusal"


async def test_what_a_gateway_of_a_release_before_made_since_is_held_by_the_server(pat, installation):
    await pat.off()
    with unasked():
        late = await pat.schedule()
    await pat.look()
    assert await pat.value("scheduled_tasks", late) == "paused"
    assert late in {target for _, target, _ in await pat.users.list_holds(ISSUER, SUBJECT)}


async def test_a_run_that_does_not_stop_is_unconfirmed_and_trying_again_is_the_same_act(pat, installation):
    run = await pat.run()
    await pat.off()
    await pat.limit_passes()
    await pat.look()
    assert await pat.work() == {"state": "unconfirmed", "can_retry": True, "repeated": False}
    first = await pat.row()

    await pat.off()
    assert await pat.work() == STOPPING, "a new limit"
    again = await pat.row()
    assert (again["act_id"], again["started_at"]) == (first["act_id"], first["started_at"])
    assert again["epoch"] > first["epoch"] and again["deadline_at"] > first["deadline_at"]
    assert [act["act"] for act in await installation.rows("account_acts")].count("turned_off") == 1

    await pat.limit_passes()
    await pat.look()
    assert await pat.work() == {"state": "unconfirmed", "can_retry": True, "repeated": True}

    await pat.run_ends(run)
    await pat.look()
    assert await pat.work() is None, "the line goes by itself"


async def test_a_limit_that_passed_with_no_server_running_is_not_said_to_be_stopping(pat):
    await pat.run()
    await pat.off()
    await pat.limit_passes()
    assert (await pat.work())["state"] == "unconfirmed"


async def test_sandboxes_that_can_t_be_stopped_for_one_person_are_never_said_to_have_ended(pat, installation):
    """Not by their idle time either: a Gateway that starts takes them over, and it begins anew."""
    pat.sandboxes.left = None
    await pat.run_ends(await pat.run())
    await pat.off()
    await _long_ago(installation, "runs")
    await pat.limit_passes()
    for _ in range(2):
        await pat.look()
        assert await pat.work() == {"state": "unconfirmed", "can_retry": False, "repeated": False}
        assert (await pat.row())["possible_until"] is None
    assert (await pat.row())["lease_expires_at"] - time.time() > 500, "what has not ended for so long is asked for seldom"
    await pat.on()
    assert await pat.work() is None


async def test_nobody_who_never_ran_anything_is_said_to_have_a_sandbox(pat):
    pat.sandboxes.left = None
    await pat.off()
    await pat.limit_passes()
    await pat.look()
    assert await pat.work() is None


async def test_a_sandbox_that_stays_can_be_tried_again(pat):
    pat.sandboxes.left = 1
    await pat.run_ends(await pat.run())
    await pat.off()
    await pat.limit_passes()
    await pat.look()
    assert (await pat.work())["can_retry"] is True
    pat.sandboxes.left = 0
    await pat.look()
    assert await pat.work() is None and set(pat.sandboxes.asked) == {pat.id}


async def test_a_part_of_a_large_job_is_possible_until_its_worker_has_to_have_stopped(pat, installation):
    await pat.job(running=True)
    # As a worker of an earlier release leaves it: nothing says how long it may take.
    await installation.write("UPDATE subagent_batch_items SET stop_owner = NULL, stop_started_at = NULL, stop_due_at = NULL")
    await pat.off()
    await pat.limit_passes()
    await pat.look()
    assert await pat.work() == {"state": "unconfirmed", "can_retry": False, "repeated": False}
    assert 3500 < (await pat.row())["possible_until"] - time.time() <= 3660
    then = datetime.now(UTC) - timedelta(hours=2)
    await installation.write("UPDATE subagent_batch_items SET cancel_requested_at = :then", then=then if installation.engine.dialect.name == "postgresql" else then.strftime("%Y-%m-%d %H:%M:%S.%f"))
    await _long_ago(installation, "subagent_batches")
    await pat.look()
    assert await pat.work() is None


async def test_a_part_that_says_when_it_ended_is_waited_for_no_longer_than_that(pat, installation):
    await pat.job(running=True)
    now = datetime.now(UTC)
    async with pat.reach.sf() as session, session.begin():
        for part in await session.scalars(select(SubagentBatchItemRow).where(SubagentBatchItemRow.status == "running")):
            part.stop_owner, part.stop_started_at, part.stop_due_at = "worker", part.started_at, now + timedelta(seconds=180)
    await pat.off()
    await pat.limit_passes()
    await pat.look()
    assert (await pat.work())["state"] == "unconfirmed"
    assert 100 < (await pat.row())["possible_until"] - time.time() <= 180
    async with pat.reach.sf() as session:
        parts = list(await session.scalars(select(SubagentBatchItemRow.id).where(SubagentBatchItemRow.stop_owner == "worker")))
    for part in parts:
        await pat.reach.batches.confirm_item_stopped(part, stop_owner="worker", now=datetime.now(UTC))
    await _long_ago(installation, "subagent_batches")
    await pat.look()
    assert await pat.work() is None


async def test_an_earlier_worker_of_the_same_part_is_waited_for_too(pat, installation):
    """Two workers had the part, one after the other; the later one has to end first, and says that it did."""
    await pat.job(running=True)
    now = datetime.now(UTC)
    async with pat.reach.sf() as session, session.begin():
        part = (await session.scalars(select(SubagentBatchItemRow).where(SubagentBatchItemRow.status == "running"))).one()
        part.stop_owner, part.stop_started_at, part.stop_due_at = "worker", part.started_at, now + timedelta(seconds=180)
        part.stop_others_due_at = now + timedelta(seconds=600)
    await pat.off()
    await pat.limit_passes()
    for confirms in (False, True):
        if confirms:
            await pat.reach.batches.confirm_item_stopped(part.id, stop_owner="worker", now=datetime.now(UTC))
        await pat.look()
        assert (await pat.work())["state"] == "unconfirmed"
        assert 500 < (await pat.row())["possible_until"] - time.time() <= 600
    async with pat.reach.sf() as session, session.begin():
        (await session.get(SubagentBatchItemRow, part.id)).stop_others_due_at = now
    await _long_ago(installation, "subagent_batches")
    await pat.look()
    assert await pat.work() is None


@pytest.mark.parametrize("step", account_work.STEPS)
async def test_a_process_that_ends_at_any_step_is_continued_by_the_next(pat, step):
    task = await pat.schedule()
    waiting, job, long_task, run = await pat.occurrence(task), await pat.job(), await pat.task(), await pat.run()
    await pat.off()
    dying = pat.server()
    take_step = dying._take_step

    async def killed_after(claim, name):
        if name == step:
            await take_step(claim, name)
            raise _Killed
        return await take_step(claim, name)

    dying._take_step = killed_after
    await pat.lease_runs_out()
    with pytest.raises(_Killed):
        await dying.look()
    assert (await pat.row())["step"] == step
    epoch = (await pat.row())["epoch"]
    await pat.server().look()
    assert (await pat.row())["epoch"] == epoch, "its lease has not run out"

    await pat.look()
    assert (await pat.row())["epoch"] == epoch + 1
    assert await pat.value("scheduled_task_runs", waiting) == "interrupted"
    assert await pat.value("subagent_batches", job) == "cancelled"
    assert await pat.value("mcp_tasks", long_task, "cancel_requested_at") is not None
    await pat.run_ends(run)
    await pat.reach.tasks.request_cancel_for_owner(pat.id, [long_task], requested_at=datetime.now(UTC))
    async with pat.reach.sf() as session, session.begin():
        from sqlalchemy import text

        await session.execute(text("UPDATE mcp_tasks SET status = 'cancelled'"))
    await pat.limit_passes()
    await pat.look()
    assert await pat.work() is None


@pytest.mark.parametrize("moment", account_work.STEPS)
async def test_an_account_turned_on_in_between_keeps_what_it_starts_and_nothing_stays_held(pat, moment):
    weekly, before = await pat.schedule(), await pat.run()
    await pat.off()
    server = pat.server()
    take_step, begun = server._take_step, []

    async def turned_on_before(claim, name):
        if name == moment and not begun:
            document = await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
            assert document["restored"]["schedules"] == [weekly]
            begun.extend([await pat.run(), await pat.occurrence(weekly), await pat.job(), await pat.task()])
        return await take_step(claim, name)

    server._take_step = turned_on_before
    await pat.lease_runs_out()
    await server.look()
    run, occurrence, job, long_task = begun
    assert await pat.value("runs", run, "cancel_action", "run_id") is None
    assert await pat.value("scheduled_task_runs", occurrence) == "queued"
    assert await pat.value("subagent_batches", job) == "queued"
    assert await pat.value("mcp_tasks", long_task, "cancel_requested_at") is None
    assert await pat.value("scheduled_tasks", weekly) == "enabled"
    assert await pat.users.list_holds(ISSUER, SUBJECT) == [] and await pat.row() is None
    assert before


@pytest.mark.parametrize("what", ["runs", "occurrences", "jobs", "tasks"])
async def test_what_begins_between_the_list_and_the_request_is_not_asked_to_end(pat, what):
    """The list is read first and the account asked about after it, so that the list is from while it was off."""
    weekly = await pat.schedule()
    old = {"runs": pat.run, "jobs": pat.job, "tasks": pat.task, "occurrences": lambda: pat.occurrence(weekly)}
    store, listing = {
        "runs": (pat.reach.runs, "list_active_by_user"),
        "jobs": (pat.reach.batches, "list_active_by_user"),
        "tasks": (pat.reach.tasks, "list_active_by_user"),
        "occurrences": (pat.reach.schedules, "list_queued_occurrences"),
    }[what]
    await pat.off()
    read, begun = getattr(store, listing), []

    async def turned_on_just_before(*arguments):
        if not begun:
            await pat.on()
            begun.append(await old[what]())
        return await read(*arguments)

    setattr(store, listing, turned_on_just_before)
    await pat.look()
    table, key, column, untouched = {
        "runs": ("runs", "run_id", "cancel_action", None),
        "jobs": ("subagent_batches", "id", "status", "queued"),
        "tasks": ("mcp_tasks", "id", "cancel_requested_at", None),
        "occurrences": ("scheduled_task_runs", "id", "status", "queued"),
    }[what]
    assert await pat.value(table, begun[0], column, key) == untouched


async def test_off_again_is_a_new_act_that_the_old_worker_can_t_write_to(pat):
    await pat.run()
    await pat.off()
    await pat.lease_runs_out()
    claim = await account_work.claim(pat.reach.sf, pat.id)
    await pat.on()
    await pat.off()
    assert not await account_work.still_mine(pat.reach.sf, claim, "runs")
    assert not await account_work.report(pat.reach.sf, claim, [], pause=0)
    assert (await pat.row())["act_id"] != claim.act_id
    assert await pat.work() == STOPPING


async def test_the_command_does_the_work_itself_and_leaves_the_rest_to_the_server(pat):
    run = await pat.run()
    document = await pat.command.run("disable", issuer=ISSUER, subject=SUBJECT)
    assert document["runs_unconfirmed"] == [run] and document["returncode"] == EXIT_UNCONFIRMED_RUNS
    assert document["work"] == STOPPING
    assert (await pat.row())["lease_expires_at"] == 0, "the server need not wait for a command that is over"
    await pat.server().look()
    await pat.run_ends(run)
    await pat.limit_passes()
    await pat.look()
    assert await pat.work() is None


async def test_the_server_waits_while_the_command_works_and_goes_on_when_it_died(pat, monkeypatch):
    run = await pat.run()
    entered = asyncio.Event()

    async def never(*_args, **_options):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(pat.command, "_wait_for_terminal", never)
    command = asyncio.create_task(pat.command.run("disable", issuer=ISSUER, subject=SUBJECT))
    await asyncio.wait_for(entered.wait(), 20)
    epoch = (await pat.row())["epoch"]
    await pat.server().look()
    assert (await pat.row())["epoch"] == epoch, "the command holds the row"
    command.cancel()
    await asyncio.gather(command, return_exceptions=True)
    await pat.run_ends(run)
    await pat.limit_passes()
    await pat.look()
    assert await pat.work() is None


async def test_what_could_not_be_turned_on_again_is_tried_by_the_server(pat, monkeypatch):
    weekly = await pat.schedule()
    await pat.off()
    monkeypatch.setattr(pat.command._schedules, "restore_held", _fails)
    document = await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
    assert document["stayed_off"] == [{"surface": "schedules", "id": weekly, "reason": "restore_failed"}]
    assert (await pat.row())["kind"] == "restoring" and await pat.work() is None, "an account that is on shows nothing"
    await pat.look()
    assert (await pat.row())["detail"]["restores"] == 1

    monkeypatch.undo()
    await pat.look()
    assert await pat.value("scheduled_tasks", weekly) == "enabled"
    assert await pat.users.list_holds(ISSUER, SUBJECT) == [] and await pat.row() is None


async def _fails(*_args, **_options):
    raise OSError("the disk is full")


async def test_turning_on_without_the_rest_leaves_nothing_for_the_server(pat):
    await pat.schedule()
    await pat.run()
    await pat.off()
    await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT)
    assert await pat.row() is None and await pat.users.list_holds(ISSUER, SUBJECT) == []


async def test_a_server_that_starts_writes_the_record_a_release_before_did_not_keep(pat):
    """That one stored the schedule without asking about the account, and no command looked again."""
    await pat.off()
    with unasked():
        late = await pat.schedule()
    await pat.server().repair()
    assert (await pat.value("scheduled_tasks", late), [target for _, target, _ in await pat.users.list_holds(ISSUER, SUBJECT)]) == ("paused", [late])


async def test_a_server_that_starts_removes_nothing_of_an_account_a_release_before_let_go(pat, installation):
    """That one kept what the person had. Only somebody who asks for the deletion ends that."""
    await pat.off()
    await installation.write("DELETE FROM account_work")
    await installation.write("DELETE FROM account_acts")
    await installation.write("UPDATE users SET released_at = created_at WHERE id = :owner", owner=pat.id)
    asked = []

    class Removal:
        async def look(self, mine, still):
            asked.append(mine.account_id)
            return []

    server = account_work.AccountWork(pat.reach, removal=Removal())
    await server.start()
    try:
        for _ in range(3):
            server.wake()
            await asyncio.sleep(0.2)
        await server.repair()
        await server.look()
        assert asked == [] and await pat.row() is None
        async with installation.sf() as session, session.begin():
            await account_work.begin(session, [pat.id], account_work.DELETING)
        await installation.write("UPDATE account_work SET asked_at = 1, lease_expires_at = 0")
        await server.look()
        assert asked == [pat.id]
    finally:
        await server.stop()


async def test_the_loop_begins_by_itself_and_stops_when_the_gateway_does(pat):
    run = await pat.run()
    server = pat.server()
    await server.start()
    try:
        await pat.off()
        server.wake()
        for _ in range(200):
            if await pat.value("runs", run, "cancel_action", "run_id"):
                break
            await asyncio.sleep(0.05)
        assert await pat.value("runs", run, "cancel_action", "run_id") == "interrupt"
    finally:
        await server.stop()
    assert not [task for task in asyncio.all_tasks() if "account-work" in task.get_name()]


WORKER = """
import asyncio, json, sys
from app.gateway.auth import account_work
from deerflow.persistence.engine import close_engine, get_session_factory, init_engine

async def main():
    options = json.loads(sys.argv[1])
    await init_engine(options.pop("backend"), **options)
    sf, loop = get_session_factory(), asyncio.get_running_loop()
    print("ready", flush=True)
    await loop.run_in_executor(None, sys.stdin.readline)
    mine = []
    for account_id in json.loads(sys.argv[2]):
        claim = await account_work.claim(sf, account_id)
        if claim is not None:
            mine.append([account_id, claim.epoch])
    print(json.dumps(mine), flush=True)
    await close_engine()

asyncio.run(main())
"""


async def test_of_two_processes_one_works_on_each_account(installation, database_options):
    people = [str((await installation.users.create_user(User(email=f"p{n}@example.com", oauth_provider="sso", oauth_id=f"p{n}", oauth_issuer=ISSUER))).id) for n in range(25)]
    for number in range(len(people)):
        await installation.users.disable_identity(ISSUER, f"p{number}", actor=OPERATOR)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(str(BACKEND / part) for part in (".", "packages/harness", "packages/extension-api"))}
    workers = [subprocess.Popen([sys.executable, "-c", WORKER, json.dumps(database_options), json.dumps(people)], cwd=BACKEND, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for _ in range(2)]
    try:
        for worker in workers:
            assert await asyncio.to_thread(worker.stdout.readline) == "ready\n"
        for worker in workers:
            worker.stdin.write("go\n")
            worker.stdin.flush()
        taken = [json.loads(await asyncio.to_thread(worker.stdout.readline)) for worker in workers]
    finally:
        for worker in workers:
            worker.kill()
            worker.communicate()
    assert Counter(account for mine in taken for account, _ in mine) == Counter(people)
    assert {epoch for mine in taken for _, epoch in mine} == {2}
