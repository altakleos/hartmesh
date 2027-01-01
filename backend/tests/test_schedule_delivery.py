"""A final controlled service call outlives its originating launch."""

import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
import sqlalchemy as sa
from _recovery_fields import arguments
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from support.account_cases import Accounts
from support.action_receiver import question
from support.action_receiver import review_case as review_case
from test_action_store import action_engine as action_engine

from app.scheduler.service import ScheduledTaskService
from deerflow.persistence.base import Base
from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.runtime import result_history
from deerflow.scheduler.final_steps import FinalSteps

DAY = timedelta(days=1)


class Clock:
    now = datetime(2027, 2, 1, 9, tzinfo=UTC)


class Schedule:
    def __init__(self, c, engine, clock):
        self.case, self.engine, self.clock = c, engine, clock
        self.starts = []
        self.restart()

    def restart(self):
        self.case.reopen()
        self.steps = FinalSteps(self.case.store)
        self.sf = self.steps.sessions(self.engine)
        self.tasks = ScheduledTaskRepository(self.sf)
        self.runs = ScheduledTaskRunRepository(self.sf)

        async def launch(**kw):
            self.starts.append(kw)
            return {"run_id": f"run-{len(self.starts)}", "thread_id": kw["thread_id"]}

        self.service = ScheduledTaskService(task_repo=self.tasks, task_run_repo=self.runs, launch_run=launch, poll_interval_seconds=5, lease_seconds=120, max_concurrent_runs=1)

    async def task(self, mode="reuse_thread", name="first", due=None):
        return await self.tasks.create(
            task_id=name,
            user_id="actor",
            thread_id="topic" if mode == "reuse_thread" else None,
            context_mode=mode,
            assistant_id=None,
            title="Weekly planning",
            prompt="Check the next date",
            schedule_type="interval",
            schedule_spec={"every_seconds": 86400},
            timezone="UTC",
            next_run_at=due or self.clock.now,
        )

    async def poll(self):
        await self.service.run_once(now=self.clock.now)

    async def manual(self):
        return await self.service.dispatch_task(await self.tasks.get("first", user_id="actor"), now=self.clock.now, trigger="manual")

    def review(self, wait=259200):
        c = self.case
        return self.steps.review(self.origin, c.host, c.adapter, wait_seconds=wait)

    async def prepare(self, wait=259200, *, args=None):
        row = await self.runs.get_active_run("first")
        self.origin = self.steps.origin("first", row["id"], row["run_id"], "actor")
        c = self.case
        c.host.authority = replace(c.host.authority, work=self.origin.work)
        review = self.review(wait)
        with result_history.bind(self.origin.work, result_history.History("local")):
            self.key = review.create(review.issue(), arguments() if args is None else args, time.time() + 864000)
        return review


@pytest_asyncio.fixture
async def plan(review_case, monkeypatch):
    c = review_case
    c.accounts = Accounts(c, personal=True)
    c.host.warnings = ("approval",)
    from test_scheduled_task_manual_claim import TABLES

    from deerflow.persistence.user.access import IdentityHoldRow

    Base.metadata.create_all(c.engine, tables=[*TABLES, IdentityHoldRow.__table__])
    url = c.engine.url
    engine = create_async_engine(url.set(drivername="sqlite+aiosqlite") if url.drivername == "sqlite" else url)
    clock = Clock()
    monkeypatch.setattr(time, "time", lambda: clock.now.timestamp())
    FinalSteps.provision(c.store)
    try:
        yield Schedule(c, engine, clock)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["reuse_thread", "fresh_thread_per_run"])
@pytest.mark.parametrize("manual", [False, True])
async def test_later_dates_do_not_resume_a_wait(plan, mode, manual):
    p = plan
    start = p.clock.now
    await p.task(mode, due=start + DAY if manual else start)
    if manual:
        assert (await p.manual())["outcome"] == "launched"
    else:
        await p.poll()
    assert len(p.starts) == 1
    r = await p.prepare()
    token = r.view(p.key)["decision"]
    await p.steps.drained(p.sf, p.origin, now=start)
    assert await p.runs.count_active_runs() == 0
    assert (await p.manual())["outcome"] == "conflict"
    p.clock.now += DAY
    p.restart()
    await p.poll()
    assert len(p.starts) == 1
    assert p.steps.skips(p.origin, p.case.host) == [start + DAY]
    p.clock.now += timedelta(hours=1)
    r = p.review()
    r.answer(p.key, token, "approve")
    assert (await p.manual())["outcome"] == "conflict"
    assert r.send(p.key) == "success"
    assert p.case.counts() == (1, 0, 1)
    p.clock.now = start + 2 * DAY
    await p.poll()
    assert len(p.starts) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["pause", "note", "prompt", "zone", "limit", "date", "withdraw", "extend", "remove", "schedule"])
async def test_standing_choice_is_for_an_uninterrupted_task(plan, change):
    p = plan
    await p.task()

    async def edit(**updates):
        await p.tasks.update("first", user_id="actor", updates=updates)

    start = p.clock.now
    end = start + DAY * 20
    await edit(max_runs=8, end_at=end)
    await p.poll()
    host = p.case.host
    host.warnings = ()
    host.may_grant = lambda task, auth: True
    host.task_permission = p.steps.allowance("first", host)
    r = await p.prepare()
    p.case.receiver.responses = [question()]
    assert r.send(p.key) == "service"
    token = r.view(p.key)["decision"]
    await p.steps.drained(p.sf, p.origin, now=start)
    if change == "pause":
        await edit(status="paused")
        await edit(status="enabled")
    elif change == "note":
        await p.tasks.append_standing_note("first", user_id="actor", note="Read the current date")
    elif change == "withdraw":
        host.task_permission = None
    else:
        field, original, replacement = {
            "prompt": ("prompt", "Check the next date", "Recheck the next date"),
            "zone": ("timezone", "UTC", "Europe/London"),
            "limit": ("max_runs", 8, None),
            "date": ("end_at", end, end + DAY),
            "extend": ("max_runs", 8, 12),
            "remove": ("end_at", end, None),
            "schedule": ("schedule_spec", {"every_seconds": 86400}, {"every_seconds": 90000}),
        }[change]
        await edit(**{field: replacement})
        await edit(**{field: original})
    p.restart()
    r = p.review()
    if change != "pause":
        with pytest.raises(ValueError):
            r.answer(p.key, token, "ALLOW")
        assert r.view(p.key)["state"] == "review"
        assert p.case.counts() == (1, 0, 0)
        r.cancel(p.key)
        p.clock.now += DAY
        await p.poll()
        next_review = await p.prepare()
        assert next_review.view(p.key)["state"] == "review"
    else:
        r.answer(p.key, token, "ALLOW")
        assert r.send(p.key) == "success"
        assert p.case.counts() == (1, 1, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("wait,skipped", [(86400, False), (86401, True)])
async def test_expiry_without_a_sweep(plan, wait, skipped):
    p = plan
    await p.task()
    await p.poll()
    r = await p.prepare(wait)
    v = r.view(p.key)
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    p.restart()
    p.clock.now += DAY + timedelta(seconds=2)
    await p.poll()
    assert len(p.starts) == (1 if skipped else 2)
    with pytest.raises(ValueError):
        p.review().answer(p.key, v["decision"], "approve")
    assert p.steps.outcome(p.origin, p.case.host) == "expired"
    assert p.case.counts() == (0, 0, 0)


@pytest.mark.asyncio
async def test_delayed_poll_and_repeated_questions(plan):
    p = plan
    await p.task()
    await p.poll()
    r = await p.prepare()
    token = r.view(p.key)["decision"]
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    with pytest.raises(ValueError):
        p.case.reviews.answer(p.key, token, "approve")
    r.answer(p.key, token, "approve")
    p.case.receiver.responses = [question(), question()]
    assert r.send(p.key) == "service"
    for expected in ("service", "success"):
        p.restart()
        r = p.review()
        v = r.view(p.key)
        r.answer(p.key, v["decision"], "ALLOW")
        if expected == "success":
            p.clock.now += DAY + timedelta(hours=1)
        assert r.send(p.key) == expected
    assert p.case.counts() == (1, 2, 1)
    await p.poll()
    assert len(p.starts) == 1
    assert p.steps.skips(p.origin, p.case.host) == [p.clock.now - timedelta(hours=1)]


@pytest.mark.asyncio
@pytest.mark.parametrize("cause", ["withdraw", "disconnect", "owner", "delete", "cancel", "retire"])
async def test_recovery_does_not_answer_old_questions(plan, cause):
    from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
    from deerflow.persistence.scheduled_task_runs.retirement import EXECUTION_RETIREMENT_PENDING
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

    p = plan
    await p.task()
    await p.poll()
    r = await p.prepare()
    v = r.view(p.key)
    if cause == "retire":
        async with p.sf.begin() as session:
            row = await session.get(ScheduledTaskRunRow, p.origin.occurrence)
            row.status, row.lease_owner = "failed", EXECUTION_RETIREMENT_PENDING
        with pytest.raises(ValueError):
            await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    else:
        await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    if cause == "withdraw":
        p.case.host.allowed = False
    if cause == "disconnect":
        p.case.accounts.save()
    if cause in ("owner", "delete", "cancel"):
        async with p.sf.begin() as session:
            task = await session.get(ScheduledTaskRow, "first")
            if cause == "delete":
                await session.delete(task)
            elif cause == "owner":
                task.user_id = "other"
            else:
                task.status = "cancelled"
    p.restart()
    with pytest.raises(ValueError):
        p.review().answer(p.key, v["decision"], "approve")
    assert p.steps.retire(p.origin, p.case.host, p.case.adapter)
    p.case.host.allowed = True
    with pytest.raises(ValueError):
        p.review().send(p.key)
    assert p.case.counts() == (0, 0, 0)
    if cause == "retire":
        assert await p.runs.count_active_runs() == 1
        p.clock.now += 4 * DAY
        await p.poll()
        assert len(p.starts) == 1 and await p.runs.count_active_runs() == 1
        assert await p.runs.confirm_execution_retirement(p.origin.occurrence, run_id=p.origin.run)
        assert await p.runs.count_active_runs() == 0


@pytest.mark.asyncio
async def test_polling_skips_are_private_and_paged(plan):
    p = plan
    await p.task()
    await p.poll()
    r = await p.prepare(wait=5 * 86400)
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    await p.task("fresh_thread_per_run", "other")
    await p.poll()
    assert len(p.starts) == 2
    await p.tasks.update("first", user_id="actor", updates={"thread_id": "elsewhere"})
    start = p.clock.now
    for _ in range(3):
        p.clock.now += DAY
        await p.poll()
        await p.poll()
    assert p.steps.skips(p.origin, p.case.host, limit=2) == [start + DAY, start + DAY * 2]
    assert p.steps.skips(p.origin, p.case.host, after=start + DAY * 2) == [start + DAY * 3]
    assert len(await p.runs.list_by_task("first")) == 1
    assert not await p.tasks.list_manageable_from_thread("actor", "elsewhere")
    p.case.host.user = "stranger"
    with pytest.raises(ValueError):
        p.steps.skips(p.origin, p.case.host)
    with pytest.raises(ValueError):
        r.view(p.key)
    assert p.case.counts() == (0, 0, 0)


@pytest.mark.asyncio
async def test_wait_keeps_prior_failure_and_run_count(plan):
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

    p = plan
    await p.task()
    async with p.sf.begin() as session:
        task = await session.get(ScheduledTaskRow, "first")
        task.last_error = "Earlier error"
        task.last_run_id = "earlier"
        task.last_thread_id = "earlier-topic"
    await p.poll()
    r = await p.prepare()
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    p.clock.now += DAY
    await p.poll()
    r.answer(p.key, r.view(p.key)["decision"], "cancel")
    task = await p.tasks.get("first", user_id="actor")
    assert (task["last_error"], task["last_run_id"], task["last_thread_id"], task["run_count"]) == ("Earlier error", "earlier", "earlier-topic", 1)
    assert p.steps.outcome(p.origin, p.case.host) == "cancelled"


@pytest.mark.asyncio
@pytest.mark.parametrize("offset,once", [(-1, False), (1, False), (1, True), (3, True)])
async def test_a_trial_leaves_earlier_or_one_time_work_due(plan, offset, once):
    p = plan
    now = p.clock.now
    due = now + DAY * offset
    await p.task(due=due)
    assert (await p.manual())["outcome"] == "launched"
    r = await p.prepare()
    await p.steps.drained(p.sf, p.origin, now=now)
    if once:
        await p.tasks.update("first", user_id="actor", updates={"schedule_type": "once", "schedule_spec": {"run_at": due.isoformat()}, "next_run_at": due})
    p.clock.now += DAY * 2
    await p.poll()
    assert len(p.starts) == 1
    r.answer(p.key, r.view(p.key)["decision"], "cancel")
    await p.poll()
    if offset < 0 or once:
        p.clock.now = max(due, p.clock.now)
        await p.poll()
        assert len(p.starts) == 2 and not p.steps.skips(p.origin, p.case.host)
    else:
        assert len(p.starts) == 1 and p.steps.skips(p.origin, p.case.host) == [due]


@pytest.mark.asyncio
@pytest.mark.parametrize("broken", ["overdue", "missing", "invalid"])
async def test_one_wait_cannot_starve_the_only_slot(plan, broken):
    from deerflow.scheduler.final_steps import _steps

    p = plan
    await p.task(due=p.clock.now - DAY if broken == "overdue" else p.clock.now + DAY)
    await p.manual()
    await p.prepare()
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    if broken == "missing":
        with p.case.engine.begin() as db:
            db.execute(_steps.delete())
    if broken == "invalid":
        await p.tasks.update("first", user_id="actor", updates={"schedule_spec": {"every_seconds": 0}})
    p.clock.now += DAY
    await p.task(name="other")
    await p.poll()
    assert len(p.starts) == 2 and (await p.runs.get_active_run("other"))
    if broken == "invalid":
        assert (await p.tasks.get("first", user_id="actor"))["status"] == "paused"


@pytest.mark.asyncio
async def test_shorter_service_expiry_uses_the_first_deadline(plan):
    p = plan
    await p.task()
    await p.poll()
    r = await p.prepare()
    v = r.view(p.key)
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    r.answer(p.key, v["decision"], "approve")
    earlier = time.time() + 86401
    p.case.receiver.responses = [question(expires=earlier)]
    assert r.send(p.key) == "service"
    service = r.view(p.key)
    assert service["expires"] == earlier and service["deadline"] == v["deadline"]
    p.clock.now += DAY + timedelta(seconds=1)
    p.restart()
    await p.poll()
    assert len(p.starts) == 1
    assert p.steps.outcome(p.origin, p.case.host) == "expired"
    assert datetime.fromisoformat((await p.tasks.get("first", user_id="actor"))["next_run_at"]) == p.clock.now + DAY - timedelta(seconds=1)
    p.steps.reap()
    p.steps.reap()
    with p.case.store.write() as rows:
        assert p.key not in rows["actions"]
    with pytest.raises(ValueError):
        p.review().answer(p.key, service["decision"], "ALLOW")
    assert p.case.counts() == (1, 0, 0)


def grant(p):
    host = p.case.host
    host.warnings = ()
    host.may_grant = lambda task, auth: True
    host.task_permission = p.steps.allowance("first", host)


@pytest.mark.asyncio
@pytest.mark.parametrize("separate", [True, False])
async def test_next_run_compares_real_work_after_uncertain_delivery(plan, separate):
    p = plan
    await p.task()
    await p.poll()
    grant(p)
    r = await p.prepare()
    assert r.view(p.key)["state"] == "ready"
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    original = p.case.adapter._send

    def lose(exchange):
        original(exchange)
        raise TimeoutError

    p.case.adapter._send = lose
    assert r.send(p.key) == "unknown"
    assert p.case.counts() == (1, 0, 1)
    p.restart()
    assert p.steps.outcome(p.origin, p.case.host) == "unknown"
    with pytest.raises(ValueError):
        p.review().send(p.key, retry=True)
    p.clock.now += DAY
    await p.poll()
    assert len(p.starts) == 2
    args = arguments()
    if separate:
        args["work"] = ["separate-event"]
    next_review = await p.prepare(args=args)
    v = next_review.view(p.key)
    assert v["state"] == ("ready" if separate else "review")
    assert v["risk"] == ("clear" if separate else "possible")
    assert p.case.counts() == (1, 0, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["refuse", "expire", "uncertain", "cancel"])
async def test_neutral_delivery_keeps_the_goal_streak(plan, mode):
    from deerflow.mcp.action_questions import Reply
    from deerflow.persistence.scheduled_task_runs.finalization import AUTO_PAUSE_LAST_ERROR, finalize_occurrence
    from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

    p = plan
    await p.task()

    async def miss():
        active = await p.runs.get_active_run("first")
        async with p.sf.begin() as session:
            task = await session.get(ScheduledTaskRow, "first", with_for_update=True)
            run = await session.get(ScheduledTaskRunRow, active["id"], with_for_update=True)
            run.goal_objective = "Check availability"
            assert await finalize_occurrence(session, task, run, status="unmet", error="unmet", finished_at=p.clock.now, run_id=run.run_id)

    for _ in range(2):
        await p.poll()
        await miss()
        p.clock.now += DAY
    await p.poll()
    r = await p.prepare(60)
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    if mode == "cancel":
        r.cancel(p.key)
    elif mode != "expire":
        r.answer(p.key, r.view(p.key)["decision"], "approve")
        if mode == "uncertain":
            p.case.receiver.responses = [Reply("lost")]
            assert r.send(p.key) == "unknown"
        else:
            p.case.receiver.responses = [question(), Reply("unsent")]
            assert r.send(p.key) == "service"
            r.answer(p.key, r.view(p.key)["decision"], "DENY")
            assert r.send(p.key) == "failed"
            assert p.steps.outcome(p.origin, p.case.host) == "refused"
    task = await p.tasks.get("first", user_id="actor")
    assert task["status"] == "enabled" and task["last_error"] == "unmet" and task["run_count"] == 3
    p.clock.now += DAY
    await p.poll()
    assert len(p.starts) == 4
    await miss()
    task = await p.tasks.get("first", user_id="actor")
    assert task["status"] == "paused" and task["last_error"] == AUTO_PAUSE_LAST_ERROR
    assert not p.case.effects()


@pytest.mark.asyncio
async def test_task_grant_and_chat_are_independent(plan):
    p = plan
    await p.task()
    c = p.case
    grant(p)
    typed = c.host.authority
    c.host.warnings = ("approval",)
    key = c.create()
    assert c.reviews.view(key)["state"] == "review"
    await p.poll()
    c.host.warnings = ()
    r = await p.prepare()
    assert r.view(p.key)["state"] == "ready"
    c.receiver.responses = [question()]
    assert r.send(p.key) == "service"
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    c.host.authority = typed
    c.host.warnings = ("approval",)
    c.reviews.cancel(key)
    assert c.reviews.view(c.create())["state"] == "review"
    with pytest.raises(ValueError):
        r.view(p.key)
    assert c.counts() == (1, 0, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["reserved", "departed", "receipt"])
@pytest.mark.parametrize("withdraw", ["account", "cancel", "withdraw"])
async def test_competing_answer_and_restart_at_handoff(plan, phase, withdraw):
    import asyncio
    from threading import Barrier, Event

    p = plan
    await p.task()
    await p.poll()
    r = await p.prepare()
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    choice = r.view(p.key)["decision"]
    gate = Barrier(2, timeout=20)

    def approve(review):
        gate.wait()
        try:
            review.answer(p.key, choice, "approve")
        except ValueError:
            return 0
        return 1

    p.restart()
    assert sum(await asyncio.gather(asyncio.to_thread(approve, r), asyncio.to_thread(approve, p.review()))) == 1
    receiver = p.case.adapter._send
    submit = p.case.adapter.submit
    started, release = Event(), Event()

    def pause():
        started.set()
        assert release.wait(30)

    def run(exchange, *, before_send):
        if phase == "reserved":
            pause()
        return submit(exchange, before_send=before_send)

    def answer(exchange):
        if phase == "departed":
            pause()
        reply = receiver(exchange)
        if phase == "receipt":
            pause()
        return reply

    p.case.adapter._send = answer
    p.case.adapter.submit = run
    p.clock.now += DAY
    work = asyncio.create_task(asyncio.to_thread(r.send, p.key))
    try:
        assert await asyncio.to_thread(started.wait, 20)
        p.restart()
        await asyncio.gather(p.poll(), p.poll())
        assert (await p.manual())["outcome"] == "conflict"
        assert len(p.starts) == 1 and p.steps.skips(p.origin, p.case.host) == [p.clock.now]
        if withdraw == "account":
            p.case.accounts.save()
        if withdraw == "cancel":
            await p.tasks.update("first", user_id="actor", updates={"status": "cancelled"})
        if withdraw == "withdraw":
            p.case.host.allowed = False
        assert p.steps.retire(p.origin, p.case.host, p.case.adapter)
    finally:
        release.set()
    with pytest.raises(ValueError):
        await work
    assert p.case.counts() == ((0, 0, 0) if phase == "reserved" else (1, 0, 1))
    with p.case.store.write() as rows:
        assert rows["actions"][p.key]["state"] == ("cancelled" if phase == "reserved" else "unknown")


@pytest.mark.asyncio
async def test_abandoned_departure_is_final_until_the_next_date(plan):
    p = plan
    await p.task()
    await p.poll()
    r = await p.prepare()
    r.answer(p.key, r.view(p.key)["decision"], "approve")
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    p.clock.now += DAY - timedelta(seconds=2)
    exchange, token = r._reserve(p.key, False)
    r._depart(p.key, exchange, token)
    reply = p.case.receiver.send(exchange)
    p.restart()
    p.clock.now += timedelta(seconds=80)
    await p.poll()
    assert p.steps.outcome(p.origin, p.case.host) == "unknown"
    assert len(p.starts) == 1
    with pytest.raises(ValueError):
        r._finish(p.key, token, exchange, reply)
    assert p.case.counts() == (1, 0, 1)
    p.clock.now += DAY
    await p.poll()
    assert len(p.starts) == 2


@pytest.mark.asyncio
async def test_end_of_work_and_decision_are_separate(plan):
    p = plan
    await p.task()
    await p.tasks.update("first", user_id="actor", updates={"max_runs": 1})
    await p.poll()
    r = await p.prepare()
    token = r.view(p.key)["decision"]
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    p.clock.now += DAY
    await p.poll()
    task = await p.tasks.get("first", user_id="actor")
    assert task["run_count"] == 1 and task["status"] == "completed" and task["next_run_at"] is None
    r.answer(p.key, token, "approve")
    assert r.send(p.key) == "success"
    assert p.case.counts() == (1, 0, 1)
    assert not p.steps.skips(p.origin, p.case.host)


@pytest.mark.asyncio
async def test_review_history_is_local_to_the_installation(plan):
    p = plan
    await p.task()
    await p.poll()
    r = await p.prepare()
    token = r.view(p.key)["decision"]
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    with pytest.raises(ValueError):
        p.steps.downgrade()
    p.restart()
    assert p.review().view(p.key)["decision"] == token
    r.cancel(p.key)
    p.steps.downgrade()
    assert not sa.inspect(p.case.engine).has_table("controlled_schedules")
    plain = ScheduledTaskRepository(async_sessionmaker(p.engine, expire_on_commit=False))
    before = await plain.get("first", user_id="actor")
    FinalSteps.provision(p.case.store)
    p.restart()
    assert await p.tasks.get("first", user_id="actor") == before
    with pytest.raises(ValueError):
        p.review().answer(p.key, token, "approve")
    p.clock.now += DAY
    await p.poll()
    assert len(p.starts) == 2 and p.case.counts() == (0, 0, 0)


@pytest.mark.asyncio
async def test_stale_worker_cannot_prepare_after_timeout(plan):
    from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
    from deerflow.persistence.scheduled_task_runs.retirement import EXECUTION_RETIREMENT_PENDING

    p = plan
    await p.task()
    await p.poll()
    row = await p.runs.get_active_run("first")
    p.origin = p.steps.origin("first", row["id"], row["run_id"], "actor")
    c = p.case
    c.host.authority = replace(c.host.authority, work=p.origin.work)
    r = p.review()
    issued = r.issue()
    async with p.sf.begin() as session:
        run = await session.get(ScheduledTaskRunRow, row["id"])
        run.status, run.lease_owner = "failed", EXECUTION_RETIREMENT_PENDING
    for attempt in (r, c.reviews):
        with pytest.raises(ValueError):
            attempt.create(issued, arguments(), time.time() + 300)
    assert await p.runs.count_active_runs() == 1 and c.counts() == (0, 0, 0)


@pytest.mark.asyncio
async def test_end_limit_during_wait_never_creates_skip(plan):
    p = plan
    await p.task()
    await p.tasks.update("first", user_id="actor", updates={"end_at": p.clock.now + timedelta(hours=1)})
    await p.poll()
    r = await p.prepare()
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    p.clock.now += DAY
    await p.poll()
    assert (await p.tasks.get("first", user_id="actor"))["status"] == "completed"
    assert not p.steps.skips(p.origin, p.case.host)
    r.cancel(p.key)
    assert len(p.starts) == 1


@pytest.mark.asyncio
async def test_clock_change_survives_another_edit(plan):
    from deerflow.scheduler.schedules import next_run_at

    p = plan
    p.clock.now = datetime(2027, 3, 13, 14, tzinfo=UTC)
    await p.task()
    spec = {"cron": "0 9 * * *"}
    await p.tasks.update("first", user_id="actor", updates={"schedule_type": "cron", "schedule_spec": spec, "timezone": "America/New_York"})
    await p.poll()
    r = await p.prepare()
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    first = next_run_at("cron", spec, "America/New_York", now=p.clock.now)
    assert first - p.clock.now == timedelta(hours=23)
    p.clock.now = first
    await p.poll()
    await p.tasks.update("first", user_id="actor", updates={"timezone": "UTC", "next_run_at": first + timedelta(days=1, hours=-4)})
    p.clock.now += DAY
    await p.poll()
    r.cancel(p.key)
    p.restart()
    assert p.steps.skips(p.origin, p.case.host) == [first, first + timedelta(hours=20)]


@pytest.mark.asyncio
async def test_an_edit_cannot_count_a_skipped_instant_twice(plan):
    p = plan
    await p.task()
    await p.poll()
    r = await p.prepare()
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    p.clock.now += DAY
    await p.poll()
    await p.tasks.update("first", user_id="actor", updates={"next_run_at": p.clock.now})
    p.restart()
    await p.poll()
    assert p.steps.skips(p.origin, p.case.host) == [p.clock.now] and len(p.starts) == 1
    r.cancel(p.key)


@pytest.mark.asyncio
async def test_older_wait_keeps_its_retained_date_before_another_trial(plan):
    p = plan
    await p.task()
    await p.poll()
    r = await p.prepare()
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    older = p.origin
    p.clock.now += DAY + timedelta(minutes=5)
    r.cancel(p.key)
    prior = p.case.host.authority
    assert (await p.manual())["outcome"] == "launched"
    second = await p.prepare()
    await p.steps.drained(p.sf, p.origin, now=p.clock.now)
    second.cancel(p.key)
    await p.poll()
    assert len(p.starts) == 2
    p.case.host.authority = prior
    assert p.steps.skips(older, p.case.host) == [p.clock.now - timedelta(minutes=5)]
