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
            self.key = review.create(review.issue(), getattr(c.accounts, "args", arguments()) if args is None else args, time.time() + 864000)
        return review


@pytest_asyncio.fixture
async def plan(review_case, monkeypatch, request):
    c = review_case
    c.accounts = Accounts(c, personal=True, other=getattr(request, "param", False))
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
    await p.steps.drained(p.runs, p.origin, now=start)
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
    await p.steps.drained(p.runs, p.origin, now=start)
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
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    p.restart()
    p.clock.now += DAY + timedelta(seconds=2)
    await p.poll()
    assert len(p.starts) == (1 if skipped else 2)
    with pytest.raises(ValueError):
        p.review().answer(p.key, v["decision"], "approve")
    assert p.steps.outcome(p.origin, p.case.host) == "expired"
    assert p.steps.outcome(p.origin, p.case.host, detail=True) == ("expired", "review", v["deadline"])
    assert p.case.counts() == (0, 0, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("plan", [True, False], indirect=True)
async def test_delayed_poll_and_repeated_questions(plan):
    p = plan
    await p.task()
    await p.poll()
    r = await p.prepare()
    token = r.view(p.key)["decision"]
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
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
            await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    else:
        await p.steps.drained(p.runs, p.origin, now=p.clock.now)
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
async def test_a_new_schedule_cannot_inherit_an_ordinary_conversation(plan):
    p = plan
    await p.task()
    await p.poll()
    await p.prepare()
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    assert await p.tasks.delete_with_queue_cancellation("first", user_id="actor", error="removed", now=p.clock.now) == "deleted"
    with pytest.raises(ValueError):
        await p.task("fresh_thread_per_run")
    assert not await p.tasks.list_manageable_from_thread("actor", "topic")
    assert p.steps.retire(p.origin, p.case.host, p.case.adapter)


@pytest.mark.asyncio
@pytest.mark.parametrize("settle", ["retire", "reap", "lost"])
async def test_reused_id_does_not_intercept_an_old_action(plan, settle):
    from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow

    p = plan
    await p.task()
    await p.poll()
    r = await p.prepare(wait=60)
    decision = r.view(p.key)["decision"]
    old, key = p.origin, p.key
    await p.steps.drained(p.runs, old, now=p.clock.now)
    if settle == "lost":
        r.answer(key, decision, "approve")
        exchange, token = r._reserve(key, False)
        r._depart(key, exchange, token)
        p.case.receiver.send(exchange)
    assert await p.tasks.delete_with_queue_cancellation("first", user_id="actor", error="removed", now=p.clock.now) == "deleted"
    # Start with the same absence of ordinary history as a removed assignment.
    async with p.sf.begin() as session:
        await session.delete(await session.get(ScheduledTaskRunRow, old.occurrence))
    await p.task()
    await p.poll()
    assert len(p.starts) == 2
    next_review = await p.prepare(wait=120)
    assert old.work != p.origin.work
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    p.restart()
    with pytest.raises(ValueError):
        r.answer(key, decision, "approve")
    if settle != "reap":
        assert p.steps.retire(old, p.case.host, p.case.adapter)
    p.clock.now += timedelta(seconds=61)
    p.steps.reap()
    assert p.steps.latest("first", p.case.host) == p.origin
    assert next_review.pending() == p.key
    reopened = next_review.view(p.key)
    assert reopened["state"] == "review" and reopened["risk"] == ("possible" if settle == "lost" else "clear")
    p.clock.now += timedelta(seconds=121)
    p.steps.reap()
    assert p.steps.outcome(p.origin, p.case.host) == "expired"
    with p.case.store.write() as rows:
        assert p.key not in rows["actions"]
        if settle == "lost":
            prior = rows["actions"][key]
            assert prior["state"] == rows["attempts"][prior["chain"]]["state"] == "unknown"
        else:
            assert key not in rows["actions"]
    assert p.case.counts() == ((1, 0, 1) if settle == "lost" else (0, 0, 0))


@pytest.mark.asyncio
async def test_polling_skips_are_private_and_paged(plan):
    p = plan
    await p.task()
    await p.poll()
    r = await p.prepare(wait=5 * 86400)
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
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
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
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
    await p.steps.drained(p.runs, p.origin, now=now)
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
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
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
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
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
    assert p.steps.outcome(p.origin, p.case.host, detail=True) == ("expired", "service", earlier)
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
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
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
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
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
    from deerflow.mcp.standing_choices import Choices, Limits
    from deerflow.runtime.result_history import Contribution

    p = plan
    await p.task()
    c = p.case
    grant(p)
    typed = c.host.authority
    await p.poll()
    row = await p.runs.get_active_run("first")
    work = p.steps.origin("first", row["id"], row["run_id"], "actor").work
    choices = Choices(lambda actor, auth, kind: actor == "actor" and kind == "task")
    choices.grant(c.accounts.current(), replace(typed, work=work), "task", actor="actor")
    c.host.reasons = lambda: choices.reasons(c.accounts.current(), c.host.authority, limits=Limits(ordinary=frozenset({"send"})), source=Contribution(frozenset(), False), definition={"name": "send", "inputSchema": c.host.schema})
    key = c.create()
    assert c.reviews.view(key)["state"] == "review"
    r = await p.prepare()
    assert r.view(p.key)["state"] == "ready"
    c.receiver.responses = [question()]
    assert r.send(p.key) == "service"
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    c.host.authority = typed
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
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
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
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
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
    observed = []

    async def watch(session, task, occurrence, *, events):
        observed.extend(events)

    p.runs.set_finalization_observer(watch)
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    assert observed == ["task_finished"]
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
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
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


async def _launch_with_run(p, *, goal=False):
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

    await p.task("fresh_thread_per_run" if goal else "reuse_thread")
    async with p.sf.begin() as session:
        task = await session.get(ScheduledTaskRow, "first")
        if goal:
            task.goal_objective = "Find a suitable date"
        task.last_run_id, task.last_thread_id, task.last_error = "earlier", "earlier-topic", "prior-problem"
    await p.poll()
    [start] = p.starts
    active = await p.runs.get_active_run("first")
    await p.runs._run_repository.put(
        active["run_id"],
        thread_id=start["thread_id"],
        user_id=start["owner_user_id"],
        status="running",
        metadata=start["metadata"],
        owner_worker_id="original",
        lease_expires_at=(max(datetime.now(UTC), p.clock.now) + DAY).isoformat(),
    )
    return active


async def _expire_worker(p):
    from deerflow.persistence.run.model import RunRow

    async with p.sf.begin() as session:
        durable = await session.get(RunRow, "run-1")
        durable.lease_expires_at = min(datetime.now(UTC), p.clock.now) - DAY


async def _takeover(p, crash):
    async def interrupted(*args, **kwargs):
        raise RuntimeError("lost occurrence transaction")

    if crash:
        p.runs._finalize_recovered = interrupted
    await _expire_worker(p)
    assert await p.runs.reconcile_active_runs(error="lease expired", now=p.clock.now) == (0 if crash else 1)
    durable = await p.runs._run_repository.get("run-1", user_id=None)
    assert (durable["status"], durable["stop_reason"]) == ("error", "scheduled_task_orphan_recovered")
    assert await p.runs.count_active_runs() == int(crash)
    p.restart()


@pytest.mark.asyncio
@pytest.mark.parametrize("approved", [False, True])
async def test_real_failure_still_wins_over_a_linked_question(plan, approved):
    p = plan
    active = await _launch_with_run(p)
    worker = await p.prepare()
    if approved:
        worker.answer(p.key, worker.view(p.key)["decision"], "approve")
    await p.runs._run_repository.put(active["run_id"], thread_id="topic", user_id="actor", status="error", error="failed work", metadata=p.starts[0]["metadata"], stop_reason="scheduled_task_orphan_recovered")
    if approved:
        with pytest.raises(ValueError):
            worker.send(p.key)
    await p.poll()
    [run] = await p.runs.list_by_task("first")
    assert (run["status"], run["error"]) == ("failed", "failed work")
    assert p.steps.retire(p.origin, p.case.host, p.case.adapter)
    assert p.case.counts() == (0, 0, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("cause", ["error", "timeout", "expired", "cancel"])
@pytest.mark.parametrize("stage", ["issued", "ready", "reserved", "departed", "drain"])
async def test_durable_worker_authority_before_the_next_poll(plan, cause, stage):
    p = plan
    active = await _launch_with_run(p)
    grant(p)
    if stage == "issued":
        p.origin = p.steps.origin("first", active["id"], active["run_id"], "actor")
        p.case.host.authority = replace(p.case.host.authority, work=p.origin.work)
        worker = p.review()
        issued = worker.issue()
    else:
        worker = await p.prepare()
        assert worker.view(p.key)["state"] == "ready"
        if stage in ("reserved", "departed"):
            exchange, token = worker._reserve(p.key, False)
            if stage == "departed":
                worker._depart(p.key, exchange, token)
                reply = p.case.receiver.send(exchange)

    durable = p.runs._run_repository
    if cause == "expired":
        await _expire_worker(p)
    elif cause == "cancel":
        assert await durable.request_cancel(p.origin.run, action="interrupt", require_live_lease=True) == "interrupt"
    else:
        assert await durable.update_status(p.origin.run, cause, owner_worker_id="original", error="work stopped")
    assert await p.runs.count_active_runs() == 1
    if stage == "departed":
        assert worker._finish(p.key, token, exchange, reply) == "success"
        assert p.case.counts() == (1, 0, 1)
    elif stage == "drain" and cause in ("error", "timeout"):
        await p.steps.drained(p.runs, p.origin, now=p.clock.now)
        await p.poll()
        [run] = await p.runs.list_by_task("first")
        assert (run["status"], run["error"]) == ("failed", "work stopped")
        task = await p.tasks.get("first", user_id="actor")
        assert (task["last_run_id"], task["last_error"], task["run_count"]) == (p.origin.run, "work stopped", 1)
        assert p.steps.retire(p.origin, p.case.host, p.case.adapter)
        assert p.case.counts() == (0, 0, 0)
    else:
        with pytest.raises(ValueError):
            if stage == "issued":
                with result_history.bind(p.origin.work, result_history.History("local")):
                    worker.create(issued, arguments(), time.time() + 300)
            elif stage == "reserved":
                worker._depart(p.key, exchange, token)
            elif stage == "drain":
                await p.steps.drained(p.runs, p.origin, now=p.clock.now)
            else:
                worker.send(p.key)
        assert await p.runs.count_active_runs() == 1 and p.case.counts() == (0, 0, 0)
    assert len(p.starts) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("reserved", [False, True])
@pytest.mark.parametrize("goal,reason,expected", [(False, "loop_capped", "failed"), (True, "service_asks:Amber", "failed"), (True, "loop_capped", "success"), (True, "model_stream_interrupted", "unmet")])
async def test_delivery_and_poll_agree_about_a_stopped_run(plan, reserved, goal, reason, expected):
    p = plan
    await _launch_with_run(p, goal=goal)
    grant(p)
    worker = await p.prepare()
    if reserved:
        exchange, token = worker._reserve(p.key, False)
    assert await p.runs._run_repository.update_status(p.origin.run, "success", owner_worker_id="original", stop_reason=reason, goal_verdict={"satisfied": True} if goal else None)

    def deliver():
        if not reserved:
            return worker.send(p.key)
        assert worker._depart(p.key, exchange, token)
        return worker._finish(p.key, token, exchange, p.case.receiver.send(exchange))

    if expected == "failed":
        with pytest.raises(ValueError):
            deliver()
        with pytest.raises(ValueError):
            p.steps.latest("first", p.case.host)
    elif not reserved:
        assert deliver() == "success"
    await p.poll()
    [run] = await p.runs.list_by_task("first")
    assert run["status"] == expected
    if expected == "failed":
        with pytest.raises(ValueError):
            deliver()
        assert p.steps.retire(p.origin, p.case.host, p.case.adapter)
        assert p.case.counts() == (0, 0, 0)
    else:
        if reserved:
            assert deliver() == "success"
        assert p.case.counts() == (1, 0, 1)


@pytest.mark.asyncio
async def test_a_stopped_run_cannot_prepare_a_delivery(plan):
    p = plan
    active = await _launch_with_run(p)
    p.origin = p.steps.origin("first", active["id"], active["run_id"], "actor")
    p.case.host.authority = replace(p.case.host.authority, work=p.origin.work)
    worker = p.review()
    issued = worker.issue()
    assert await p.runs._run_repository.update_status(p.origin.run, "success", owner_worker_id="original", stop_reason="loop_capped")
    with result_history.bind(p.origin.work, result_history.History("local")), pytest.raises(ValueError):
        worker.create(issued, arguments(), time.time() + 300)
    assert p.case.counts() == (0, 0, 0)


@pytest.mark.asyncio
async def test_a_stopped_run_loses_its_decision_before_the_poll(plan):
    p = plan
    await _launch_with_run(p)
    worker = await p.prepare()
    decision = worker.view(p.key)["decision"]
    assert await p.runs._run_repository.update_status(p.origin.run, "success", owner_worker_id="original", stop_reason="loop_capped")
    with pytest.raises(ValueError):
        worker.answer(p.key, decision, "approve")
    with pytest.raises(ValueError):
        worker.view(p.key)
    assert p.steps.retire(p.origin, p.case.host, p.case.adapter)
    await p.poll()
    [run] = await p.runs.list_by_task("first")
    assert run["status"] == "failed"
    assert p.case.counts() == (0, 0, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("finish", ["drain", "poll"])
@pytest.mark.parametrize("stage", ["waiting", "reserved", "departed"])
async def test_confirmed_worker_cancellation_retires_the_wait(plan, finish, stage):
    p = plan
    await _launch_with_run(p)
    worker = await p.prepare()
    decision = worker.view(p.key)["decision"]
    if stage != "waiting":
        worker.answer(p.key, decision, "approve")
        exchange, token = worker._reserve(p.key, False)
        if stage == "departed":
            assert worker._depart(p.key, exchange, token)
            p.case.receiver.send(exchange)
    durable = p.runs._run_repository
    assert await durable.request_cancel(p.origin.run, action="interrupt", require_live_lease=True) == "interrupt"
    assert not p.steps.retire(p.origin, p.case.host, p.case.adapter)
    assert await durable.update_status(p.origin.run, "interrupted", owner_worker_id="original")
    if finish == "drain":
        await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    else:
        await p.poll()
    p.restart()
    assert await p.runs.count_active_runs() == 0
    with pytest.raises(ValueError):
        p.steps.latest("first", p.case.host)
    if stage == "waiting":
        with pytest.raises(ValueError):
            worker.answer(p.key, decision, "approve")
        with pytest.raises(ValueError):
            worker.view(p.key)
    [run] = await p.runs.list_by_task("first")
    recovered = p.steps.origin("first", run["id"], run["run_id"], "actor")
    assert p.steps.retire(recovered, p.case.host, p.case.adapter)
    assert not p.steps.retire(p.origin, p.case.host, p.case.adapter)
    assert p.steps.outcome(p.origin, p.case.host) == ("unknown" if stage == "departed" else "cancelled")
    with pytest.raises(ValueError):
        worker.answer(p.key, decision, "approve")
    p.clock.now += DAY
    p.restart()
    await p.poll()
    assert len(p.starts) == 2
    grant(p)
    next_review = await p.prepare()
    view = next_review.view(p.key)
    assert (view["state"], view["risk"]) == (("review", "possible") if stage == "departed" else ("ready", "clear"))
    assert p.case.counts() == ((1, 0, 1) if stage == "departed" else (0, 0, 0))


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["drain", "success", "takeover"])
async def test_saved_decision_outlives_worker_lease(plan, ending):
    p = plan
    await _launch_with_run(p)
    worker = await p.prepare()
    decision = worker.view(p.key)["decision"]
    if ending == "takeover":
        await _expire_worker(p)
        assert not p.steps.retire(p.origin, p.case.host, p.case.adapter)
        await _takeover(p, True)
        assert not p.steps.retire(p.origin, p.case.host, p.case.adapter)
    elif ending == "success":
        assert await p.runs._run_repository.update_status(p.origin.run, "success", owner_worker_id="original")
        await _expire_worker(p)
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    if ending == "drain":
        await _expire_worker(p)
    p.restart()
    [run] = await p.runs.list_by_task("first")
    assert (run["status"], run["error"]) == ("interrupted", None)
    current = p.steps.latest("first", p.case.host)
    review = p.steps.review(current, p.case.host, p.case.adapter)
    assert review.pending() == p.key
    review.answer(p.key, decision, "approve")
    assert review.send(p.key) == "success"
    assert p.case.counts() == (1, 0, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("recovery", ["same_pass", "restart", "poll"])
async def test_takeover_preserves_one_linked_question(plan, recovery):
    p = plan
    await _launch_with_run(p)
    worker = await p.prepare()
    decision = worker.view(p.key)["decision"]
    await _takeover(p, recovery != "same_pass")
    if recovery == "poll":
        await p.poll()
    else:
        assert await p.runs.reconcile_active_runs(error="restarted", now=p.clock.now) == int(recovery == "restart")
    assert await p.runs.reconcile_active_runs(error="again", now=p.clock.now) == 0
    [run] = await p.runs.list_by_task("first")
    assert (run["status"], run["error"]) == ("interrupted", None)
    task = await p.tasks.get("first", user_id="actor")
    assert (task["last_run_id"], task["last_thread_id"], task["last_error"], task["run_count"]) == ("earlier", "earlier-topic", "prior-problem", 1)
    assert await p.runs.count_active_runs() == 0
    p.clock.now += DAY
    await p.poll()
    recovered = p.steps.latest("first", p.case.host)
    review = p.steps.review(recovered, p.case.host, p.case.adapter)
    assert review.pending() == p.key and review.view(p.key)["decision"] == decision
    assert p.steps.skips(recovered, p.case.host) == [p.clock.now]
    review.answer(p.key, decision, "approve")
    with pytest.raises(ValueError):
        worker.send(p.key)
    assert len(p.starts) == 1 and p.case.counts() == (0, 0, 0)
    assert review.send(p.key) == "success"
    assert p.case.counts() == (1, 0, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["issued", "ready", "reserved", "departed"])
async def test_no_worker_handoff_between_takeover_and_recovery(plan, stage):
    p = plan
    active = await _launch_with_run(p)
    if stage == "issued":
        p.origin = p.steps.origin("first", active["id"], active["run_id"], "actor")
        p.case.host.authority = replace(p.case.host.authority, work=p.origin.work)
        worker = p.review()
        issued = worker.issue()
    else:
        grant(p)
        worker = await p.prepare()
        if stage in ("reserved", "departed"):
            exchange, token = worker._reserve(p.key, False)
            if stage == "departed":
                worker._depart(p.key, exchange, token)
                reply = p.case.receiver.send(exchange)
    await _takeover(p, True)
    if stage == "issued":
        with pytest.raises(ValueError):
            p.steps.origin("first", active["id"], active["run_id"], "actor")
    if stage == "departed":
        assert worker._finish(p.key, token, exchange, reply) == "success"
        assert p.case.counts() == (1, 0, 1)
    else:
        with pytest.raises(ValueError):
            if stage == "issued":
                with result_history.bind(p.origin.work, result_history.History("local")):
                    worker.create(issued, arguments(), time.time() + 300)
            elif stage == "reserved":
                worker._depart(p.key, exchange, token)
            else:
                worker.send(p.key)
        assert p.case.counts() == (0, 0, 0)
    assert await p.runs.reconcile_active_runs(error="restarted", now=p.clock.now) == 1
    [run] = await p.runs.list_by_task("first")
    assert run["status"] == ("failed" if stage == "issued" else "interrupted")
    assert len(p.starts) == 1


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
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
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
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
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
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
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
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    older = p.origin
    p.clock.now += DAY + timedelta(minutes=5)
    r.cancel(p.key)
    prior = p.case.host.authority
    assert (await p.manual())["outcome"] == "launched"
    second = await p.prepare()
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    second.cancel(p.key)
    await p.poll()
    assert len(p.starts) == 2
    p.case.host.authority = prior
    p.restart()
    historical = p.steps.origin("first", older.occurrence, older.run, "actor")
    assert p.steps.skips(historical, p.case.host) == [p.clock.now - timedelta(minutes=5)]
    assert p.steps.outcome(historical, p.case.host) == "cancelled"
    with pytest.raises(ValueError):
        p.steps.review(historical, p.case.host, p.case.adapter).issue()


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["restart", "stop", "plain"])
async def test_normal_completion_and_startup_agree_about_neutral_work(plan, ending):
    from deerflow.persistence.scheduled_task_runs.finalization import finalize_occurrence
    from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
    from deerflow.scheduler.host_notes import RUN_ERROR_RESTARTED

    p = plan
    await p.task()
    async with p.sf.begin() as session:
        task = await session.get(ScheduledTaskRow, "first")
        task.last_run_id, task.last_error = "earlier", "prior-problem"
    await p.poll()
    r = await p.prepare()
    decision = r.view(p.key)["decision"]
    p.restart()
    if ending == "restart":
        assert await p.runs.mark_stale_active_runs(error=RUN_ERROR_RESTARTED) == 1
    else:
        async with p.sf.begin() as session:
            task = await session.get(ScheduledTaskRow, "first", with_for_update=True)
            row = await session.get(ScheduledTaskRunRow, p.origin.occurrence, with_for_update=True)
            if ending == "stop":
                row.stop_requested_run_id = p.origin.run
            else:
                row.goal_objective = "Find a date"
                await finalize_occurrence(session, task, row, status="success", error=None, finished_at=p.clock.now, run_id=p.origin.run)
        if ending == "stop":
            await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    current = await p.tasks.get("first", user_id="actor")
    assert current["last_run_id"] == "earlier"
    if ending == "stop":
        assert current["status"] == "paused" and p.origin.run in current["last_error"]
    else:
        assert current["last_error"] == "prior-problem"
    assert (await p.runs.list_by_task("first"))[0]["status"] == "interrupted"
    assert p.review().view(p.key)["decision"] == decision


@pytest.mark.asyncio
@pytest.mark.parametrize("poll", [True, False])
async def test_expired_question_cannot_warn_of_a_duplicate(plan, poll):
    p = plan
    await p.task()
    await p.poll()
    grant(p)
    r = await p.prepare()
    p.case.receiver.responses = [question(expires=time.time() + 60)]
    assert r.send(p.key) == "service"
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    p.clock.now += DAY
    if not poll:
        p.steps.reap()
        assert p.steps.outcome(p.origin, p.case.host) == "expired"
    await p.poll()
    assert len(p.starts) == 2
    next_review = await p.prepare()
    assert next_review.view(p.key)["state"] == "ready"


@pytest.mark.asyncio
async def test_qualified_status_does_not_reserve_the_task_again(plan):
    from test_action_lifecycle import _verified

    from deerflow.mcp.action_questions import Reply

    p = plan
    await p.task()
    await p.poll()
    grant(p)
    r = await p.prepare()
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    p.case.receiver.responses = [Reply("lost")]
    assert r.send(p.key) == "unknown"
    p.restart()
    p.case.host.reference = _verified
    p.case.host.reply = "done"
    recovered = p.steps.latest("first", p.case.host)
    reader = p.steps.review(recovered, p.case.host, p.case.adapter)
    reader.status_saved()
    assert p.steps.outcome(p.origin, p.case.host) == "success"
    with pytest.raises(ValueError):
        r.send(p.key, retry=True)
    assert len(p.case.host.checks) == 1 and p.case.counts() == (1, 0, 0)


def finish_from_another_process(url, receiver, settings, folder, now):
    from support.action_receiver import Caller, Case

    engine = sa.create_engine(url)
    time.time = lambda: now
    try:
        root = folder / "next"
        root.mkdir()
        host = Caller(root)
        c = Case(engine, host, receiver)
        Accounts(c, personal=True, existing=settings)
        host.warnings = ("approval",)
        steps = FinalSteps(c.store)
        origin = steps.latest("first", host)
        host.authority = replace(host.authority, work=origin.work)
        r = steps.review(origin, host, c.adapter)
        key = r.pending()
        v = r.view(key)
        r.answer(key, v["decision"], "approve")
        assert r.send(key) == "success"
        return v["deadline"]
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_only_durable_records_cross_a_process_restart(plan, tmp_path):
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    p = plan
    await p.task()
    await p.poll()
    r = await p.prepare()
    deadline = r.view(p.key)["deadline"]
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    p.clock.now += DAY
    await p.poll()
    c = p.case
    with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn")) as pool:
        recovered = pool.submit(finish_from_another_process, c.engine.url, c.receiver, (c.accounts.connection, c.accounts.contract), tmp_path, time.time()).result(timeout=100)
    assert recovered == deadline
    assert c.counts() == (1, 0, 1)
    assert p.steps.outcome(p.origin, c.host) == "success"


@pytest.mark.asyncio
async def test_installation_change_does_not_move_an_open_deadline(plan, monkeypatch, caplog):
    from deerflow.config import app_config
    from deerflow.persistence.scheduled_tasks.sql import ScheduledTaskQuotaExceeded

    p = plan
    c = p.case
    p.tasks.max_active_tasks_per_user = 1
    await p.task()
    await p.poll()
    row = await p.runs.get_active_run("first")
    origin = p.steps.origin("first", row["id"], row["run_id"], "actor")
    c.host.authority = replace(c.host.authority, work=origin.work)
    policy = {"action_review_wait_seconds": 240}

    def installed(*, use_runtime_override):
        assert not use_runtime_override
        return app_config.AppConfig.model_construct(**policy)

    monkeypatch.setattr(app_config, "get_app_config", installed)
    r = p.steps.installed_review(origin, c.host, c.adapter)
    secret = "fuchsia-branch-123"
    with result_history.bind(origin.work, result_history.History("local")):
        key = r.create(r.issue(), arguments() | {"text": secret}, time.time() + 500)
    deadline = r.view(key)["deadline"]
    assert deadline == time.time() + 240
    policy["action_review_wait_seconds"] = 120
    r = p.steps.installed_review(origin, c.host, c.adapter)
    assert r.wait == 120 and r.view(key)["deadline"] == deadline
    decision = r.view(key)["decision"]
    await p.steps.drained(p.runs, origin, now=p.clock.now)
    with pytest.raises(ScheduledTaskQuotaExceeded):
        await p.task(name="second")
    c.host.respondents.add("colleague")
    for c.host.user in ["colleague", "stranger"]:
        for operation in [lambda: r.answer(key, decision, "approve"), lambda: r.view(key), lambda: p.steps.outcome(origin, c.host), lambda: p.steps.skips(origin, c.host)]:
            with pytest.raises(ValueError) as error:
                operation()
            assert secret not in str(error.value)
    exposed = repr(await p.tasks.list_by_user("actor")) + repr(await p.runs.list_by_task("first")) + repr(p.starts) + caplog.text
    assert all(marker not in exposed for marker in (secret, key, decision, origin.work))
    assert c.counts() == (0, 0, 0)
