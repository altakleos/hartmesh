"""Once an account is off nothing begins for it any more, also not by a request that was let in just before."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import sqlalchemy as sa
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession
from support.account_installation import ISSUER, PASSWORD, set_up, unasked
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_account_work import STOPPING, SUBJECT
from test_account_work import pat as pat

from app.gateway.auth import account_acts, account_work
from app.scheduler.service import ScheduledTaskService
from deerflow.persistence.run import sql as run_store
from deerflow.persistence.scheduled_task_runs import ScheduledTaskAdmissionRejected
from deerflow.persistence.user.access import AccountIsOff

pytestmark = pytest.mark.asyncio


async def _atomic_run(pat, **options):
    run_id = f"run-{uuid4().hex}"
    options = {"user_id": pat.id, "owner_worker_id": "worker", "lease_expires_at": None, **options}
    await pat.reach.runs.create_thread_operation_atomic(run_id, thread_id=f"thread-{run_id}", **options)
    return run_id


async def _failed_item(pat):
    """A large job that ended with a part that failed, which its owner may try again."""
    job = await pat.job()
    [item] = await pat.reach.batches.claim_items(now=datetime.now(UTC), lease_owner="worker", lease_seconds=60, limit=1)
    await pat.reach.batches.mark_item_running(item["id"], lease_owner="worker", now=datetime.now(UTC))
    from deerflow.persistence.subagent_batches.model import SubagentBatchItemRow, SubagentBatchRow

    async with pat.reach.sf() as session, session.begin():
        await session.execute(sa.update(SubagentBatchItemRow).values(status="failed", stop_reason="failed", lease_owner=None, lease_expires_at=None))
        await session.execute(sa.update(SubagentBatchRow).values(status="failed"))
    return job, item["id"]


async def _paused_job(pat):
    job = await pat.job()
    await pat.reach.batches.pause_batch(job, user_id=pat.id)
    return job


# What a request needs that began before, and what it then does.
BEGINS = {
    "a run": (None, lambda pat, _: pat.run()),
    "a run in a conversation": (None, lambda pat, _: _atomic_run(pat)),
    "a run that replaces another": (None, lambda pat, _: _atomic_run(pat, multitask_strategy="interrupt")),
    "a large job": (None, lambda pat, _: pat.job()),
    "a part of a large job once more": (_failed_item, lambda pat, had: pat.reach.batches.retry_item(*had, user_id=pat.id)),
    "a paused large job": (_paused_job, lambda pat, had: pat.reach.batches.resume_batch(had, user_id=pat.id)),
    "a schedule": (None, lambda pat, _: pat.schedule()),
    "a schedule turned on": (lambda pat: pat.schedule(), lambda pat, had: pat.reach.schedules.update(had, user_id=pat.id, updates={"status": "enabled"})),
    "a schedule run by hand": (lambda pat: pat.schedule(), lambda pat, had: pat.occurrence(had)),
}
WORK = ("runs", "subagent_batches", "subagent_batch_items", "scheduled_tasks", "scheduled_task_runs")


async def _stored(installation):
    return [sorted((str(row.get("run_id") or row["id"]), row["status"]) for row in await installation.rows(table)) for table in WORK]


@pytest.mark.parametrize("what", BEGINS)
async def test_a_request_let_in_before_begins_nothing_after(pat, installation, what):
    prepare, begin = BEGINS[what]
    had = await prepare(pat) if prepare is not None else None
    await pat.off()
    before = await _stored(installation)
    with pytest.raises(AccountIsOff):
        await begin(pat, had)
    assert await _stored(installation) == before

    await pat.on()
    assert await begin(pat, had), "and once they are back it begins"


async def test_the_scheduler_hears_that_its_occurrence_was_not_taken(pat):
    from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository

    weekly = await pat.schedule()
    await pat.off()
    values = {"run_record_id": "late", "task_id": weekly, "thread_id": "t", "scheduled_for": datetime.now(UTC), "trigger": "manual", "status": "queued"}
    with pytest.raises(ScheduledTaskAdmissionRejected) as refused:
        await ScheduledTaskRunRepository(pat.reach.sf).create(**values, coordinate_with_task=True, expected_task_user_id=pat.id)
    assert refused.value.reason == "stale"


async def test_a_long_task_that_runs_elsewhere_is_kept_and_asked_to_end_at_once(pat):
    """It has begun on another server, so not to know of it would be worse."""
    await pat.off()
    values = {"thread_id": "t", "expected_thread_incarnation": None, "run_id": None, "tool_call_id": None, "server_name": "files", "driver_name": "ordinary", "task_name": "Export", "result": None, "result_preview": None}
    values |= {"result_truncated": False, "result_artifact": None, "error": None, "input_required": None, "next_poll_at": datetime.now(UTC)}
    from deerflow.persistence.thread_meta.model import ThreadMetaRow

    async with pat.reach.sf() as session, session.begin():
        session.add(ThreadMetaRow(thread_id="t", user_id=pat.id))
    await pat.reach.tasks.create(task_id="late", user_id=pat.id, remote_task_id="there-1", status="working", **values)
    await pat.reach.tasks.create(task_id="over", user_id=pat.id, remote_task_id="there-2", status="completed", **values)
    assert await pat.value("mcp_tasks", "late", "cancel_requested_at") and await pat.value("mcp_tasks", "late", "next_cancel_at")
    assert await pat.value("mcp_tasks", "over", "cancel_requested_at") is None


async def test_turning_off_waits_for_a_run_that_is_being_stored_and_then_ends_it(pat, monkeypatch):
    held, go_on, hold = asyncio.Event(), asyncio.Event(), run_store.hold_account

    async def slowly(*args):
        on = await hold(*args)
        held.set()
        await go_on.wait()
        return on

    monkeypatch.setattr(run_store, "hold_account", slowly)
    beginning = asyncio.create_task(pat.run())
    await asyncio.wait_for(held.wait(), 10)
    turning_off = asyncio.create_task(pat.off())
    await asyncio.sleep(0.3)
    assert not turning_off.done()
    go_on.set()
    run = await beginning
    await turning_off
    await pat.look()
    assert await pat.value("runs", run, "cancel_action", "run_id") == "interrupt"


async def test_a_run_that_arrives_while_the_account_is_being_turned_off_waits_and_is_refused(pat, installation, monkeypatch):
    written, go_on, begin = asyncio.Event(), asyncio.Event(), account_work.begin

    async def slowly(*args, **options):
        written.set()
        await go_on.wait()
        return await begin(*args, **options)

    monkeypatch.setattr(account_work, "begin", slowly)
    turning_off = asyncio.create_task(pat.off())
    await asyncio.wait_for(written.wait(), 10)
    beginning = asyncio.create_task(pat.run())
    await asyncio.sleep(0.3)
    assert not beginning.done()
    go_on.set()
    await turning_off
    with pytest.raises(AccountIsOff):
        await beginning
    assert await installation.rows("runs") == []


async def test_a_request_held_open_while_the_account_is_turned_off_is_answered_as_signed_out(installation, monkeypatch):
    """The sign-in is checked before the body is read, so whoever sends the body slowly is already inside."""
    from app.gateway.routers import thread_runs
    from deerflow.persistence.thread_meta.sql import ThreadMetaRepository

    async def start_run(body, thread_id, request: Request, **_options):
        user = request.state.user
        await run_store.RunRepository(installation.sf).put("late", thread_id=thread_id, user_id=str(user.id), status="pending")

    monkeypatch.setattr(thread_runs, "start_run", start_run)
    async with installation.browser() as browser:
        await set_up(browser)
        await installation.provider.create_user("other@example.com", PASSWORD, system_role="admin")
        owner = await installation.users.get_user_by_email("owner@example.com")

        chats = installation.app.state.thread_store = ThreadMetaRepository(installation.sf)
        await chats.create("the-chat", user_id=str(owner.id))

        async def body():
            yield b'{"input": {"messages": []},'
            await installation.users.disable_identity(*account_acts.local_identity(owner.id), actor=account_acts.OPERATOR)
            yield b'"metadata": {}}'

        headers = {"X-CSRF-Token": browser.cookies["csrf_token"], "Content-Type": "application/json"}
        answer = await browser.post("/api/threads/the-chat/runs", content=body(), headers=headers)
    assert answer.status_code == 401 and answer.json()["detail"]["code"] == "account_disabled", answer.text
    assert await installation.rows("runs") == []


# --- one look over everything before it is said to be over ----------------------------------------


@pytest.mark.parametrize("what", ["run", "waiting", "launching", "job", "task"])
async def test_what_is_there_at_the_end_keeps_the_work_open(pat, monkeypatch, what):
    """It appears after its own step has looked, as from a request of an earlier release that still runs beside this one."""
    made = {"run": pat.run, "job": pat.job, "task": pat.task}
    weekly = await pat.schedule()
    server, take_step = pat.server(), account_work.AccountWork._take_step

    async def and_then_something(self, mine, step):
        found = await take_step(self, mine, step)
        if step == account_work.STEPS[-1] and not appeared:
            with unasked():
                appeared.append(await (made[what]() if what in made else pat.occurrence(weekly, {"waiting": "queued"}.get(what, what))))
        return found

    appeared = []
    monkeypatch.setattr(account_work.AccountWork, "_take_step", and_then_something)
    await pat.off()
    await pat.limit_passes()
    await pat.look(server)
    assert appeared and await pat.row() is not None
    await pat.look(server)
    if what == "run":
        assert await pat.value("runs", appeared[0], "cancel_action", "run_id") == "interrupt"


async def test_a_run_that_goes_on_is_a_reason_not_to_say_that_the_sandboxes_ended(pat, monkeypatch):
    run = await pat.run()
    await pat.off()

    async def nothing(_mine):
        return []

    server = pat.server()
    monkeypatch.setattr(server, "_runs", nothing)
    await pat.limit_passes()
    await pat.look(server)
    assert await pat.row() is not None and pat.sandboxes.asked == []
    await pat.run_ends(run)
    await pat.look(server)
    assert await pat.work() is None and pat.sandboxes.asked == [pat.id]


# --- what a private synth keeps running ------------------------------------------------------------


async def _workspace(session: AsyncSession, name, owner, *, sharing="private", phase="active"):
    """A synth with its files and the container that works on them."""
    from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceRow
    from deerflow.persistence.spaces.lifecycle import SpaceAttachmentRow, SpaceMountRow
    from deerflow.persistence.spaces.model import SpaceRow

    now = datetime.now(UTC)
    session.add(SpaceRow(id=f"home-{name}", name=name, mode="native", custody_kind="company", status="active", generation=1, backing_handle=f"b-{name}"))
    session.add(AgentDefinitionRevisionRow(revision=f"rev-{name}", owner_id=owner, config={}, soul=""))
    session.add(SpaceAttachmentRow(id=f"box-{name}", incarnation=name, actor_kind="nonhuman", actor_id=f"agent:{name}", host_id="host", container_id=name, phase=phase))
    await session.flush()
    session.add(SpaceMountRow(attachment_id=f"box-{name}", space_id=f"home-{name}", generation=1, alias="home", writable=True))
    fields = {"id": name, "principal_id": f"agent:{name}", "name": name, "home_id": f"home-{name}", "sharing": sharing, "status": "active", "generation": 1, "creator_id": owner, "creation_id": name, "creation_request": {}}
    session.add(AgentInstanceRow(**fields, owner_id=owner, owner_set_how="created", definition_revision=f"rev-{name}", created_at=now, updated_at=now))


async def test_the_container_of_a_private_synth_counts_until_it_has_stopped(pat, installation):
    async with pat.reach.sf() as session, session.begin():
        await _workspace(session, "mine", pat.id)
        await _workspace(session, "over", pat.id, phase="fenced")
        await _workspace(session, "team", pat.id, sharing="shared")
        await _workspace(session, "ben", "ben")
    await pat.off()
    await pat.limit_passes()
    await pat.look()
    assert (await pat.row())["detail"] == {"sandboxes": 1}
    assert await pat.work() == {"state": "unconfirmed", "can_retry": True, "repeated": False}
    await installation.write("UPDATE storage_space_attachments SET phase = 'fenced' WHERE id = 'box-mine'")
    await pat.look()
    assert await pat.work() is None


async def test_the_gateway_that_has_the_container_of_a_private_synth_stops_it(pat):
    from types import SimpleNamespace

    from app.gateway.account_ends import HereEnds

    asked = []

    async def request_recycle(*args):
        asked.append(args)
        return True

    homes = {f"home-{name}": SimpleNamespace(instance_id=name, home_id=f"home-{name}", attachment_id=f"box-{name}") for name in ("mine", "team", "ben")}
    registry = SimpleNamespace(homes=homes, request_recycle=request_recycle)
    async with pat.reach.sf() as session, session.begin():
        await _workspace(session, "mine", pat.id)
        await _workspace(session, "team", pat.id, sharing="shared")
        await _workspace(session, "ben", "ben")
    here = HereEnds(pat.reach, browsers=lambda: None, synths=lambda: registry)
    await here.look(set())
    await pat.off()
    await here.look({pat.id})
    await here.settled()
    assert asked == [("mine", "home-mine", "box-mine", "idle")]


# --- one that hangs -------------------------------------------------------------------------------


async def test_a_browser_or_a_tool_session_that_does_not_close_holds_nobody_up(pat, installation, monkeypatch):
    from types import SimpleNamespace

    from app.gateway import account_ends
    from deerflow.persistence.thread_meta.model import ThreadMetaRow

    monkeypatch.setattr(account_ends, "CLOSE_SECONDS", 2)
    asked, never = [], asyncio.Event()

    async def close(what):
        asked.append(what)
        if what in ("chat-pat", frozenset({pat.id})):
            await never.wait()
        elif what in open_here:
            open_here.remove(what)

    open_here = ["chat-pat", "chat-two"]
    async with pat.reach.sf() as session, session.begin():
        for chat, owner in (("chat-pat", pat.id), ("chat-ann", "ann"), ("chat-two", pat.id)):
            session.add(ThreadMetaRow(thread_id=chat, user_id=owner))
    browsers = SimpleNamespace(threads=lambda: list(open_here), close_session=close)
    sessions = SimpleNamespace(owners=lambda: {pat.id}, close_for_owners=lambda owners: close(frozenset(owners)))
    here = account_ends.HereEnds(pat.reach, browsers=lambda: browsers, tool_sessions=lambda: sessions)
    await pat.off()
    async with asyncio.timeout(1.5):
        await here.look({pat.id})
        await asyncio.sleep(0)
        await here.look({pat.id})
        await asyncio.sleep(0)
    assert sorted(map(str, asked)) == sorted(map(str, ["chat-pat", "chat-two", frozenset({pat.id})])), "one that is being closed is not asked again"
    await asyncio.wait_for(here.settled(), 10)
    await here.look({pat.id})
    await asyncio.sleep(0)
    assert asked.count("chat-pat") == 2, "after its time it is tried again"
    await here.stop()
    assert not [task for task in asyncio.all_tasks() if "account-ends" in task.get_name()]


async def test_a_sandbox_that_does_not_stop_holds_no_other_account_up(pat, monkeypatch):
    import threading

    from app.gateway import account_ends

    never, asked = threading.Event(), []

    def stop_for_user(user):
        asked.append(user)
        if user == pat.id:
            never.wait(10)

    from types import SimpleNamespace

    reach = SimpleNamespace(sf=pat.reach.sf, sandboxes=lambda _start: SimpleNamespace(stop_for_user=stop_for_user))
    here = account_ends.HereEnds(reach, browsers=lambda: None)
    try:
        await pat.off()
        await here.look(set())
        async with pat.reach.sf() as session, session.begin():
            from deerflow.persistence.user.access import AccountWorkRow

            session.add(AccountWorkRow(account_id="ann", kind="stopping", act_id="a", started_at=0, asked_at=0, deadline_at=0, tries=1, state="running", can_retry=True, detail={}, epoch=1, lease_expires_at=0))
        await here.look(set())
        for _ in range(100):
            if len(asked) == 2:
                break
            await asyncio.sleep(0.02)
        assert sorted(asked) == sorted([pat.id, "ann"])
    finally:
        never.set()
        await here.settled()


async def test_a_provider_that_does_not_answer_is_asked_once_and_the_work_goes_on(pat, monkeypatch):
    import threading

    never, asked = threading.Event(), []

    def stop_for_user(user):
        asked.append(user)
        never.wait(10)
        return 0

    monkeypatch.setattr(account_work, "SANDBOX_SECONDS", 0.1)
    pat.sandboxes.stop_for_user = stop_for_user
    server = pat.server()
    try:
        await pat.off()
        for _ in range(2):
            await pat.look(server)
            assert (await pat.row())["detail"] == {"sandboxes": 1}
        assert asked == [pat.id] and await pat.work() == STOPPING
    finally:
        never.set()


# --- a held schedule ------------------------------------------------------------------------------


async def test_an_edit_that_lands_after_the_refusal_leaves_the_schedule_to_come_back(pat):
    weekly = await pat.schedule()
    await pat.off()
    assert (await pat.reach.schedules.update(weekly, user_id=pat.id, updates={"title": "Mine"}))["title"] == "Mine"
    assert (await pat.reach.schedules.update(weekly, user_id=pat.id, updates={"status": "paused"}))["status"] == "paused"
    assert [target for _, target, _ in await pat.users.list_holds(ISSUER, SUBJECT)] == [weekly]
    document = await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
    assert document["restored"]["schedules"] == [weekly] and await pat.value("scheduled_tasks", weekly) == "enabled"


async def test_a_pause_that_lands_after_the_refusal_leaves_it_to_come_back_too(pat):
    weekly = await pat.schedule()
    await pat.off()
    assert await pat.reach.schedules.pause_with_queue_cancellation(weekly, user_id=pat.id, error="paused", now=datetime.now(UTC) + timedelta(seconds=1)) == "paused"
    assert [target for _, target, _ in await pat.users.list_holds(ISSUER, SUBJECT)] == [weekly]


# How the scheduler finds a task whose time has come.
FOUND = {
    "waiting": {},
    "taken by a process that died": {"status": "running", "lease_owner": "gone", "lease_expires_at": datetime(2020, 1, 1, tzinfo=UTC)},
    "left running by a failed start": {"status": "running"},
}


@pytest.mark.parametrize("kind", ["cron", "once"])
@pytest.mark.parametrize("found", FOUND)
async def test_a_task_that_is_due_is_not_taken_while_the_account_is_off_and_is_not_stuck_afterwards(pat, found, kind):
    from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

    async def taken(now):
        return [task["id"] for task in await pat.reach.schedules.claim_due_tasks(now=now, lease_owner="me", lease_seconds=60, limit=5)]

    async def write(**values):
        async with pat.reach.sf() as session, session.begin():
            await session.execute(sa.update(ScheduledTaskRow).where(ScheduledTaskRow.id == task_id).values(**values))

    task_id, now, soon = await pat.schedule(), datetime.now(UTC), datetime.now(UTC) + timedelta(days=30)
    spec = {"schedule_type": "once", "schedule_spec": {"run_at": soon.isoformat()}} if kind == "once" else {}
    # The thread is one no run can use, so starting it by hand fails before there is an occurrence.
    await write(next_run_at=now - timedelta(minutes=1), thread_id="old.thread", **spec, **FOUND[found])
    before = await pat.reach.schedules.get(task_id, user_id=pat.id)

    await pat.off()
    assert await taken(now) == []

    async def never(**_):
        raise AssertionError("started")

    # Asked for by hand just before, and reported only now.
    service = ScheduledTaskService(task_repo=pat.reach.schedules, task_run_repo=ScheduledTaskRunRepository(pat.reach.sf), launch_run=never, poll_interval_seconds=60, lease_seconds=60, max_concurrent_runs=1)
    assert (await service.dispatch_task(before, now=now, trigger="manual"))["outcome"] == "failed"
    assert await pat.value("scheduled_tasks", task_id) == "paused"
    assert await taken(now + timedelta(hours=1)) == []

    await pat.command.run("enable", issuer=ISSUER, subject=SUBJECT, restore_held=True)
    assert await pat.value("scheduled_tasks", task_id) == "enabled"
    assert await taken(soon + timedelta(days=8)) == [task_id]
