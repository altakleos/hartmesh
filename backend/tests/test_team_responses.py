"""A controlled host provides current rights in the same store as the accounts."""

import asyncio
import json
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_account_deletion import _local
from test_account_deletion import data_folder as data_folder
from test_team_policy import table, with_responses
from test_team_questions import activity, send
from test_team_questions import case as case

from app.gateway.account_data.delete import delete_account
from app.gateway.account_data.removal import Removal
from app.gateway.auth import account_acts, account_work
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.teams import Denied, Deployment
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.teams import TeamStayRow

pytestmark = pytest.mark.asyncio
ANSWER = "  The projection booth opens at eight.\n✓  "
WORK = "  Reserve a refrigerated van.\nΔ  "
ZONE = "Asia/Kolkata"


async def rights(c, actor, *, create=True, read=True, team=None):
    from deerflow.persistence.team_responses import TeamWorkPermissionRow

    key = team or c.team
    user = str(actor.id)
    async with c.db.sf.begin() as session:
        await SQLiteUserRepository.serialize_accounts(session)
        stay = await session.scalar(select(TeamStayRow.n).where(TeamStayRow.team_id == key, TeamStayRow.user_id == user, TeamStayRow.left_at.is_(None)))
        assert stay
        await session.merge(TeamWorkPermissionRow(team_id=key, user_id=user, stay=stay, account_created=actor.created_at, version=uuid4().hex, can_create=create, can_read=read))


async def apply(c, data):
    deploy = Deployment(c.db.sf)
    raw = json.dumps(data)
    await deploy.apply(await deploy.preview(raw), raw)


@pytest_asyncio.fixture
async def example(case):
    from app.gateway.team_responses import TeamResponses

    c = case
    c.responses = lambda: TeamResponses(c.db.sf, clock=lambda: c.now)
    c.r = c.responses()
    await c.teams.add(str(c.lead.id), c.team, str(c.first.id))
    for person in (c.lead, c.first):
        await rights(c, person)
    c.at = c.now + timedelta(hours=1)
    c.sent = await send(c)
    return c


async def prepare(c, actor, action="accept_work", *, attempt=None, words=None):
    if action == "answer":
        return await c.r.preview(actor, attempt or c.sent.id, action, words or ANSWER)
    return await c.r.preview(actor, attempt or c.sent.id, action, words or WORK, run_at=c.at.isoformat(), zone=ZONE)


@pytest.mark.parametrize("role", ["member", "manager"])
async def test_permissions_in_data_only(example, role):
    c = example
    actor = c.lead if role == "manager" else c.first
    expected_tasks = 0
    for n, (reply, accept) in enumerate(((True, False), (False, True), (True, True), (False, False))):
        other = "member" if role == "manager" else "manager"
        await apply(c, with_responses(answer={role: reply, other: not reply}, accept_work={role: accept, other: not accept}))
        for action, allow in (("answer", reply), ("accept_work", accept)):
            key = f"{n}-{action}"
            attempt = await send(c, key)
            if allow:
                review = await prepare(c, actor, action, attempt=attempt.id)
                result = await c.r.respond(actor, review, key)
                outcome = await c.q.read(c.ask, attempt.id)
                assert outcome == result.question and outcome.responder == str(actor.id)
                assert outcome.ended_at == c.now and outcome.deadline == attempt.deadline
                if action == "answer":
                    assert outcome.state == "answered" and outcome.reply == ANSWER and not result.task
                else:
                    expected_tasks += 1
                    assert outcome.state == "accepted" and outcome.reply is None and result.task.instructions == WORK
            else:
                with pytest.raises(Denied):
                    await prepare(c, actor, action, attempt=attempt.id)
                assert await c.q.read(c.ask, attempt.id) == attempt
            assert len(await c.db.rows("team_tasks")) == expected_tasks
    assert len(await c.db.rows("team_responses")) == 4
    await apply(c, table())
    for act in ("answer", "accept_work"):
        with pytest.raises(Denied):
            await prepare(c, actor, act)
    assert (await c.q.close(c.ask, c.sent.id)).state == "closed"
    assert len(await c.db.rows("team_tasks")) == 2


async def test_competing_acceptors_and_explicit_second_work(example, caplog):
    c = example
    drafts = [await prepare(c, actor, words=text) for actor, text in ((c.lead, WORK), (c.first, "Confirm the order."))]
    assert all(d.question == c.sent and "regain" in d.audience and "join" in d.task_audience for d in drafts)
    assert all(WORK not in repr(d) for d in drafts)
    with c.db.failing("INSERT INTO team_responses") as failed, pytest.raises(c.unavailable) as error:
        await c.r.respond(c.lead, drafts[0], "a")
    assert failed and WORK not in str(error.value)
    assert not await c.db.rows("team_tasks") and await c.q.read(c.ask, c.sent.id) == c.sent
    people = (c.lead, c.first)
    results = await asyncio.gather(*(c.responses().respond(person, drafts[n], f"k{n}") for n, person in enumerate(people)))
    assert results[0] == results[1] and len(await c.db.rows("team_tasks")) == len(await c.db.rows("team_responses")) == 1
    result = results[0]
    assert result.question.state == "accepted" and result.question.reply is None
    assert result.task.setter == result.question.responder and result.task.run_at == c.at and result.task.zone == ZONE
    assert result.task.revision == 1 and result.task.team == c.team and result.task.question_id == c.sent.id
    winner = [str(p.id) for p in people].index(result.task.setter)
    assert result.task.instructions == drafts[winner].words
    assert (await c.q.close(c.ask, c.sent.id)) == result.question == await c.q.recover(c.ask, "first")
    assert set(vars(result.question)) == {*vars(c.sent), "responder", "reply"}
    c.now += timedelta(days=4)
    for n, actor in enumerate(people):
        restored = c.responses()
        assert await restored.outcome(actor, f"k{n}") == await restored.respond(actor, drafts[n], f"k{n}") == result
        with pytest.raises(Denied):
            await restored.respond(actor, drafts[n], "other")
        with pytest.raises(Denied):
            await prepare(c, actor)
    actor = people[1 - winner]
    c.at = c.now + timedelta(hours=3)
    another = await prepare(c, actor, "another", words=result.task.instructions)
    await c.r.respond(actor, another, "more")
    extra = await c.responses().respond(actor, another, "more")
    assert extra == await c.r.outcome(actor, "more")
    assert extra.question == result.question and extra.task.setter == str(actor.id) != result.task.setter
    assert extra.task.stay != result.task.stay and extra.task.instructions == result.task.instructions
    stays = {r["user_id"]: r["n"] for r in await c.db.rows("team_stays") if r["team_id"] == c.team}
    assert all(t.stay == stays[t.setter] for t in (extra.task, result.task))
    changed = await prepare(c, actor, "another", words="Changed")
    for draft, key in ((another, "fresh"), (changed, "more"), (replace(another, words="wrong"), "more")):
        with pytest.raises(Denied):
            await c.r.respond(actor, draft, key)
    tasks = await c.r.linked(actor, c.sent.id)
    assert tasks == (result.task, extra.task) and tasks[:1] == await c.r.linked(actor, c.sent.id, limit=1)
    assert len(await c.db.rows("team_tasks")) == 2 and len(await c.db.rows("team_responses")) == 1
    assert await c.q.read(c.ask, c.sent.id) == result.question
    for task in tasks:
        await c.db.write("DELETE FROM team_tasks WHERE id=:i", i=task.id)
    for n, person in enumerate(people):
        assert (await c.r.respond(person, drafts[n], f"k{n}")).task is None
    assert (await c.r.respond(actor, another, "more")).task is None
    assert not await c.db.rows("team_tasks") and "refrigerated" not in caplog.text


@pytest.mark.parametrize("first", ["answer", "second_reply", "accept_work", "close", "finish", "expiry", "revoke"])
async def test_first_to_the_account_lock_settles(example, first, monkeypatch):
    c = example
    c.now = c.sent.deadline - timedelta(seconds=1)
    c.at = c.now + timedelta(hours=1)
    reply, alternative = [await prepare(c, p, "answer", words=t) for p, t in ((c.lead, ANSWER), (c.first, "Tomorrow."))]
    acceptance = await prepare(c, c.first)
    deploy = Deployment(c.db.sf)
    proposed = json.dumps(with_responses(answer={"manager": False}))
    revocation = await deploy.preview(proposed)
    entered, waiting, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    original = SQLiteUserRepository.serialize_accounts

    async def ordered(session):
        if entered.is_set():
            waiting.set()
            await original(session)
        else:
            await original(session)
            entered.set()
            await release.wait()

    monkeypatch.setattr(SQLiteUserRepository, "serialize_accounts", staticmethod(ordered))
    choices = {
        "answer": lambda: c.r.respond(c.lead, reply, "left"),
        "second_reply": lambda: c.responses().respond(c.first, alternative, "second"),
        "accept_work": lambda: c.responses().respond(c.first, acceptance, "right"),
        "close": lambda: c.q.close(c.ask, c.sent.id),
        "finish": lambda: activity(c, c.team, False),
        "revoke": lambda: deploy.apply(revocation, proposed),
    }
    incoming = "answer" if first == "expiry" else first
    other = "accept_work" if incoming == "answer" else "answer"
    one = asyncio.create_task(choices[incoming]())
    await asyncio.wait_for(entered.wait(), 10)
    two = asyncio.create_task(choices[other]())
    await asyncio.wait_for(waiting.wait(), 10)
    if first == "expiry":
        c.now = c.sent.deadline
    release.set()
    await one
    if first == "revoke":
        with pytest.raises(Denied):
            await two
        assert await c.q.read(c.ask, c.sent.id) == c.sent
        return
    result = await two
    if first == "finish":
        c.now += timedelta(days=5)
        await activity(c, c.team, True)
    elif first == "expiry":
        c.now -= timedelta(seconds=1)
    expected = {"answer": "answered", "second_reply": "answered", "accept_work": "accepted", "close": "closed", "expiry": "expired", "finish": "finished"}[first]
    final = await c.open().read(c.ask, c.sent.id)
    assert final == result.question == await c.q.close(c.ask, c.sent.id)
    assert final.state == expected
    assert final.ended_at == (c.sent.deadline if first == "expiry" else c.sent.deadline - timedelta(seconds=1))
    assert len(await c.db.rows("team_tasks")) == int(first == "accept_work")
    assert len(await c.db.rows("team_responses")) == int(expected in ("accepted", "answered"))
    if expected in ("accepted", "answered"):
        assert final.responder == str((c.lead if first == "answer" else c.first).id)
        assert final.reply == {"answer": ANSWER, "second_reply": "Tomorrow.", "accept_work": None}[first]
    if expected == "answered":
        with pytest.raises(Denied):
            await prepare(c, c.first, "another")
    if first == "expiry":
        fresh = await send(c, "new")
        assert fresh.words == c.sent.words and fresh.id != c.sent.id
        assert (await c.responses().respond(c.lead, reply, "left")).question == final
        assert await c.q.read(c.ask, fresh.id) == fresh


async def test_time_checked_again_at_write_and_on_late_retry(example):
    c = example
    for zone, at in (("not a zone", c.at.isoformat()), (ZONE, "tomorrow"), (ZONE, "2040-01-01T00:00:00"), (ZONE, c.now.isoformat()), (ZONE, "")):
        with pytest.raises(Denied):
            await c.r.preview(c.first, c.sent.id, "accept_work", WORK, run_at=at, zone=zone)
    c.at = c.now + timedelta(seconds=1)
    task = await prepare(c, c.lead)
    c.now = c.at
    with pytest.raises(Denied):
        await c.r.respond(c.lead, task, "gone")
    assert not await c.db.rows("team_tasks")


async def test_witnessed_expiry_survives_denial_and_clock_correction(example):
    c = example
    draft = await prepare(c, c.first)
    original = c.now
    c.now = c.sent.deadline
    with pytest.raises(Denied):
        await c.r.respond(c.first, draft, "late")
    c.now = original
    assert await c.r.outcome(c.first, "late") is None
    assert (await c.q.read(c.ask, c.sent.id)).state == "expired"
    with pytest.raises(Denied):
        await prepare(c, c.first)
    assert not await c.db.rows("team_tasks")


async def test_recheck_expiry_at_write(example):
    c = example
    c.now = c.sent.deadline - timedelta(seconds=1)
    review = await prepare(c, c.first, "answer")
    last = iter([c.now, c.sent.deadline])
    c.r.clock = lambda: next(last)
    result = await c.r.respond(c.first, review, "edge")
    assert result.question.state == "expired"
    assert (await c.q.read(c.ask, c.sent.id)).state == "expired"
    assert not await c.db.rows("team_responses")


async def test_proposal_conflicts_and_reader_change(example):
    c = example
    draft = await prepare(c, c.first, "answer")
    assert "join" in draft.audience and "regain" in draft.audience
    assert draft.task_audience is None and draft.readers == 3 and draft.words == ANSWER
    for actor in (c.boss, c.other, c.ask, c.next):
        with pytest.raises(Denied):
            await prepare(c, actor, "answer")
    for act in ("approve", "another", "send", True):
        with pytest.raises(Denied):
            await prepare(c, c.first, act)
    with pytest.raises(Denied):
        await c.r.preview(c.lead, c.sent.id, "answer", ANSWER, run_at=c.at.isoformat(), zone=ZONE)
    task = await prepare(c, c.first)
    assert task.readers == 3 and task.task_readers == 2
    for change in (
        dict(action="another"),
        dict(question=replace(c.sent, team=c.twin)),
        dict(question=replace(c.sent, id=c.twin)),
        dict(zone="UTC"),
        dict(run_at=(c.at + timedelta(days=1)).isoformat()),
        dict(words="Another"),
        dict(audience="Private"),
    ):
        with pytest.raises(Denied):
            await c.r.respond(c.first, replace(task, **change), "altered")
    with pytest.raises(Denied):
        await c.r.respond(c.lead, task, "wrong")
    assert await c.r.outcome(c.first, "altered") is None
    await c.r.cancel_response(c.first, task.id)
    with pytest.raises(Denied):
        await c.r.respond(c.first, task, "cancelled")
    await c.teams.add(str(c.lead.id), c.team, str(c.next.id))
    hidden = await prepare(c, c.first, "answer")
    await c.teams.leave(str(c.next.id), c.team)
    await c.teams.add(str(c.lead.id), c.team, str(c.other.id))
    fresh = await prepare(c, c.first, "answer")
    assert hidden.readers == fresh.readers
    for previous in (hidden, draft):
        with pytest.raises(Denied):
            await c.r.respond(c.first, previous, "stale")
    await c.teams.promote(str(c.lead.id), c.team, str(c.first.id))
    with pytest.raises(Denied):
        await c.r.respond(c.first, fresh, "old")
    changed = await prepare(c, c.first, "answer")
    await c.db.write("UPDATE users SET needs_setup=true WHERE id=:u", u=str(c.ask.id))
    with pytest.raises(Denied):
        await c.r.respond(c.first, changed, "ineligible-reader")
    await c.db.write("UPDATE users SET needs_setup=false WHERE id=:u", u=str(c.ask.id))
    assert await c.q.read(c.ask, c.sent.id) == c.sent
    abandoned = await prepare(c, c.lead, "answer")
    kept = await prepare(c, c.first, "answer")
    await prepare(c, c.first, "answer", words="Other unsent draft")
    await c.r.respond(c.first, kept, "winner")
    assert (await c.r.outcome(c.first, "winner")).question.reply == ANSWER
    with c.db.failing("FROM team_response_claims"), pytest.raises(c.unavailable):
        await c.r.outcome(c.first, "winner")
    c.now += timedelta(days=2)
    assert await c.r.cleanup_responses() == 2
    assert await c.r.cleanup_responses() == 0
    with pytest.raises(Denied):
        await c.r.respond(c.lead, abandoned, "replayed")
    assert (await c.responses().respond(c.first, kept, "winner")).question.reply == ANSWER


async def test_work_flags_are_booleans_at_storage(example):
    from sqlalchemy.exc import DBAPIError

    c = example
    for flag in ("can_read", "can_create"):
        with pytest.raises(DBAPIError):
            await c.db.write(f"UPDATE team_work_permissions SET {flag}=2")


async def test_malformed_work_flags_cannot_grant_after_review(example):
    from sqlalchemy import text

    c = example
    if c.db.engine.dialect.name == "postgresql":
        # PostgreSQL normalizes text 'false' to a native boolean.
        draft = await prepare(c, c.first)
        await c.db.write("UPDATE team_work_permissions SET can_read='false',can_create='false'")
        with pytest.raises(Denied):
            await c.r.respond(c.first, draft, "bad")
        assert not await c.db.rows("team_tasks") and not await c.db.rows("team_responses")
        return
    saved = await c.r.respond(c.first, await prepare(c, c.first), "saved")
    for n, fields in enumerate(("can_read='false', can_create='false'", "can_create=2", "can_read=2")):
        attempt = await send(c, f"bad-{n}")
        draft = await prepare(c, c.first, attempt=attempt.id)
        async with c.db.engine.begin() as db:
            await db.exec_driver_sql("PRAGMA ignore_check_constraints=ON")
            try:
                await db.execute(text(f"UPDATE team_work_permissions SET {fields} WHERE user_id=:id"), {"id": str(c.first.id)})
            finally:
                await db.exec_driver_sql("PRAGMA ignore_check_constraints=OFF")
        with pytest.raises(Denied):
            await c.r.respond(c.first, draft, f"bad-{n}")
        assert await c.q.read(c.ask, attempt.id) == attempt
        assert await c.r.linked(c.first, c.sent.id) == ()
        assert (await c.r.outcome(c.first, "saved")).task is None
        with pytest.raises(Denied):
            await c.r.task(c.first, saved.task.id)
        await c.db.write("DELETE FROM team_work_permissions WHERE user_id=:id", id=str(c.first.id))
        await rights(c, c.first)
    assert len(await c.db.rows("team_tasks")) == len(await c.db.rows("team_responses")) == 1


async def test_authority_and_status_never_restore_access(example, caplog):
    c = example
    await c.db.write("DELETE FROM team_work_permissions WHERE user_id=:u", u=str(c.lead.id))
    with pytest.raises(Denied):
        await prepare(c, c.lead)
    await rights(c, c.lead)
    for change in (dict(), dict(read=False), dict(create=False)):
        draft = await prepare(c, c.lead)
        await rights(c, c.lead, **change)
        with pytest.raises(Denied):
            await c.r.respond(c.lead, draft, "stale")
        assert not await c.db.rows("team_tasks") and not await c.db.rows("team_responses")
        await rights(c, c.lead)
        with pytest.raises(Denied):
            await c.r.respond(c.lead, draft, "stale")
    draft = await prepare(c, c.lead)
    await rights(c, c.first, read=False)
    with pytest.raises(Denied):
        await c.r.respond(c.lead, draft, "reader")
    assert not await c.db.rows("team_tasks") and not await c.db.rows("team_responses")
    await rights(c, c.first)
    disabled = await prepare(c, c.first)
    await c.db.write("UPDATE users SET needs_setup=true WHERE id=:u", u=str(c.first.id))
    with pytest.raises(Denied):
        await c.r.respond(c.first, disabled, "worker")
    await c.db.write("UPDATE users SET needs_setup=false WHERE id=:u", u=str(c.first.id))
    with pytest.raises(Denied):
        await c.r.respond(c.first, disabled, "worker")
    ready = await prepare(c, c.lead)
    accepted = await c.r.respond(c.lead, ready, "take")
    await apply(c, table())
    for p in (c.lead, c.first):
        assert await c.r.task(p, accepted.task.id) == accepted.task
        assert await c.r.linked(p, c.sent.id) == (accepted.task,)
    await rights(c, c.lead, read=False)
    assert (await c.r.outcome(c.lead, "take")).task is None
    assert (await c.r.respond(c.lead, ready, "take")).task is None
    for p in (c.ask, c.lead):
        assert await c.r.linked(p, c.sent.id) == ()
        assert await c.q.read(p, c.sent.id) == accepted.question
        with pytest.raises(Denied) as denial:
            await c.r.task(p, accepted.task.id)
        assert WORK not in str(denial.value) and accepted.task.id not in str(denial.value)
    assert await c.r.task(c.first, accepted.task.id) == accepted.task
    assert "refrigerated" not in caplog.text
    assert str(c.lead.id) not in repr(accepted) and accepted.task.id not in repr(accepted.task)
    with pytest.raises(Denied):
        await c.r.linked(c.first, c.sent.id, limit=65)


async def test_team_retains_work_after_transfer_and_account_removal(example, data_folder):
    c = example
    person = str(c.first.id)
    lead = str(c.lead.id)
    draft = await prepare(c, c.first)
    accepted = await c.r.respond(c.first, draft, "one")
    await prepare(c, c.first, "another")
    await c.teams.add(lead, c.team, str(c.next.id))
    with pytest.raises(Denied):
        await c.r.task(c.next, accepted.task.id)
    await rights(c, c.next)
    await c.teams.promote(lead, c.team, str(c.next.id))
    await c.teams.demote(str(c.next.id), c.team, lead)
    await c.teams.promote(str(c.next.id), c.team, lead)
    await c.teams.move(lead, c.team, c.twin)
    assert (await c.teams.roster(c.team)).parent_id == c.twin
    assert await c.r.linked(c.next, c.sent.id) == (accepted.task,)
    await c.db.users.disable_identity(LOCAL_ACCOUNT_ISSUER, person, actor=account_acts.OPERATOR)
    with pytest.raises(Denied):
        await c.r.task(c.first, accepted.task.id)
    await c.db.users.enable_identity(LOCAL_ACCOUNT_ISSUER, person, actor=account_acts.OPERATOR, discard_holds=True)
    c.first = await c.db.users.get_user_by_id(person)
    assert await c.r.task(c.first, accepted.task.id) == accepted.task
    await c.teams.leave(person, c.team)
    for read in (c.r.linked(c.first, c.sent.id), c.r.task(c.first, accepted.task.id), c.r.outcome(c.first, "one"), c.r.respond(c.first, draft, "one"), c.q.read(c.first, c.sent.id)):
        with pytest.raises(Denied):
            await read
    assert await c.r.task(c.lead, accepted.task.id) == accepted.task
    await c.teams.add(lead, c.team, person)
    with pytest.raises(Denied):
        await c.r.task(c.first, accepted.task.id)
    await rights(c, c.first)
    assert await c.r.task(c.first, accepted.task.id) == accepted.task
    await c.db.users.disable_identity(LOCAL_ACCOUNT_ISSUER, person, actor=account_acts.OPERATOR)
    await delete_account(c.db.users, person, actor=account_acts.OPERATOR)
    claim = await account_work.claim(c.db.sf, person)
    removal = Removal(c.db.app, c.db.sf)
    removal._unfinished[person] = set()
    await removal._rows(claim, set())
    assert not await c.db.rows("team_response_claims")
    for table_name in ("team_work_permissions", "team_stays"):
        assert not any(r["user_id"] == person for r in await c.db.rows(table_name))
    new = await c.db.users.get_user_by_id(await _local(c.db, "first"))
    assert str(new.id) != person and await c.r.outcome(new, "one") is None
    with pytest.raises(Denied):
        await c.r.respond(new, draft, "one")
    assert await c.q.read(c.ask, c.sent.id) == accepted.question
    assert await c.r.task(c.next, accepted.task.id) == accepted.task
    asker = str(c.ask.id)
    assert await c.r.linked(c.ask, c.sent.id) == ()
    await c.teams.add(lead, c.team, asker)
    assert await c.r.linked(c.ask, c.sent.id) == ()
    await rights(c, c.ask)
    assert await c.r.linked(c.ask, c.sent.id) == (accepted.task,)
    await c.teams.leave(asker, c.team)
    assert await c.r.linked(c.ask, c.sent.id) == () and await c.q.read(c.ask, c.sent.id) == accepted.question


async def test_outside_dispatch_and_discovery(example, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from fastapi import HTTPException

    from app.gateway import account_export, discover_tasks
    from app.gateway.routers import scheduled_tasks
    from deerflow.persistence.scheduled_tasks.sql import ScheduledTaskRepository

    c = example
    sent = await c.r.respond(c.lead, await prepare(c, c.lead), "take")
    c.now += timedelta(days=5)
    repo = ScheduledTaskRepository(c.db.sf)
    assert await repo.claim_due_tasks(now=c.now, lease_owner="a", lease_seconds=45, limit=5) == []
    assert await repo.get_internal(sent.task.id) is None
    service = AsyncMock()
    request = SimpleNamespace(app=c.db.app, state=SimpleNamespace())
    monkeypatch.setattr(c.db.app.state, "scheduled_task_repo", repo, raising=False)
    monkeypatch.setattr(scheduled_tasks, "get_scheduled_task_repo", lambda _: repo)
    monkeypatch.setattr(scheduled_tasks, "get_scheduled_task_service", lambda _: service)
    for person in (c.ask, c.lead, c.first, c.boss):
        request.state.auth = SimpleNamespace(is_authenticated=True, require_user=lambda: person, has_permission=lambda resource, _: resource in ("threads", "runs"))
        assert [item async for item in discover_tasks.tasks(request, 10)] == []
        assert not await repo.list_web_notices(str(person.id))
        assert "refrigerated" not in str(await account_export.team_stays_export_document(str(person.id)))
        monkeypatch.setattr(scheduled_tasks, "get_optional_user_from_request", AsyncMock(return_value=person))
        with pytest.raises(HTTPException) as refusal:
            await scheduled_tasks.trigger_scheduled_task(sent.task.id, request)
        assert refusal.value.status_code == 404
    service.dispatch_task.assert_not_awaited()
    for name in ("runs", "scheduled_tasks", "scheduled_task_runs", "agent_work", "agent_conversations", "threads_meta"):
        assert not await c.db.rows(name)
    assert not any("team_task" in route.path or "team_response" in route.path for route in c.db.app.routes)
    assert await c.r.task(c.first, sent.task.id) == sent.task


async def test_late_competitor_needs_a_valid_review(example):
    c = example
    draft = await prepare(c, c.first)
    dropped = await prepare(c, c.first)
    await c.r.cancel_response(c.first, dropped.id)
    winner = await prepare(c, c.lead, "answer")
    answer = await c.r.respond(c.lead, winner, "winner")
    c.now += timedelta(minutes=15)
    for old in (draft, dropped):
        with pytest.raises(Denied):
            await c.r.respond(c.first, old, "late")
        assert await c.r.outcome(c.first, "late") is None
    assert await c.q.read(c.first, c.sent.id) == answer.question
    assert (await c.r.outcome(c.lead, "winner")) == answer
    assert await c.r.respond(c.lead, winner, "winner") == answer
    assert not await c.db.rows("team_tasks")


async def test_reject_unbounded_evidence_before_encoding(example, monkeypatch):
    from app.gateway import team_responses

    c = example
    draft = await prepare(c, c.first)

    def no_encoding(*args):
        pytest.fail("Oversized review reached the encoder")

    monkeypatch.setattr(team_responses, "_digest", no_encoding)
    for change in (
        dict(question=replace(c.sent, words="x" * 16385)),
        dict(team_name="x" * 1025),
        dict(task_audience="x" * 1025),
        dict(effect="x" * 1025),
        dict(audience="x" * 1025),
        dict(readers=10000),
        dict(task_readers=True),
        dict(question=replace(c.sent, deadline=c.sent.deadline.isoformat())),
    ):
        with pytest.raises(Denied):
            await c.r.respond(c.first, replace(draft, **change), "invalid")
    assert not await c.db.rows("team_tasks")
