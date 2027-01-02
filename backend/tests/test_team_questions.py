"""Controlled account callers, independent transactions and a test-only activity source."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event, select, text
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_account_deletion import _local
from test_account_deletion import data_folder as data_folder

from app.gateway.account_data.delete import delete_account
from app.gateway.account_data.removal import Removal
from app.gateway.auth import account_acts, account_rules, account_work
from app.gateway.auth.models import User
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.teams import Denied, Teams
from deerflow.config import app_config
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio
NOW = datetime(2031, 2, 3, 10, 30, 15, 789, tzinfo=UTC)
LIGHT = "  Is the lighting desk free for a cue check?\nΔ  "
POST = "Which freight pickup accepts chilled parcels?"


async def activity(c, team, start):
    from deerflow.persistence.team_questions import TeamQuestionPeriodRow as Period

    async with c.db.sf.begin() as session:
        await SQLiteUserRepository.serialize_accounts(session)
        previous = await session.scalar(select(Period).where(Period.team_id == team, Period.is_current))
        if start:
            if previous:
                assert previous.ended_at is not None and previous.ended_at <= c.now
                previous.is_current = False
                await session.flush()
            session.add(Period(id=uuid4().hex, team_id=team, started_at=c.now, is_current=True))
        else:
            assert previous.ended_at is None
            previous.ended_at = c.now


@pytest_asyncio.fixture
async def case(installation, monkeypatch):
    from app.gateway.team_questions import TeamQuestions, Unavailable

    c = SimpleNamespace(db=installation, now=NOW, config={}, unavailable=Unavailable, sign_in_ways=account_rules.sign_in_ways)

    def provider(*, use_runtime_override):
        assert use_runtime_override is False
        return app_config.AppConfig.model_construct(**c.config)

    monkeypatch.setattr(account_rules, "sign_in_ways", lambda: account_rules.SignInWays())
    c.teams = Teams(c.db.sf, clock=lambda: c.now)
    for name in ("boss", "lead", "first", "next", "other"):
        user = await c.db.users.create_user(User(email=name + "@example.com", password_hash="dummy", system_role="admin" if name == "boss" else "user"))
        setattr(c, name, user)
    c.ask = await c.db.users.get_user_by_id(await _local(c.db, "writer"))
    parent = await c.teams.create(str(c.boss.id), "Main")
    await c.teams.add(str(c.boss.id), parent, str(c.lead.id))
    await c.teams.promote(str(c.boss.id), parent, str(c.lead.id))
    c.team, c.twin = [await c.teams.create(str(c.lead.id), "Blue", parent) for _ in range(2)]
    for team in (c.team, c.twin):
        await activity(c, team, True)
    c.open = lambda: TeamQuestions(c.db.sf, clock=lambda: c.now)
    c.q = c.open()
    monkeypatch.setattr(app_config, "get_app_config", provider)
    return c


async def test_review_and_exact_retry(case, caplog):
    c = case
    q = c.q
    for actor, team in ((c.ask, None), (c.ask, str(c.other.id)), (c.lead, c.team), ("yes", c.team)):
        with pytest.raises(Denied):
            await q.review(actor, team, LIGHT)
    for words in (" ", "a" * 16385, "\0", "\ud800"):
        with pytest.raises(Denied):
            await q.review(c.ask, c.team, words)
    await c.teams.add(str(c.lead.id), c.team, str(c.first.id))
    draft, twin = [await q.review(c.ask, t, LIGHT) for t in (c.team, c.twin)]
    assert draft.name == twin.name and draft.team != twin.team and draft.words == LIGHT
    assert draft.readers == 2 and "join" in draft.audience and "regain" in draft.audience
    assert str(c.first.id) not in str(draft) and LIGHT not in repr(draft)
    for change in (dict(team=c.twin), dict(words=LIGHT.strip()), dict(readers=4), dict(audience="Only me")):
        edited = await q.review(c.ask, c.team, LIGHT)
        with pytest.raises(Denied):
            await q.submit(c.ask, replace(edited, **change), "a")
    await c.teams.leave(str(c.first.id), c.team)
    await c.teams.add(str(c.lead.id), c.team, str(c.next.id))
    with pytest.raises(Denied):
        await q.submit(c.ask, draft, "a")
    reviewed = await q.review(c.ask, c.team, LIGHT)
    assert reviewed.readers == draft.readers
    with pytest.raises(Denied):
        await q.submit(c.other, reviewed, "a")
    assert not await c.db.rows("team_questions")
    c.now += timedelta(seconds=60)
    await asyncio.gather(*(c.open().submit(c.ask, reviewed, "a") for _ in range(3)))
    after = c.open()
    sent = await after.recover(c.ask, "a")
    assert sent.words == LIGHT and sent.team == c.team and sent.sent_at == c.now and sent.deadline == c.now + timedelta(hours=72)
    assert await after.read(c.ask, sent.id) == await q.submit(c.ask, reviewed, "a") == sent
    assert await q.recover(c.other, "a") is None
    for review, key in ((reviewed, "b"), (replace(reviewed, words=POST), "a"), (twin, "a")):
        with pytest.raises(Denied):
            await q.submit(c.ask, review, key)
    assert len(await c.db.rows("team_questions")) == 1
    for person in (c.first, c.boss, c.other):
        with pytest.raises(Denied):
            await q.read(person, sent.id)
    await c.teams.add(str(c.lead.id), c.team, str(c.other.id))
    assert await q.read(c.other, sent.id) == sent
    assert set(vars(sent)) == {"id", "words", "team", "sent_at", "deadline", "state", "ended_at"}
    assert LIGHT not in repr(sent) and "cue check" not in caplog.text
    assert not any("team_question" in r.path for r in c.db.app.routes)


async def send(c, key="first"):
    review = await c.q.review(c.ask, c.team, POST)
    return await c.q.submit(c.ask, review, key)


async def test_leave_and_close(case):
    c = case
    s = await send(c)
    await c.teams.leave(str(c.lead.id), c.team)
    assert (await c.q.read(c.ask, s.id)).state == "open"
    with pytest.raises(Denied):
        await c.q.read(c.lead, s.id)
    with pytest.raises(Denied):
        await c.q.review(c.ask, c.team, POST)
    with c.db.failing("UPDATE team_questions") as failures, pytest.raises(c.unavailable) as error:
        await c.q.close(c.ask, s.id)
    assert failures and POST not in str(error.value)
    assert await c.q.recover(c.ask, "first") == s
    c.now += timedelta(minutes=1)
    await c.q.close(c.ask, s.id)
    ended = c.now
    c.now += timedelta(days=4)
    after = c.open()
    for _ in range(2):
        assert await after.recover(c.ask, "first") == await after.read(c.ask, s.id) == replace(s, state="closed", ended_at=ended)
    assert (await after.close(c.ask, s.id)).ended_at == ended


async def test_off_restoration_and_account_cleanup(case, data_folder):
    c = case
    q = c.q
    leader = str(c.lead.id)
    await c.teams.add(leader, c.team, str(c.first.id))
    s = await send(c)
    await c.teams.leave(str(c.first.id), c.team)
    await c.db.users.disable_identity(LOCAL_ACCOUNT_ISSUER, leader, actor=account_acts.OPERATOR)
    assert (await q.read(c.ask, s.id)).state == "open"
    assert (await q.close(c.ask, s.id)).state == "closed"
    await c.db.users.enable_identity(LOCAL_ACCOUNT_ISSUER, leader, actor=account_acts.OPERATOR, discard_holds=True)
    await c.teams.add(leader, c.team, str(c.first.id))
    assert (await q.read(c.first, s.id)).words == POST
    with pytest.raises(Denied):
        await q.read(c.lead, s.id)
    d = await q.review(c.ask, c.team, LIGHT)
    light = await q.submit(c.ask, d, "second")
    pending = await q.review(c.ask, c.team, POST)
    old = str(c.ask.id)
    await c.db.write("UPDATE users SET needs_setup=true WHERE id=:u", u=old)
    assert old in (await c.teams.roster(None)).on
    for op in (q.recover(c.ask, "second"), q.read(c.ask, s.id), q.close(c.ask, s.id), q.submit(c.ask, d, "second"), q.review(c.ask, c.team, LIGHT)):
        with pytest.raises(Denied):
            await op
    await c.db.write("UPDATE users SET needs_setup=false WHERE id=:u", u=old)
    await c.teams.add(leader, c.team, old)
    assert await q.read(c.ask, light.id) == light
    closed = await q.close(c.ask, light.id)
    assert closed.state == "closed"
    await c.db.users.disable_identity(LOCAL_ACCOUNT_ISSUER, old, actor=account_acts.OPERATOR)
    assert len(await c.db.rows("team_question_claims")) == 3
    with pytest.raises(Denied):
        await q.recover(c.ask, "second")
    await delete_account(c.db.users, old, actor=account_acts.OPERATOR)
    claim = await account_work.claim(c.db.sf, old)
    cleanup = Removal(c.db.app, c.db.sf)
    cleanup._unfinished[old] = set()
    await cleanup._rows(claim, set())
    assert not await c.db.rows("team_question_claims")
    new = await c.db.users.get_user_by_id(await _local(c.db, "writer"))
    assert await q.recover(new, "second") is None
    with pytest.raises(Denied):
        await q.close(new, s.id)
    with pytest.raises(Denied):
        await q.submit(new, pending, "third")
    assert await q.read(c.first, light.id) == closed
    assert (await q.read(c.first, s.id)).words == POST


async def test_submission_uses_one_installation_snapshot(case, monkeypatch):
    c = case
    first = await c.q.review(c.ask, c.team, POST)
    second = await c.q.review(c.ask, c.team, LIGHT)
    before = app_config.AppConfig.model_construct(action_review_wait_seconds=20)
    after = app_config.AppConfig.model_construct(action_review_wait_seconds=21)
    after.auth.local.enabled = False
    reads = []

    def replaced(*, use_runtime_override):
        assert use_runtime_override is False
        reads.append(len(reads))
        return before if len(reads) == 1 else after

    monkeypatch.setattr(app_config, "get_app_config", replaced)
    sent = await c.q.submit(c.ask, first, "first")
    assert sent.deadline == NOW + timedelta(seconds=20)
    assert len(reads) == 1
    with pytest.raises(Denied):
        await c.q.submit(c.ask, second, "second")
    assert len(reads) == 2
    assert len(await c.db.rows("team_questions")) == 1


@pytest.mark.parametrize(("wait", "state"), [(20, "expired"), (21, "closed")])
async def test_provider_controls_only_new_deadlines(case, wait, state):
    c = case
    q = c.q
    review = await q.review(c.ask, c.team, POST)
    for bad in (0, False, 3.5, "60", None, 10**15):
        c.config["action_review_wait_seconds"] = bad
        with pytest.raises(c.unavailable):
            await q.submit(c.ask, review, "one")
    assert await q.recover(c.ask, "one") is None
    c.config["action_review_wait_seconds"] = wait
    first = await q.submit(c.ask, review, "one")
    c.config["action_review_wait_seconds"] = 500
    c.now += timedelta(seconds=20)
    assert first.deadline == NOW + timedelta(seconds=wait)
    assert await q.close(c.ask, first.id) == replace(first, state=state, ended_at=c.now)


async def test_reask_after_expiry(case):
    c = case
    q = c.q
    review = await q.review(c.ask, c.team, POST)
    first = await q.submit(c.ask, review, "one")
    c.now = first.deadline
    expired = replace(first, state="expired", ended_at=c.now)
    assert await q.read(c.ask, first.id) == expired
    c.config["action_review_wait_seconds"] = 21
    await c.teams.add(str(c.lead.id), c.team, str(c.next.id))
    fresh = await q.review(c.ask, c.team, POST)
    assert fresh.readers == review.readers + 1
    new = await q.submit(c.ask, fresh, "two")
    assert new == await q.submit(c.ask, fresh, "two")
    assert new.words == first.words and new.id != first.id and new.deadline == c.now + timedelta(seconds=21)
    assert await q.close(c.ask, first.id) == expired
    assert await q.read(c.next, new.id) == new
    c.now += timedelta(days=1)
    assert await q.submit(c.ask, review, "one") == expired
    assert await q.read(c.next, new.id) == replace(new, state="expired", ended_at=new.deadline)
    assert len(await c.db.rows("team_questions")) == 2


async def test_activity_history_and_failed_evidence(case):
    c = case
    q = c.q
    review = await q.review(c.ask, c.team, POST)
    old = await send(c)
    c.now += timedelta(seconds=10)
    await activity(c, c.team, False)
    end = c.now
    with pytest.raises(Denied):
        await q.review(c.ask, c.team, POST)
    c.now += timedelta(days=5)
    await activity(c, c.team, True)
    assert await q.read(c.lead, old.id) == await q.close(c.ask, old.id) == replace(old, state="finished", ended_at=end)
    with pytest.raises(Denied):
        await q.submit(c.ask, review, "another")
    fresh = await send(c, "new")
    with c.db.failing("FROM team_question_periods"), pytest.raises(c.unavailable):
        await q.recover(c.ask, "new")
    assert await q.read(c.ask, fresh.id) == fresh
    c.now += timedelta(days=4)
    await activity(c, c.team, False)
    assert (await q.close(c.ask, fresh.id)).ended_at == fresh.deadline
    await c.db.write("UPDATE team_question_periods SET is_current=false WHERE team_id=:team", team=c.team)
    with pytest.raises(c.unavailable):
        await q.read(c.ask, fresh.id)


@pytest.mark.parametrize("first", ["close", "finish", "expiry"])
async def test_ordered_close(case, first, monkeypatch):
    c = case
    sent = await send(c)
    c.now = sent.deadline - timedelta(seconds=1)
    entered, waiting, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    serialize = SQLiteUserRepository.serialize_accounts

    async def ordered(session):
        if entered.is_set():
            waiting.set()
            await serialize(session)
        else:
            await serialize(session)
            entered.set()
            await release.wait()

    monkeypatch.setattr(SQLiteUserRepository, "serialize_accounts", staticmethod(ordered))
    close = c.q.close(c.ask, sent.id)
    finish = activity(c, c.team, False)
    if first == "finish":
        close, finish = finish, close
    a = asyncio.create_task(close)
    await asyncio.wait_for(entered.wait(), 10)
    b = asyncio.create_task(finish)
    await asyncio.wait_for(waiting.wait(), 10)
    if first == "expiry":
        c.now = sent.deadline
    release.set()
    await asyncio.gather(a, b)
    assert (await c.q.read(c.ask, sent.id)).state == {"finish": "finished", "close": "closed", "expiry": "expired"}[first]


async def test_abandoned_review_cleanup(case):
    c = case
    sent = await send(c)
    await c.q.review(c.ask, c.team, POST)
    d = await c.q.review(c.ask, c.team, POST)
    c.now += timedelta(days=1)
    with pytest.raises(Denied):
        await c.q.submit(c.ask, d, "never")
    assert await c.q.cleanup() == 1
    assert await c.q.cleanup() == 0
    assert await c.q.recover(c.ask, "first") == sent
    with pytest.raises(Denied):
        await c.q.submit(c.ask, d, "never")
    assert await c.q.recover(c.ask, "never") is None


async def test_observed_expiry_survives_clock_rollback(case):
    c = case
    c.config["action_review_wait_seconds"] = 5
    sent = await send(c)
    c.now = sent.deadline
    expired = replace(sent, state="expired", ended_at=c.now)
    assert await c.q.read(c.lead, sent.id) == expired
    c.now -= timedelta(seconds=1)
    reopened = c.open()
    assert await reopened.recover(c.ask, "first") == expired
    assert await reopened.close(c.ask, sent.id) == expired
    c.now += timedelta(days=1)
    assert await c.open().read(c.ask, sent.id) == expired


async def test_oversized_audience_consumes_pending_review(case, monkeypatch):
    from app.gateway import team_questions

    c = case
    monkeypatch.setattr(team_questions, "_READERS", 1)
    d = await c.q.review(c.ask, c.team, POST)
    await c.teams.add(str(c.lead.id), c.team, str(c.next.id))
    with pytest.raises(c.unavailable):
        await c.q.submit(c.ask, d, "attempt")
    await c.teams.leave(str(c.next.id), c.team)
    with pytest.raises(Denied):
        await c.open().submit(c.ask, d, "attempt")
    assert not await c.db.rows("team_questions")


async def test_rejected_expired_review_survives_clock_rollback(case):
    c = case
    d = await c.q.review(c.ask, c.team, POST)
    c.now += timedelta(minutes=15)
    with pytest.raises(Denied):
        await c.q.submit(c.ask, d, "never")
    c.now -= timedelta(seconds=1)
    with pytest.raises(Denied):
        await c.open().submit(c.ask, d, "never")
    assert not await c.db.rows("team_questions")


@pytest.mark.parametrize("missing", [True, False])
async def test_installation_auth_is_required(case, monkeypatch, missing):
    c = case
    sent = await send(c)
    pending = await c.q.review(c.ask, c.team, LIGHT)
    original = app_config.get_app_config

    def configured(*, use_runtime_override=True):
        if use_runtime_override:
            return app_config.AppConfig.model_construct()
        if missing:
            raise FileNotFoundError
        config = app_config.AppConfig.model_construct()
        config.auth.local.enabled = False
        return config

    monkeypatch.setattr(app_config, "get_app_config", configured)
    monkeypatch.setattr(account_rules, "sign_in_ways", c.sign_in_ways)
    for op in (c.q.read(c.lead, sent.id), c.q.recover(c.ask, "first"), c.q.close(c.ask, sent.id), c.q.review(c.ask, c.team, POST), c.q.submit(c.ask, pending, "second")):
        with pytest.raises(c.unavailable if missing else Denied):
            await op
    assert len(await c.db.rows("team_questions")) == 1
    monkeypatch.setattr(app_config, "get_app_config", original)
    assert await c.open().recover(c.ask, "first") == sent
    if not missing:
        with pytest.raises(Denied):
            await c.open().submit(c.ask, pending, "second")
        assert (await send(c, "second")).id != sent.id


async def test_revoked_review_and_current_members(case):
    c = case
    q = c.q
    lead = str(c.lead.id)
    outsider = str(c.first.id)
    await c.teams.add(lead, c.team, outsider)
    reviewed = await q.review(c.ask, c.team, LIGHT)
    await c.db.users.disable_identity(LOCAL_ACCOUNT_ISSUER, outsider, actor=account_acts.OPERATOR)
    with pytest.raises(Denied):
        await q.submit(c.ask, reviewed, "x")
    one = await q.review(c.ask, c.team, LIGHT)
    assert one.readers == 1
    await c.db.users.enable_identity(LOCAL_ACCOUNT_ISSUER, outsider, actor=account_acts.OPERATOR, discard_holds=True)
    with pytest.raises(Denied):
        await q.submit(c.ask, one, "x")
    with pytest.raises(Denied):
        await q.submit(c.ask, reviewed, "x")
    sent = await send(c)
    restored = await c.db.users.get_user_by_id(outsider)
    assert await q.read(restored, sent.id) == sent
    with pytest.raises(Denied):
        await q.close(restored, sent.id)
    await c.db.write("UPDATE users SET needs_setup=true WHERE id=:id", id=outsider)
    with pytest.raises(Denied):
        await q.read(restored, sent.id)
    d = await q.review(c.ask, c.team, LIGHT)
    await c.db.write("UPDATE users SET token_version=token_version+1 WHERE id=:id", id=str(c.ask.id))
    fresh = await c.db.users.get_user_by_id(str(c.ask.id))
    for who in (fresh, c.ask):
        with pytest.raises(Denied):
            await q.submit(who, d, "other")
    with pytest.raises(Denied):
        await q.recover(c.ask, "first")
    assert await q.recover(fresh, "first") == sent
    async with c.db.sf.begin() as session:
        await SQLiteUserRepository.serialize_accounts(session)
        (await session.get(UserRow, str(c.ask.id))).created_at = datetime(2029, 1, 1, tzinfo=UTC)
    reused = await c.db.users.get_user_by_id(str(c.ask.id))
    with pytest.raises(Denied):
        await q.read(reused, sent.id)
    with pytest.raises(Denied):
        await q.recover(reused, "first")


async def test_lost_write_and_late_command(case, caplog):
    c = case
    d = await c.q.review(c.ask, c.team, LIGHT)
    with c.db.failing("UPDATE team_question_claims") as failed, pytest.raises(c.unavailable) as error:
        await c.q.submit(c.ask, d, "fail")
    assert failed and "cue check" not in caplog.text and "cue check" not in str(error.value)
    assert not await c.db.rows("team_questions") and await c.q.recover(c.ask, "fail") is None
    await c.teams.rename(str(c.lead.id), c.team, "Red")
    with pytest.raises(Denied):
        await c.q.submit(c.ask, d, "fail")
    fresh = await c.q.review(c.ask, c.team, LIGHT)
    await c.teams.add(str(c.lead.id), c.team, str(c.ask.id))
    with pytest.raises(Denied):
        await c.q.submit(c.ask, fresh, "fail")
    assert not await c.db.rows("team_questions")


async def test_no_implied_activity_or_future_start(case):
    c = case
    empty = await c.teams.create(str(c.boss.id), "Unverified")
    with pytest.raises(c.unavailable):
        await c.q.review(c.ask, empty, LIGHT)
    await activity(c, empty, True)
    c.now -= timedelta(microseconds=1)
    with pytest.raises(c.unavailable):
        await c.q.review(c.ask, empty, LIGHT)
    assert not await c.db.rows("team_question_claims")
    assert not await c.db.rows("team_questions")


async def test_end_sessions_waits_for_current_submission(case, monkeypatch):
    from app.gateway import team_questions

    c = case
    reviewed = await c.q.review(c.ask, c.team, LIGHT)
    audience = team_questions._audience
    dispatched = asyncio.Event()
    ending = None

    def dispatch(_conn, _cursor, sql, *_):
        if sql.startswith("UPDATE users SET token_version"):
            dispatched.set()

    async def hold(session, *args):
        nonlocal ending
        ending = asyncio.create_task(c.db.users.end_sessions(str(c.ask.id)))
        async with asyncio.timeout(10):
            await dispatched.wait()
            if session.get_bind().dialect.name == "postgresql":
                blocked = text("SELECT EXISTS(SELECT FROM pg_locks WHERE NOT granted AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))")
                while not ending.done() and not await session.scalar(blocked):
                    await asyncio.sleep(0.01)
            assert not ending.done()
        return await audience(session, *args)

    monkeypatch.setattr(team_questions, "_audience", hold)
    event.listen(c.db.engine.sync_engine, "before_cursor_execute", dispatch)
    try:
        sent = await c.q.submit(c.ask, reviewed, "one")
    finally:
        event.remove(c.db.engine.sync_engine, "before_cursor_execute", dispatch)
        if ending:
            assert await ending
    with pytest.raises(Denied):
        await c.q.recover(c.ask, "one")
    fresh = await c.db.users.get_user_by_id(str(c.ask.id))
    assert await c.q.recover(fresh, "one") == sent
