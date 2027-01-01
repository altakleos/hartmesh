"""A real timed assignment and its company service, without a live model."""

import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from _recovery_fields import arguments
from support.account_cases import Accounts
from support.action_receiver import Caller, Case, Receiver, question
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_synth_worker import company as company
from test_timed_piece_ends import works as works
from test_timed_piece_skips import resume
from test_work_execution import execution as execution

from deerflow.agent_instances.contract import Refusal
from deerflow.agent_instances.timed_tasks import require_newest
from deerflow.persistence.postgres_schema import dsn_with_search_path
from deerflow.runtime import result_history
from deerflow.scheduler.final_steps import FinalSteps


@pytest.mark.asyncio
@pytest.mark.parametrize("manual", [False, True])
@pytest.mark.parametrize("once", [True, False])
async def test_assignment_needs_its_original_requester(company, tmp_path, manual, works, once):
    c = company
    engine = c.sf.kw["bind"]
    if engine.dialect.name == "sqlite":
        url = engine.url.set(drivername="sqlite")
    else:
        async with engine.connect() as connection:
            schema = await connection.scalar(sa.text("select current_schema()"))
        url = sa.make_url(dsn_with_search_path(str(engine.url.set(drivername="postgresql").render_as_string(hide_password=False)), schema)).set(drivername="postgresql+psycopg")
    local = sa.create_engine(url)
    try:
        host = Caller(tmp_path)
        case = Case(local, host, Receiver(tmp_path / "receipts.db"), fresh=True)
        host.user = "alice"
        host.respondents = {"alice", "bob"}
        host.authority = replace(host.authority, actor=host.user)
        Accounts(case, provisioned=True)
        FinalSteps.provision(case.store)
        steps = FinalSteps(case.store)
        managed = steps.sessions(engine)
        c.sf.configure(sync_session_class=managed.kw["sync_session_class"], info=managed.kw["info"])
        c.opens = True
        now = datetime.now(UTC)
        await c.give(schedule_spec={"cron": "0 9 * * *"}, next_run_at=now + timedelta(days=1) if manual else now - timedelta(minutes=1))
        if manual:
            task = await c.tasks.get_internal("weekly")
            await c.scheduler.dispatch_task(task, now=now, trigger="manual")
        else:
            await c.poll()
        [(row, piece)] = await c.history()
        assert row.status == "running"
        origin = steps.origin(row.task_id, row.id, row.run_id, "alice")
        host.authority = replace(host.authority, work=origin.work)
        r = steps.review(origin, host, case.adapter)
        with result_history.bind(origin.work, result_history.History("local")):
            key = r.create(r.issue(), arguments(), time.time() + 360000)
        assert r.view(key)["state"] == "review"
        choice = r.view(key)["decision"]
        await c.settle()
        await c.poll()
        assert await c.times.count_active_runs() == 0
        async with c.sf() as session:
            with pytest.raises(Refusal):
                await require_newest(session, piece.work_id, starts="another")
        with pytest.raises(Refusal) as refused:
            await resume(works[0])
        assert refused.value.reason == "piece-waits"
        date = (await c.task()).next_run_at.replace(tzinfo=UTC)
        if once:
            await c.tasks.update("weekly", user_id="alice", updates={"schedule_type": "once", "schedule_spec": {"run_at": date.isoformat()}}, kinds=("agent_work",))
        await c.start_gateway().run_once(now=date)
        assert len(c.launched) == 1
        if once:
            assert (await c.task()).status == "completed"
            assert (await c.history())[-1][0].status == "skipped"
        else:
            assert steps.skips(origin, host) == [date]
        host.user = "bob"
        with pytest.raises(ValueError):
            r.answer(key, choice, "approve")
        host.user = "alice"
        r.answer(key, choice, "approve")
        case.receiver.responses = [question()]
        assert r.send(key) == "service"
        with pytest.raises(Refusal) as refused:
            await resume(works[0])
        assert refused.value.reason == "piece-waits"
        r.answer(key, r.view(key)["decision"], "ALLOW")
        assert r.send(key) == "success"
        assert case.counts() == (1, 1, 1)
        if not once:
            await c.scheduler.run_once(now=(await c.task()).next_run_at.replace(tzinfo=UTC))
            assert len(c.launched) == 2
    finally:
        local.dispose()
