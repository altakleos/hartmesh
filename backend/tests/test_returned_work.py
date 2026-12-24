"""Whoever was turned on again reads once what works again, through the Gateway's own routes."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_people_routes import _signed_in, _synth
from test_people_routes import casey as casey
from test_people_routes import page as page
from test_synth_personal_grant_lifecycle import save

from app.gateway.auth import account_work, people_page
from deerflow.persistence.channel_connections import ChannelConnectionRepository, ChannelCredentialCipher
from deerflow.persistence.mcp_tasks import McpTaskRepository
from deerflow.persistence.run import RunRepository
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.service_connections.model import SynthConnectionGrantRow
from deerflow.persistence.subagent_batches import SubagentBatchRepository

pytestmark = pytest.mark.asyncio
WORK = "/api/v1/auth/returned-work"


@pytest_asyncio.fixture
async def toni(page, casey):
    """Somebody with work of their own, at the workspace again after an administrator turned them off and on."""
    sf, account = page.installation.sf, await _signed_in(page)
    schedules, chat = ScheduledTaskRepository(sf), ChannelConnectionRepository(sf, cipher=ChannelCredentialCipher.from_key("test"))
    server = account_work.AccountWork(
        account_work.Reach(sf=sf, users=page.installation.users, runs=RunRepository(sf), schedules=schedules, batches=SubagentBatchRepository(sf), tasks=McpTaskRepository(sf), connections=chat, sandboxes=False)
    )

    async def schedule(*, once=None):
        task, at = str(uuid4()), once or datetime.now(UTC) + timedelta(days=1)
        how = {"schedule_type": "once", "schedule_spec": {"run_at": at.isoformat()}} if once else {"schedule_type": "cron", "schedule_spec": {"cron": "0 9 * * 1"}}
        await schedules.create(task_id=task, user_id=account, thread_id=f"t-{task}", context_mode="reuse_thread", assistant_id="lead_agent", title="Weekly numbers", prompt="Send them", timezone="UTC", next_run_at=at, **how)
        return task

    async def app(provider, name="U1"):
        return (await chat.upsert_connection(owner_user_id=account, provider=provider, external_account_id=name, workspace_id="T1"))["id"]

    async def connection(*synths):
        async with sf.begin() as session:
            row, _ = await session.run_sync(save, account)
            for synth in synths:
                session.add(SynthConnectionGrantRow(agent_instance_id=synth, connection_id=row, user_id=account, granted_at=datetime.now(UTC)))
        return row

    async with page.browser() as browser:
        await page.session_of(browser, account)

        async def off():
            assert (await page.act(casey, account, "turn-off")).status_code == 200

        async def on(*, restored=True):
            back = await page.act(casey, account, "turn-on", act_id := str(uuid4()))
            assert back.status_code == 200, back.text
            if restored:
                await server.look()
            await page.session_of(browser, account)
            return act_id

        async def read():
            """What the person is told, and whether the page was asked to look at all."""
            answer, features = await browser.get(WORK), await browser.get("/api/features")
            assert (answer.status_code, answer.headers["cache-control"]) == (200, "no-store"), answer.text
            told = answer.json()["returned"]
            assert set(answer.json()) == {"returned"} and features.json().get("returned_work", "absent") == ("absent" if told is None else True)
            return told

        async def ok(which):
            return await browser.post(WORK, json={"id": which}, headers={"X-CSRF-Token": browser.cookies["csrf_token"]})

        async def rows():
            return await page.installation.rows("account_returned_work")

        yield SimpleNamespace(id=account, browser=browser, schedules=schedules, chat=chat, server=server, schedule=schedule, app=app, connection=connection, off=off, on=on, read=read, ok=ok, rows=rows, write=page.installation.write)


async def _all_of_it(page, toni):
    synths = [await _synth(page.installation, toni.id, "private", "active", "Reader") for _ in range(2)]
    return SimpleNamespace(weekly=await toni.schedule(), daily=await toni.schedule(), slack=await toni.app("slack"), second=await toni.app("slack", "U2"), telegram=await toni.app("telegram"), mail=await toni.connection(*synths))


async def test_what_works_again_is_told_until_it_was_read(page, toni):
    await _all_of_it(page, toni)
    assert await toni.read() is None
    await toni.off()
    act_id = await toni.on()
    said = {"id": act_id, "schedules": 2, "apps": ["slack", "telegram"], "connections": 1}
    before = await toni.rows()
    assert [await toni.read() for _ in range(2)] == [said, said] and await toni.rows() == before
    answers = [await toni.ok(act_id) for _ in range(2)]
    assert [(answer.status_code, answer.json(), answer.headers["cache-control"]) for answer in answers] == [(200, {"returned": None}, "no-store")] * 2
    assert await toni.read() is None
    (row,) = await toni.rows()
    assert row["told_at"] is not None


async def test_only_what_works_when_it_is_read_is_told(page, toni):
    had = await _all_of_it(page, toni)
    await toni.off()
    act_id = await toni.on()
    await toni.write("DELETE FROM scheduled_tasks WHERE id = :id", id=had.weekly)
    await toni.write("UPDATE channel_connections SET status = 'revoked' WHERE id = :id", id=had.slack)
    assert await toni.read() == {"id": act_id, "schedules": 1, "apps": ["slack", "telegram"], "connections": 1}, "the second Slack account still works"
    await toni.write("UPDATE channel_connections SET status = 'held' WHERE id = :id", id=had.second)
    await toni.schedules.update(had.daily, user_id=toni.id, updates={"status": "paused"})
    await toni.write("UPDATE service_connections SET state = 'needs-reconnect', state_reason = 'token-refused'")
    assert await toni.read() == {"id": act_id, "schedules": 0, "apps": ["telegram"], "connections": 0}
    await toni.write("UPDATE service_connections SET state = 'connected', state_reason = NULL")
    await toni.write("UPDATE agent_instances SET status = 'suspended'")
    await toni.write("UPDATE channel_connections SET status = 'revoked'")
    assert await toni.read() is None, "nothing is left to tell"


async def test_what_did_not_come_back_is_not_told(toni):
    once = await toni.schedule(once=datetime.now(UTC) + timedelta(hours=1))
    weekly = await toni.schedule()
    await toni.off()
    # Its one time went by while the account was off; the other the person had paused before.
    await toni.write("UPDATE scheduled_tasks SET schedule_spec = :spec WHERE id = :id", spec='{"run_at": "2026-01-01T00:00:00+00:00"}', id=once)
    act_id = await toni.on()
    assert (await toni.read()) == {"id": act_id, "schedules": 1, "apps": [], "connections": 0}, weekly


async def test_nothing_is_told_while_the_server_still_brings_it_back(page, toni):
    await _all_of_it(page, toni)
    await toni.off()
    act_id = await toni.on(restored=False)
    assert await toni.read() is None
    # Longer than two minutes nobody waits: what works by then is told.
    await toni.write("UPDATE account_work SET started_at = started_at - 120")
    assert await toni.read() == {"id": act_id, "schedules": 0, "apps": [], "connections": 1}
    await toni.ok(act_id)
    await toni.server.look()
    assert await toni.read() is None, "what comes after it was read is not told again"


async def test_what_can_not_be_brought_back_does_not_hold_up_the_rest(page, toni, monkeypatch):
    await toni.schedule(), await toni.app("slack")

    async def unavailable(*_args, **_values):
        raise OSError("no answer")

    await toni.off()
    with monkeypatch.context() as patch:
        patch.setattr(toni.chat, "restore_held_connection", unavailable)
        act_id = await toni.on()
        assert await toni.read() == {"id": act_id, "schedules": 1, "apps": [], "connections": 0}
    await toni.write("UPDATE account_work SET lease_expires_at = 0")
    await toni.server.look()
    assert (await toni.read())["apps"] == ["slack"]


async def test_turned_off_again_before_it_was_read(toni):
    await toni.schedule()
    await toni.off()
    first = await toni.on()
    await toni.off()
    assert await toni.rows() == []
    second = await toni.on()
    said = {"id": second, "schedules": 1, "apps": [], "connections": 0}
    late = await toni.ok(first)
    assert (late.status_code, late.json()) == (200, {"returned": said}), "another tab still showed the one before"
    assert await toni.read() == said and (await toni.ok(second)).json() == {"returned": None}


async def test_numbers_of_an_earlier_release_are_not_told(toni):
    """It counted what came back and did not keep what that was."""
    await toni.schedule()
    await toni.off()
    await toni.on()
    await toni.write("UPDATE account_returned_work SET items = :items", items='{"schedules": 1, "connections": 2}')
    assert await toni.read() is None


async def test_who_may_read_it(page, casey, toni, monkeypatch):
    from app.gateway.auth.pat import generate_pat_token, pat_token_digest

    await toni.schedule()
    await toni.off()
    act_id = await toni.on()
    csrf = {"X-CSRF-Token": casey.cookies["csrf_token"]}
    other = await casey.post(WORK, json={"id": act_id}, headers=csrf)
    assert (await casey.get(WORK)).json() == {"returned": None} == other.json(), "it is told to nobody else"
    raw = generate_pat_token()
    await page.installation.app.state.pat_repo.create(user_id=toni.id, name="mail", scopes=["threads:read"], token_digest=pat_token_digest(raw))
    async with page.browser() as browser:
        assert ((await browser.get(WORK)).status_code, (await browser.post(WORK, json={"id": act_id})).status_code) == (401, 403)
        browser.headers["Authorization"] = f"Bearer {raw}"
        assert [answer.status_code for answer in (await browser.get(WORK), await browser.post(WORK, json={"id": act_id}))] == [403, 403]
    assert (await toni.browser.post(WORK, json={"id": act_id})).status_code == 403, "without the CSRF token"
    for body in ({}, {"id": 1}, {"id": act_id, "more": 1}, {"id": "x" * 100}):
        wrong = await toni.browser.post(WORK, json=body, headers={"X-CSRF-Token": toni.browser.cookies["csrf_token"]})
        assert (wrong.status_code, wrong.json()["detail"]["code"]) == (422, "not_understood")
    with page.installation.failing("UPDATE account_returned_work") as met:
        busy = await toni.ok(act_id)
    assert met and (busy.status_code, busy.json()["detail"]["code"]) == (503, "busy")
    with page.installation.failing("FROM account_returned_work"):
        features = await toni.browser.get("/api/features")
    assert features.status_code == 200 and "returned_work" not in features.json(), "the workspace opens all the same"
    assert (await toni.read())["id"] == act_id

    monkeypatch.setattr(people_page, "PEOPLE_PAGE_READY", False)
    unknown = await toni.browser.get("/api/v1/no-such-thing")
    for answer in (await toni.browser.get(WORK), await toni.ok(act_id)):
        assert (answer.status_code, answer.content) == (404, unknown.content)
    assert "returned_work" not in (await toni.browser.get("/api/features")).json()
