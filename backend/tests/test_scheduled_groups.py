"""An ordered delivery belongs to one launch, even across process recovery."""

import asyncio
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from support.account_cases import Accounts
from support.action_receiver import Receiver, question
from test_action_store import action_engine as action_engine
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_schedule_delivery import DAY, _launch_with_run, _takeover
from test_schedule_delivery import plan as plan
from test_send_groups import Batch, Directory, Mailbox, states
from test_synth_worker import company as company
from test_timed_piece_ends import works as works
from test_timed_piece_skips import resume
from test_timed_task_acts import act as act
from test_timed_task_acts import ask as ask
from test_timed_task_acts import said
from test_work_execution import execution as execution

from deerflow.agent_instances.contract import Refusal
from deerflow.agent_instances.timed_tasks import require_newest
from deerflow.mcp.send_previews import preview, search
from deerflow.mcp.service_questions import catalogue_account
from deerflow.persistence.postgres_schema import dsn_with_search_path
from deerflow.runtime import result_history
from deerflow.scheduler.final_steps import FinalSteps


class Office(Mailbox):
    def send(self, exchange):
        return Receiver.send(self, exchange)


@pytest.fixture
def review_case(action_engine, tmp_path):
    token = catalogue_account.set(None)
    try:
        yield Batch(action_engine, Directory(tmp_path), Office(tmp_path / "out.db"), fresh=True)
    finally:
        catalogue_account.reset(token)


def caller(p):
    c = p.case
    if getattr(p, "configured", False):
        return p.steps.installed_groups(p.origin, c.host, c.adapter, c.receiver.certify)
    return p.steps.groups(p.origin, c.host, c.adapter, c.receiver.certify)


async def launch(p, mode="reuse_thread", *, manual=False, limits=None, running=False, subject="Studio"):
    if not running:
        await p.task(mode, due=p.clock.now + DAY if manual else p.clock.now)
        if manual:
            assert (await p.manual())["outcome"] == "launched"
        else:
            await p.poll()
    run = await p.runs.get_active_run("first")
    p.origin = p.steps.origin("first", run["id"], run["run_id"], "actor")
    c = p.case
    c.host.authority = replace(c.host.authority, work=p.origin.work)
    items = c.items(4 if not limits else len(limits))
    for i, item in enumerate(items):
        item["valid"] = time.time() + (limits[i] if limits else 600000)
        item["args"]["text"] = f"{subject} {i} starts at noon"
    groups = caller(p)
    with result_history.bind(p.origin.work, result_history.History("local")):
        intent = groups.issue(items)
        key = groups.create(intent, items)
    p.restart()
    groups = caller(p)
    assert groups.create(intent, items) == key
    view = groups.view(key)
    ids = [r["id"] for r in view["rows"]]
    if not running:
        await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    return key, view, ids


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["reuse_thread", "fresh_thread_per_run"])
@pytest.mark.parametrize("manual", [False, True])
async def test_keep_order_and_exclusion_through_restart(plan, mode, manual):
    p = plan
    key, view, ids = await launch(p, mode, manual=manual)
    g = caller(p)
    g.select(key, view["version"], ids[:3])
    assert g.send(key, ids[0]) == "success"
    p.restart()
    p.clock.now += DAY
    assert await p.runs.count_active_runs() == 0
    for _ in range(2):
        assert (await p.manual())["outcome"] == "conflict"
    assert not p.steps.skips(p.origin, p.case.host)
    from test_schedule_delivery import Schedule

    peer = Schedule(p.case, p.engine, p.clock)
    result, *_ = await asyncio.gather(peer.manual(), p.poll(), peer.poll(), asyncio.to_thread(p.steps.reap))
    assert result["outcome"] == "conflict" and not peer.starts
    assert len(p.starts) == 1
    assert p.steps.skips(p.origin, p.case.host, detail=True) == [(p.clock.now, "continuing")]
    p.case.receiver.responses = [question()]
    assert caller(p).send(key, ids[1]) == "service"
    p.restart()
    p.origin = p.steps.latest("first", p.case.host)
    g = caller(p)
    assert g.pending() == key
    current = g.view(key)
    assert search(current, "user2@") == [ids[2]]
    assert current["remaining"] == ids[1:3]
    assert current["occurrence"] == p.origin.occurrence and current["scheduled_for"] == p.clock.now - DAY
    assert preview(current, ids[1])["arguments"]["text"] == "Studio 1 starts at noon"
    assert current["rows"][1]["question"]
    assert states(current) == ["success", "service", "ready", "excluded"]
    decision = current["rows"][1]["decision"]
    p.restart()
    results = await asyncio.gather(*(asyncio.to_thread(worker.answer, key, ids[1], decision, "ALLOW") for worker in (g, caller(p))), return_exceptions=True)
    assert len([v for v in results if isinstance(v, ValueError)]) == results.count(None) == 1
    assert g.send(key, ids[1]) == "success"
    assert (await p.manual())["outcome"] == "conflict"
    assert g.send(key, ids[2]) == "success"
    assert p.case.counts() == (3, 1, 3)
    assert [r["args"]["text"] for r in p.case.effects()] == [f"Studio {i} starts at noon" for i in range(3)]
    assert p.steps.outcome(p.origin, p.case.host) == "success"
    p.clock.now += DAY
    await p.poll()
    assert len(p.starts) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("wait,skip", [(86400, False), (86401, True)])
async def test_installed_duration_alone_changes_admission(plan, monkeypatch, wait, skip):
    from deerflow.config import app_config

    def installed(*, use_runtime_override):
        assert not use_runtime_override
        return app_config.AppConfig.model_construct(action_review_wait_seconds=wait)

    p = plan
    monkeypatch.setattr(app_config, "get_app_config", installed)
    p.configured = True
    key, view, _ = await launch(p)
    end = time.time() + wait
    wait = 1
    assert caller(p).wait == 1
    assert {a["deadline"] for a in caller(p).view(key)["rows"]} == {end}
    p.clock.now += DAY + timedelta(seconds=5)
    await p.poll()
    assert len(p.starts) == (1 if skip else 2)
    assert p.steps.outcome(p.origin, p.case.host, detail=True)[2] == end
    assert p.case.counts() == (0, 0, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("finish,skip", [(None, True), (8, False), (10.5, True)])
async def test_effective_cutoff_not_cleanup_time(plan, finish, skip):
    p = plan
    hour = timedelta(hours=1)
    due = p.clock.now + DAY
    midnight = due - 10 * hour
    cutoff = int((midnight + 9 * hour - p.clock.now).total_seconds())
    key, view, ids = await launch(p, limits=[cutoff + 7200, cutoff])
    g = caller(p)
    if finish:
        g.select(key, view["version"], ids)
        p.clock.now = midnight + finish * hour
        assert g.send(key, ids[0]) == "success"
    p.clock.now = midnight + 11 * hour
    p.restart()
    p.case.single().cleanup()
    p.case.single().issue()
    await asyncio.gather(p.poll(), p.poll(), asyncio.to_thread(p.steps.reap))
    assert p.steps.skips(p.origin, p.case.host) == ([due] if skip else [])
    assert len(p.starts) == (1 if skip else 2)
    assert p.steps.outcome(p.origin, p.case.host, detail=True)[2] == (midnight + max(9, finish or 11) * hour).timestamp()
    assert p.case.counts() == ((1, 0, 1) if finish else (0, 0, 0))


@pytest.mark.asyncio
async def test_proposals_expire_individually_and_need_fresh_selection(plan):
    p = plan
    key, view, ids = await launch(p, limits=[5, 300])
    p.clock.now += timedelta(seconds=6)
    g = caller(p)
    with pytest.raises(ValueError):
        g.select(key, view["version"], ids[1:])
    fresh = g.view(key)
    assert states(fresh) == ["expired", "review"] and fresh["rows"][1]["deadline"] == view["rows"][1]["deadline"]
    g.select(key, fresh["version"], ids[1:])
    assert g.send(key, ids[1]) == "success"
    assert p.case.counts() == (1, 0, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["pause", "stop", "short", "later", "withdraw", "sign_in", "permission", "lost"])
async def test_notice_interruption(plan, case):
    p = plan
    c = p.case
    key, view, ids = await launch(p, limits=[550000, 550000, 5 if case == "later" else 550000], subject="Winter sale")
    g = caller(p)
    g.select(key, view["version"], ids)
    assert g.send(key, ids[0]) == "success"
    end = time.time() + 86401
    c.receiver.responses = [question(expires=end)]
    assert g.send(key, ids[1]) == "service"
    p.clock.now += timedelta(seconds=6)
    p.restart()
    g = caller(p)
    first = g.view(key)["rows"][1]
    assert first["expires"] == end and first["state"] == "service"
    if case == "pause":
        await p.tasks.update("first", user_id="actor", updates={"status": "paused"})
        assert g.view(key)["next_due"] is None
    if case == "stop":
        g.cancel(key)
    elif case == "short":
        p.clock.now += DAY
        await p.poll()
        assert p.steps.outcome(p.origin, c.host, detail=True)[2] == end
        assert p.steps.skips(p.origin, c.host, detail=True) == [(p.clock.now - timedelta(seconds=6), "waiting")]
        assert c.counts() == (2, 0, 1)
        return
    elif case in ("withdraw", "permission", "sign_in"):
        if case == "withdraw":
            c.host.allowed = False
        elif case == "permission":
            c.host.hidden = ("actor", "instruction-2")
        else:
            c.accounts.save()
        with pytest.raises(ValueError):
            g.answer(key, ids[1], first["decision"], "ALLOW")
        c.host.allowed, c.host.hidden = True, None
        assert c.counts() == (2, 0, 1)
    else:
        g.answer(key, ids[1], first["decision"], "ALLOW")
        if case == "lost":

            def lose(exchange):
                c.receiver.send(exchange)
                raise TimeoutError

            c.adapter._send = lose
            assert g.send(key, ids[1]) == "unknown"
            p.restart()
            g = caller(p)
            assert states(g.view(key)) == ["success", "unknown", "skipped"]
            with pytest.raises(ValueError):
                g.send(key, ids[1], retry=True)
        elif case == "later":
            assert g.send(key, ids[1]) == "success"
            assert states(g.view(key)) == ["success", "success", "expired"]
        else:
            c.receiver.responses = [question(2)]
            assert g.send(key, ids[1]) == "service"
            second = g.view(key)["rows"][1]
            with pytest.raises(ValueError):
                g.answer(key, ids[1], first["decision"], "ALLOW")
            g.answer(key, ids[1], second["decision"], "ALLOW")
            assert g.send(key, ids[1]) == g.send(key, ids[2]) == "success"
            assert c.counts() == (3, 2, 3)
            await p.tasks.update("first", user_id="actor", updates={"status": "enabled"})
    with pytest.raises(ValueError):
        g.send(key, ids[2])
    assert c.counts() == ((3, 2, 3) if case == "pause" else (2, 1, 2) if case in ("lost", "later") else (2, 0, 1))
    p.clock.now += DAY
    await p.poll()
    assert len(p.starts) == 2
    if case == "lost":
        original, auth = p.origin, c.host.authority
        args = c.effects()[1]["args"]
        del args["key"]
        newer = await p.prepare(args=args)
        assert newer.view(p.key)["risk"] == "possible"
        c.host.authority = auth
        c.host.reply = "done"
        p.restart()
        p.origin = p.steps.origin(original.task, original.occurrence, original.run, original.actor)
        caller(p).status_saved("instruction-1")
        assert len(c.host.checks) == 1 and c.counts() == (2, 1, 2)
        assert p.steps.outcome(original, c.host) == "unknown"
        assert [item[1] for item in p.steps.outcome(original, c.host, detail=True)[1]] == ["success", "success", "skipped"]
        assert p.steps.skips(original, c.host) == []
        assert (await p.manual())["outcome"] == "conflict"


@pytest.mark.asyncio
@pytest.mark.parametrize("manual", [False, True])
@pytest.mark.parametrize("settlement", ["complete", "stop", "owner"])
async def test_assignment_private_and_continuous(company, works, act, tmp_path, manual, settlement, monkeypatch):
    c = company
    engine = c.sf.kw["bind"]
    if engine.dialect.name == "sqlite":
        url = engine.url.set(drivername="sqlite")
    else:
        async with engine.connect() as connection:
            schema = await connection.scalar(sa.text("select current_schema()"))
        dsn = dsn_with_search_path(engine.url.set(drivername="postgresql").render_as_string(hide_password=False), schema)
        url = sa.make_url(dsn).set(drivername="postgresql+psycopg")
    local = sa.create_engine(url)
    token = catalogue_account.set(None)
    try:
        host = Directory(tmp_path)
        batch = Batch(local, host, Office(tmp_path / "delivery.db"), fresh=True)
        host.user = "alice"
        host.respondents = {"alice", "bob"}
        host.authority = replace(host.authority, actor="alice")
        Accounts(batch, provisioned=True)
        FinalSteps.provision(batch.store)
        steps = FinalSteps(batch.store)
        sessions = steps.sessions(engine)
        c.sf.configure(sync_session_class=sessions.kw["sync_session_class"], info=sessions.kw["info"])
        c.opens = True
        now = datetime.now(UTC)
        monkeypatch.setattr(time, "time", lambda: now.timestamp())
        await c.give(schedule_spec={"cron": "0 9 * * *"}, next_run_at=now + DAY if manual else now - timedelta(minutes=1))
        if manual:
            await c.scheduler.dispatch_task(await c.tasks.get_internal("weekly"), now=now, trigger="manual")
        else:
            await c.poll()
        [(run, piece)] = await c.history()
        origin = steps.origin("weekly", run.id, run.run_id, "alice")
        host.authority = replace(host.authority, work=origin.work)
        g = steps.groups(origin, host, batch.adapter, batch.receiver.certify)
        items = batch.items(4)
        for item in items:
            item["valid"] += 400000
        with result_history.bind(origin.work, result_history.History("local")):
            key = g.create(g.issue(items), items)
        view = g.view(key)
        ids = [row["id"] for row in view["rows"]]
        await c.settle()
        await c.poll()
        assert await c.times.count_active_runs() == 0
        host.user = "bob"
        with pytest.raises(ValueError):
            g.select(key, view["version"], ids[:3])
        host.user = "alice"
        g.select(key, view["version"], ids[:3])
        assert g.send(key, ids[0]) == "success"
        assert said(await act("run")) == (409, "piece-waits")
        now = (await c.task()).next_run_at.replace(tzinfo=UTC)
        await c.start_gateway().run_once(now=now)
        assert len(c.launched) == 1
        assert steps.skips(origin, host) == [now]
        batch.receiver.responses = [question()]
        assert g.send(key, ids[1]) == "service"
        batch.reopen()
        steps = FinalSteps(batch.store)
        g = steps.groups(steps.latest("weekly", host), host, batch.adapter, batch.receiver.certify)
        pending = g.view(g.pending())
        assert search(pending, "user2@") == [ids[2]] and pending["remaining"] == ids[1:3]
        decision = pending["rows"][1]["decision"]
        host.user = "bob"
        with pytest.raises(ValueError):
            g.view(key)
        with pytest.raises(ValueError):
            g.answer(key, ids[1], decision, "ALLOW")
        host.user = "alice"
        with pytest.raises(Refusal) as refused:
            await resume(works[0])
        assert refused.value.reason == "piece-waits"
        async with c.sf() as session:
            with pytest.raises(Refusal):
                await require_newest(session, piece.work_id, starts="another")
        if settlement == "owner":
            from deerflow.agent_instances.timed_tasks import pass_on

            async with c.sf.begin() as session:
                await pass_on(session, c.instance.id, "bob", now=now)
            with pytest.raises(ValueError):
                g.answer(key, ids[1], decision, "ALLOW")
            assert steps.retire(origin, host, batch.adapter)
            steps.reap()
            batch.single().forget(host.authority.binding)
            assert batch.counts() == (2, 0, 1)
            return
        if settlement == "stop":
            g.cancel(key)
            assert batch.counts() == (2, 0, 1)
        else:
            g.answer(key, ids[1], decision, "ALLOW")
            assert g.send(key, ids[1]) == g.send(key, ids[2]) == "success"
            assert batch.counts() == (3, 1, 3)
        assert (await c.task()).run_count == 1
        await c.scheduler.run_once(now=(await c.task()).next_run_at.replace(tzinfo=UTC))
        assert len(c.launched) == 2
    finally:
        catalogue_account.reset(token)
        local.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["reserved", "departed", "returned"])
async def test_stale_worker_after_takeover(plan, stage):
    p = plan
    await _launch_with_run(p)
    key, view, ids = await launch(p, running=True)
    g = caller(p)
    g.select(key, view["version"], ids[:2])
    worker = g.member(g, key)
    exchange, token = worker._reserve(ids[0], False)
    if stage != "reserved":
        assert worker._depart(ids[0], exchange, token)
        reply = p.case.receiver.send(exchange)
    await _takeover(p, True)
    if stage == "reserved":
        with pytest.raises(ValueError):
            worker._depart(ids[0], exchange, token)
    elif stage == "returned":
        assert worker._finish(ids[0], token, exchange, reply) == "success"
    assert await p.runs.reconcile_active_runs(error="restarted", now=p.clock.now) == 1
    with pytest.raises(ValueError):
        g.send(key, ids[1])
    p.clock.now += timedelta(seconds=61)
    p.restart()
    p.origin = p.steps.latest("first", p.case.host)
    g = caller(p)
    if stage == "departed":
        assert states(g.view(key)) == ["unknown", "skipped", "excluded", "excluded"]
        assert p.case.counts() == (1, 0, 1)
    else:
        if stage == "reserved":
            assert g.send(key, ids[0]) == "success"
        assert g.send(key, ids[1]) == "success"
        assert p.case.counts() == (2, 0, 2)
    task = await p.tasks.get("first", user_id="actor")
    assert (task["last_error"], task["last_run_id"], task["run_count"]) == ("prior-problem", "earlier", 1)


@pytest.mark.asyncio
async def test_no_alternative_entrance_or_shared_details(plan, caplog):
    from deerflow.persistence.scheduled_tasks.sql import ScheduledTaskQuotaExceeded

    p = plan
    key, view, ids = await launch(p)
    p.tasks.max_active_tasks_per_user = 1
    g = caller(p)
    c = p.case
    with pytest.raises(ScheduledTaskQuotaExceeded):
        await p.task(name="second")
    c.host.respondents.add("colleague")
    for user in ("colleague", "outsider"):
        c.host.user = user
        for op in (lambda: g.view(key), lambda: g.pending(), lambda: g.select(key, view["version"], ids), lambda: g.cancel(key)):
            with pytest.raises(ValueError) as error:
                op()
            assert "Studio" not in str(error.value)
    c.host.user = "actor"
    g.select(key, view["version"], ids)
    c.receiver.responses = [question()]
    assert g.send(key, ids[0]) == "service"
    decision = g.view(key)["rows"][0]["decision"]
    for op in (lambda: c.single().answer(ids[0], decision, "ALLOW"), lambda: c.reviews.answer(key, ids[0], decision, "ALLOW"), lambda: c.reviews.send(key, ids[1]), lambda: p.review().send(ids[0]), lambda: p.review().issue()):
        with pytest.raises(ValueError):
            op()
    original = c.host.authority
    c.host.authority = replace(original, work="topic")
    with pytest.raises(ValueError):
        g.answer(key, ids[0], decision, "ALLOW")
    c.host.authority = original
    assert g.view(key)["rows"][0]["decision"] == decision
    exposed = repr(await p.tasks.list_by_user("actor")) + repr(await p.runs.list_by_task("first")) + repr(p.starts) + caplog.text
    for marker in ("Studio 0", "user0@example.test", key, ids[0], decision, p.origin.work):
        assert marker not in exposed
    assert c.counts() == (1, 0, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["retirement", "deleted", "association", "task_grant"])
async def test_irreplaceable_bindings(plan, change):
    from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
    from deerflow.persistence.scheduled_task_runs.retirement import EXECUTION_RETIREMENT_PENDING
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
    from deerflow.scheduler.final_steps import _steps

    p = plan
    c = p.case
    await p.task()
    c.host.may_grant = lambda task, auth: True
    c.host.warnings = ("confirm",)
    c.host.task_permission = p.steps.allowance("first", c.host)
    await p.poll()
    key, view, ids = await launch(p, running=True)
    g = caller(p)
    if change == "retirement":
        async with p.sf.begin() as session:
            run = await session.get(ScheduledTaskRunRow, p.origin.occurrence)
            run.status, run.lease_owner = "failed", EXECUTION_RETIREMENT_PENDING
        with pytest.raises(ValueError):
            await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    else:
        await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    if change == "deleted":
        async with p.sf.begin() as session:
            await session.delete(await session.get(ScheduledTaskRow, "first"))
    if change == "association":
        with c.engine.begin() as db:
            db.execute(_steps.update().values(seal="invalid"))
    if change == "task_grant":
        await p.tasks.append_standing_note("first", user_id="actor", note="Include a link")
    with pytest.raises(ValueError):
        g.select(key, view["version"], ids)
    if change == "task_grant":
        assert "approval" in g.view(key)["rows"][0]["reasons"]
    elif change == "association":
        await p.task("fresh_thread_per_run", name="other")
        p.clock.now += DAY
        await p.poll()
        assert len(p.starts) == 2 and await p.runs.get_active_run("other")
        assert (await p.manual())["outcome"] == "conflict"
    else:
        assert p.steps.retire(p.origin, c.host, c.adapter)
        if change == "retirement":
            p.clock.now += 4 * DAY
            await p.poll()
            assert len(p.starts) == 1 and await p.runs.count_active_runs() == 1
            assert await p.runs.confirm_execution_retirement(p.origin.occurrence, run_id=p.origin.run)
    assert c.counts() == (0, 0, 0)


@pytest.mark.asyncio
async def test_clean_after_final_delivery_before_scheduler_and_rollback(plan):
    p = plan
    c = p.case
    with result_history.bind(c.host.authority.work, result_history.History("local")):
        rows = c.items()
        for row in rows:
            row["valid"] += 400000
        ordinary, _, _ = c.prepare(rows)
        single = c.single()
        separate = rows[0]["args"] | {"work": ["different-period"]}
        action = single.create(single.issue(), separate, time.time() + 500000)
        before = single.view(action)["decision"]
    initial = c.host.authority
    key, view, ids = await launch(p)
    g = caller(p)
    g.select(key, view["version"], ids[0:1])
    with pytest.raises(ValueError):
        p.steps.downgrade()
    due = p.clock.now + DAY
    p.clock.now = due + timedelta(seconds=1)
    assert g.send(key, ids[0]) == "success"
    c.single().cleanup()
    c.single().issue()
    p.restart()
    await asyncio.gather(p.poll(), p.poll(), asyncio.to_thread(p.steps.reap))
    assert len(p.starts) == 1
    assert p.steps.skips(p.origin, c.host, detail=True) == [(due, "continuing")]
    _, outcomes, end = p.steps.outcome(p.origin, c.host, detail=True)
    assert [r[1] for r in outcomes] == ["success", "excluded", "excluded", "excluded"] and end == time.time()
    c.host.hidden = ("actor", "instruction-2")
    with pytest.raises(ValueError):
        p.steps.outcome(p.origin, c.host, detail=True)
    c.host.hidden = None
    p.steps.downgrade()
    c.host.authority = initial
    assert states(c.reviews.view(ordinary)) == ["review"] * 3
    FinalSteps.provision(c.store)
    assert c.single().view(action)["decision"] == before
    assert c.counts() == (1, 0, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["owner", "failed", "cancelled"])
async def test_receipt_after_execution_stops(plan, change):
    from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
    from deerflow.persistence.scheduled_task_runs.retirement import EXECUTION_RETIREMENT_PENDING
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

    p = plan
    key, view, ids = await launch(p)
    g = caller(p)
    g.select(key, view["version"], ids)
    worker = g.member(g, key)
    exchange, token = worker._reserve(ids[0], False)
    worker._depart(ids[0], exchange, token)
    reply = p.case.receiver.send(exchange)
    async with p.sf.begin() as session:
        task = await session.get(ScheduledTaskRow, "first")
        if change == "owner":
            task.user_id = "other"
        elif change == "failed":
            run = await session.get(ScheduledTaskRunRow, p.origin.occurrence)
            run.status, run.lease_owner = "failed", EXECUTION_RETIREMENT_PENDING
        else:
            task.status = "cancelled"
    assert worker._finish(ids[0], token, exchange, reply) == "success"
    with p.case.store.write() as rows:
        group = rows["groups"][key]
        assert group["stop"] and group["members"][0]["state"] == "success"
    with pytest.raises(ValueError):
        g.send(key, ids[1])
    if change == "failed":
        assert await p.runs.count_active_runs() == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("before", [299, 301])
async def test_abandoned_retry_keeps_protection_cutoff(plan, before):
    from deerflow.mcp.action_questions import Reply

    p = plan
    key, view, ids = await launch(p)
    g = caller(p)
    g.select(key, view["version"], ids)
    due = p.clock.now + DAY
    p.clock.now = due - timedelta(seconds=before)
    p.case.receiver.responses = [Reply("lost")]
    assert g.send(key, ids[0]) == "unknown"
    g.member(g, key)._reserve(ids[0], True)
    p.clock.now = due + timedelta(seconds=500)
    p.restart()
    await p.poll()
    assert len(p.starts) == (1 if before == 299 else 2)
    assert p.steps.outcome(p.origin, p.case.host, detail=True)[2] == due.timestamp() - before + 300


@pytest.mark.asyncio
async def test_pending_loss_is_durable(plan):
    p = plan
    key, view, ids = await launch(p)
    g = caller(p)
    g.select(key, view["version"], ids)
    p.case.host.hidden = ("actor", "instruction-2")
    with pytest.raises(ValueError):
        g.pending()
    p.case.host.hidden = None
    with pytest.raises(ValueError):
        g.send(key, ids[0])
    assert p.case.counts() == (0, 0, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["open", "reaped", "closed", "departed"])
async def test_forget_also_removes_individual_results(plan, state):
    from deerflow.scheduler.final_steps import _step

    p = plan
    key, view, ids = await launch(p)
    g = caller(p)
    g.select(key, view["version"], ids[:1])
    if state == "departed":
        worker = g.member(g, key)
        exchange, token = worker._reserve(ids[0], False)
        worker._depart(ids[0], exchange, token)
    elif state != "open":
        assert g.send(key, ids[0]) == "success"
        if state == "reaped":
            p.steps.reap()
    p.restart()
    p.case.single().forget(p.case.host.authority.binding)
    with p.case.store.write() as rows:
        assert key not in rows.get("groups", {})
        data = _step(p.case.store.transaction(), p.case.store, "first", p.origin.occurrence)
        assert "outcomes" not in data and "group" not in data and "binding" not in data
        assert (data["end"] is None) == (state == "departed")
    if state == "departed":
        assert (await p.manual())["outcome"] == "conflict"
        p.clock.now += timedelta(seconds=61)
        assert (await p.manual())["outcome"] == "launched"


@pytest.mark.asyncio
@pytest.mark.parametrize("late", [False, True])
async def test_hold_while_receipt_is_unavailable(plan, late):
    p = plan
    key, view, ids = await launch(p, limits=[400000, 1])
    g = caller(p)
    g.select(key, view["version"], ids)
    worker = g.member(g, key)
    exchange, token = worker._reserve(ids[0], False)
    assert worker._depart(ids[0], exchange, token)
    reply = p.case.receiver.send(exchange)
    p.clock.now += timedelta(seconds=2)
    p.restart()
    assert (await p.manual())["outcome"] == "conflict"
    if late:
        caller(p).cancel(key)
        assert (await p.manual())["outcome"] == "conflict"
        p.clock.now += timedelta(seconds=60)
        p.steps.reap()
        assert worker._finish(ids[0], token, exchange, reply) == "unknown"
        assert p.steps.outcome(p.origin, p.case.host, detail=True)[1][0][1] == "unknown"
    else:
        assert worker._finish(ids[0], token, exchange, reply) == "success"
        assert p.steps.outcome(p.origin, p.case.host, detail=True)[2] == time.time()
    assert p.case.counts() == (1, 0, 1)
    assert (await p.manual())["outcome"] == "launched"


@pytest.mark.asyncio
async def test_wait_and_partial_success_do_not_supply_a_verdict(plan):
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow

    p = plan
    await p.task("fresh_thread_per_run")
    async with p.sf.begin() as session:
        t = await session.get(ScheduledTaskRow, "first")
        t.max_runs = 1
        t.goal_objective = "Confirm delivery"
        t.last_run_id, t.last_error = "old", "unmet"
    await p.poll()
    key, view, ids = await launch(p, running=True)
    g = caller(p)
    await p.steps.drained(p.runs, p.origin, now=p.clock.now)
    g.select(key, view["version"], ids)
    assert g.send(key, ids[0]) == "success"
    g.cancel(key)
    p.clock.now += DAY
    await p.poll()
    [run] = await p.runs.list_by_task("first")
    assert run["status"] == "interrupted" and not run.get("goal_verdict")
    task = await p.tasks.get("first", user_id="actor")
    assert (task["last_run_id"], task["last_error"], task["run_count"]) == ("old", "unmet", 1)
    assert len(p.starts) == 1 and p.case.counts() == (1, 0, 1)


@pytest.mark.asyncio
async def test_different_work_can_proceed_after_partial_loss(plan):
    from test_schedule_delivery import grant

    p = plan
    key, view, ids = await launch(p)
    g = caller(p)
    g.select(key, view["version"], ids)

    def lost(exchange):
        p.case.receiver.send(exchange)
        raise TimeoutError

    p.case.adapter._send = lost
    assert g.send(key, ids[0]) == "unknown"
    p.clock.now += DAY
    await p.poll()
    grant(p)
    new = await p.prepare(args=p.case.items()[0]["args"] | {"work": ["independent-period"]})
    assert new.view(p.key)["risk"] == "clear"
    p.case.adapter._send = p.case.receiver.send
    assert new.send(p.key) == "success"
    assert p.case.counts() == (2, 0, 2)
