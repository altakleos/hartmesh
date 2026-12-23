"""A person chooses their password with a link: what the database keeps, on both databases."""

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import OperationalError
from support.account_installation import PASSWORD, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway import account_export
from app.gateway.auth import account_acts, password_links
from app.gateway.auth.password import verify_password
from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository
from deerflow.persistence.user.model import UserRow
from deerflow.persistence.user.password_link import PasswordLinkRow

BACKEND = Path(__file__).parents[1]
OWN = "My-0wn-Choice!"
NOON = datetime(2026, 12, 10, 12, tzinfo=UTC)
ADMINISTRATOR = account_acts.administrator("the-administrator")
TABLES = ("users", "personal_access_tokens", "password_links", "account_acts")


async def _person(installation, name="ana"):
    return str((await installation.provider.create_user(f"{name}@example.com", PASSWORD)).id)


async def _change(installation, account_id, **values):
    async with installation.sf() as session, session.begin():
        await session.execute(sa.update(UserRow).where(UserRow.id == account_id).values(**values))


async def _make(installation, account_id, *, now=None, today=None, **values):
    now = now or datetime.now(UTC)
    async with installation.sf() as session:
        made = await password_links.make(session, account_id, **{"kind": "new", "actor": ADMINISTRATOR, "today": today or now.date(), "now": now, **values})
        await session.commit()
    return made


async def _find(installation, key, now=None):
    async with installation.sf() as session:
        return await password_links.find(session, key, now=now)


async def _end(installation, account_id, now=None):
    async with installation.sf() as session:
        ended = await password_links.end(session, account_id, actor=ADMINISTRATOR, now=now)
        await session.commit()
    return ended


async def _account(installation, account_id):
    return next(row for row in await installation.rows("users") if row["id"] == account_id)


async def _links(installation, account_id):
    async with installation.sf() as session:
        return list(await session.scalars(sa.select(PasswordLinkRow).where(PasswordLinkRow.account_id == account_id).order_by(PasswordLinkRow.made_at)))


async def _contents(installation):
    return {table: sorted(map(repr, await installation.rows(table))) for table in TABLES}


async def _acts(installation):
    return [(row["act"], row["actor_kind"], row["actor_id"], row["account_id"]) for row in sorted(await installation.rows("account_acts"), key=lambda row: str(row["at"]))]


async def _token(installation, account_id, name):
    await PersonalAccessTokenRepository(installation.sf).create(user_id=account_id, name=name, token_digest=hashlib.sha256(name.encode()).hexdigest(), scopes=[])


# -- Making one ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_link_takes_the_old_password_the_sessions_and_the_tokens(installation):
    ana, bo = await _person(installation), await _person(installation, "bo")
    await _token(installation, ana, "anas")
    await _token(installation, bo, "bos")
    await _change(installation, ana, needs_setup=True)
    async with installation.browser() as browser:
        assert (await sign_in(browser, "ana@example.com")).status_code == 200
        version = (await _account(installation, ana))["token_version"]
        made = await _make(installation, ana)
        assert (await browser.get("/api/v1/auth/me")).status_code == 401
        assert (await sign_in(browser, "ana@example.com")).status_code == 401
    after = await _account(installation, ana)
    assert (after["password_hash"], bool(after["needs_setup"]), after["token_version"]) == (None, False, version + 1)
    assert {row["user_id"]: row["revoked_at"] is not None for row in await installation.rows("personal_access_tokens")} == {ana: True, bo: False}
    assert (await _account(installation, bo))["password_hash"] is not None
    (link,) = await _links(installation, ana)
    assert (link.kind, link.made_by_kind, link.made_by_id, link.session_version) == ("new", "administrator", "the-administrator", version + 1)
    assert (link.used_at, link.ended_at, link.told_at, link.notice_due) == (None, None, None, False)
    assert await _acts(installation) == [("link_made", "administrator", "the-administrator", ana)]
    assert made.last_day == link.last_day


@pytest.mark.asyncio
async def test_the_key_is_kept_nowhere(installation, caplog):
    caplog.set_level("DEBUG")
    ana = await _person(installation)
    made = await _make(installation, ana)
    assert re.fullmatch(r"[0-9A-Za-z]{22}", made.key)
    assert (await _links(installation, ana))[0].key_hash == hashlib.sha256(made.key.encode()).hexdigest()
    assert (await _make(installation, await _person(installation, "bo"))).key != made.key
    assert await password_links.choose(installation.users, made.key, OWN)
    stored = await _contents(installation)
    for text in (repr(stored), repr(made), caplog.text):
        assert made.key not in text
        assert OWN not in text


@pytest.mark.asyncio
async def test_a_newer_link_ends_the_one_before(installation):
    ana = await _person(installation)
    first = await _make(installation, ana, now=NOON, kind="first", actor=account_acts.OPERATOR)
    second = await _make(installation, ana, now=NOON + timedelta(days=1))
    assert (first.instead_of_another, second.instead_of_another) == (False, True)
    assert await _find(installation, first.key, NOON + timedelta(days=1)) is None
    assert (await _find(installation, second.key, NOON + timedelta(days=1))).kind == "new"
    older, newer = await _links(installation, ana)
    assert (older.key_hash, older.made_by_kind, older.made_by_id) == (None, "operator", None)
    assert older.ended_at is not None and newer.ended_at is None


@pytest.mark.asyncio
async def test_one_that_ran_out_ended_on_its_own_day_when_a_newer_one_comes(installation):
    ana = await _person(installation)
    await _make(installation, ana, now=NOON)
    later = await _make(installation, ana, now=NOON + timedelta(days=30))
    assert later.instead_of_another is False
    older, _ = await _links(installation, ana)
    assert older.ended_at == older.ends_at


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["turned_off", "not_found", "company_account", "nobody"])
async def test_no_link_for_an_account_that_could_not_use_it(installation, why):
    ana = await _person(installation)
    if why == "turned_off":
        await installation.users.disable_identity(*account_acts.local_identity(ana), actor=account_acts.OPERATOR)
    elif why == "not_found":
        await _change(installation, ana, released_at=NOON)
    elif why == "company_account":
        await _change(installation, ana, oauth_provider="sso", oauth_id="sub-ana")
    before = await _contents(installation)
    with pytest.raises(password_links.LinkRefused) as refused:
        await _make(installation, str(uuid4()) if why == "nobody" else ana)
    assert refused.value.code == ("not_found" if why == "nobody" else why)
    assert await _contents(installation) == before


@pytest.mark.asyncio
async def test_the_day_comes_from_the_page_and_may_be_one_beside_the_server_s(installation):
    ana = await _person(installation)
    for days in (-1, 0, 1):
        today = NOON.date() + timedelta(days=days)
        assert (await _make(installation, ana, now=NOON, today=today)).last_day == today + timedelta(days=7)
    before = await _contents(installation)
    for days in (-2, 2):
        with pytest.raises(password_links.LinkRefused) as refused:
            await _make(installation, ana, now=NOON, today=NOON.date() + timedelta(days=days))
        assert refused.value.code == "wrong_date"
    assert await _contents(installation) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("zone", [14, -12], ids=["far east", "far west"])
async def test_it_works_to_the_end_of_the_last_day_wherever_the_person_is(installation, zone):
    """Made where the day is ``zone`` hours from UTC, and good for the whole of that day everywhere."""
    ana = await _person(installation)
    now = datetime(2026, 12, 10, 23, 30, tzinfo=UTC) if zone > 0 else datetime(2026, 12, 10, 0, 30, tzinfo=UTC)
    today = (now + timedelta(hours=zone)).date()
    assert today != now.date()
    made = await _make(installation, ana, now=now, today=today)
    midnight = datetime.combine(made.last_day + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
    over = midnight + timedelta(hours=12)
    assert await _find(installation, made.key, midnight - timedelta(hours=zone, seconds=1))
    assert await _find(installation, made.key, over - timedelta(seconds=1))
    assert await _find(installation, made.key, over) is None
    assert await _find(installation, made.key, over + timedelta(seconds=1)) is None
    assert await password_links.choose(installation.users, made.key, OWN, now=over) is None
    assert await password_links.choose(installation.users, made.key, OWN, now=over - timedelta(seconds=1))


# -- Looking and choosing -----------------------------------------------------


@pytest.mark.asyncio
async def test_looking_changes_nothing_and_shows_the_address_of_now(installation):
    ana = await _person(installation)
    made = await _make(installation, ana, kind="first")
    await _change(installation, ana, email="anna@example.com")
    before = await _contents(installation)
    for _ in range(3):
        found = await _find(installation, made.key)
        assert (found.account_id, found.kind, found.address) == (ana, "first", "anna@example.com")
    assert await _contents(installation) == before


@pytest.mark.asyncio
async def test_choosing_stores_the_password_and_signs_in_once(installation):
    ana = await _person(installation)
    await _change(installation, ana, last_sign_in_at=None)
    made = await _make(installation, ana)
    version = (await _account(installation, ana))["token_version"]
    chosen = await password_links.choose(installation.users, made.key, OWN)
    assert (chosen.account_id, chosen.token_version) == (ana, version)
    after = await _account(installation, ana)
    assert verify_password(OWN, after["password_hash"]) and after["last_sign_in_at"] is not None
    (link,) = await _links(installation, ana)
    assert link.key_hash is None and link.used_at is not None and link.ended_at is None
    assert await _acts(installation) == [("link_made", "administrator", "the-administrator", ana), ("link_used", "person", ana, ana)]
    async with installation.browser() as browser:
        assert (await sign_in(browser, "ana@example.com", OWN)).status_code == 200
    before = await _contents(installation)
    assert await password_links.choose(installation.users, made.key, "An0ther-Choice!") is None
    assert await _contents(installation) == before


DEAD = ("unknown", "used", "ended", "replaced", "expired", "turned off", "released", "joined a company account", "has a password")


async def _kill(installation, ana, key, how):
    if how == "used":
        assert await password_links.choose(installation.users, key, OWN)
    elif how == "ended":
        assert await _end(installation, ana)
    elif how == "replaced":
        await _make(installation, ana)
    elif how == "expired":
        async with installation.sf() as session, session.begin():
            await session.execute(sa.update(PasswordLinkRow).where(PasswordLinkRow.account_id == ana).values(ends_at=datetime.now(UTC) - timedelta(seconds=1)))
    elif how == "turned off":
        await installation.users.disable_identity(*account_acts.local_identity(ana), actor=account_acts.OPERATOR)
    elif how == "released":
        await _change(installation, ana, released_at=NOON)
    elif how == "joined a company account":
        await _change(installation, ana, oauth_provider="sso", oauth_id=f"sub-{ana}")
    elif how == "has a password":
        await _change(installation, ana, password_hash="set-by-somebody-else")


@pytest.mark.asyncio
async def test_a_key_that_opens_nothing_costs_nothing_and_changes_nothing(installation, monkeypatch):
    hashing = password_links.hash_password_async

    async def hashed(_password):
        raise AssertionError("a dead key costs no hashing")

    for number, how in enumerate(DEAD):
        person = await _person(installation, f"person-{number}")
        made = await _make(installation, person)
        await _kill(installation, person, made.key, how)
        key = "0" * 22 if how == "unknown" else made.key
        before = await _contents(installation)
        monkeypatch.setattr(password_links, "hash_password_async", hashed)
        assert await _find(installation, key) is None, how
        assert await password_links.choose(installation.users, key, "An0ther-Choice!") is None, how
        assert await _contents(installation) == before, how
        monkeypatch.setattr(password_links, "hash_password_async", hashing)


@pytest.mark.asyncio
async def test_what_happens_while_the_password_is_hashed_counts(installation, monkeypatch):
    hashing = password_links.hash_password_async
    for number, how in enumerate(DEAD[1:]):
        person = await _person(installation, f"person-{number}")
        made, after = await _make(installation, person), []

        async def meanwhile(password, person=person, key=made.key, how=how, after=after):
            monkeypatch.setattr(password_links, "hash_password_async", hashing)
            await asyncio.wait_for(_kill(installation, person, key, how), 20)
            after.append(await _contents(installation))
            return await hashing(password)

        monkeypatch.setattr(password_links, "hash_password_async", meanwhile)
        assert await password_links.choose(installation.users, made.key, "An0ther-Choice!") is None, how
        assert [await _contents(installation)] == after, how


@pytest.mark.asyncio
async def test_a_link_that_runs_out_while_somebody_waits_for_their_turn_is_over(installation, monkeypatch):
    ana = await _person(installation)
    made = await _make(installation, ana)

    async def hashed(_password):
        return "hash"

    monkeypatch.setattr(password_links, "hash_password_async", hashed)
    async with installation.sf() as session, session.begin():
        await session.execute(sa.update(PasswordLinkRow).values(ends_at=datetime.now(UTC) + timedelta(seconds=0.5)))
    async with installation.sf() as session:
        await installation.users.serialize_accounts(session)
        choosing = asyncio.create_task(password_links.choose(installation.users, made.key, OWN))
        await asyncio.sleep(0.2)
        assert not choosing.done()
        await asyncio.sleep(0.5)
        await session.rollback()
    assert await asyncio.wait_for(choosing, 10) is None
    assert (await _account(installation, ana))["password_hash"] is None


@pytest.mark.asyncio
async def test_a_key_that_is_no_text_at_all_is_dead_like_any_other(installation):
    for key in ("", "\ud800", "a\x00b", "0" * 5000):
        assert await _find(installation, key) is None
        assert await password_links.choose(installation.users, key, OWN) is None


def test_all_of_a_key_comes_from_the_system_s_own_randomness(monkeypatch):
    """At least 128 bits, and every one of them changes the key."""
    asked, state = [], {}

    def drawn(size):
        asked.append(size)
        return state["value"].to_bytes(size, "big")

    monkeypatch.setattr(password_links.secrets, "token_bytes", drawn)
    state["value"] = 0
    keys = {password_links.new_key()}
    for bit in range(8 * asked[0]):
        state["value"] = 1 << bit
        keys.add(password_links.new_key())
    assert set(asked) == {asked[0]} and asked[0] >= 16
    assert len(keys) == 8 * asked[0] + 1
    assert {len(key) for key in keys} == {22}


@pytest.mark.asyncio
async def test_a_made_link_has_such_a_key(installation, monkeypatch):
    monkeypatch.setattr(password_links, "new_key", lambda: "the-key-that-was-drawn")
    assert (await _make(installation, await _person(installation))).key == "the-key-that-was-drawn"


@pytest.mark.asyncio
async def test_a_used_link_makes_the_other_recent_ones_news_again(installation):
    ana, bo = await _person(installation), await _person(installation, "bo")
    now = datetime.now(UTC)
    for days, account in ((100, ana), (80, ana), (5, bo), (3, ana)):
        made = await _make(installation, account, now=now - timedelta(days=days))
        assert await password_links.choose(installation.users, made.key, OWN, now=now - timedelta(days=days))
    async with installation.sf() as session, session.begin():
        await session.execute(sa.update(PasswordLinkRow).values(notice_due=False, told_at=now))
    await _make(installation, ana, now=now - timedelta(days=2))
    made = await _make(installation, ana, now=now)
    assert await password_links.choose(installation.users, made.key, OWN, now=now)
    old, recent, last, ended, this = await _links(installation, ana)
    assert [row.notice_due for row in (old, recent, last, ended, this)] == [False, True, True, False, False]
    assert [row.notice_due for row in await _links(installation, bo)] == [False]


# -- Ending one ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_ending_closes_what_is_open_and_says_whether_there_was_something(installation):
    ana = await _person(installation)
    assert await _end(installation, ana) is False
    made = await _make(installation, ana)
    assert await _end(installation, ana) is True
    assert await _find(installation, made.key) is None
    assert (await _acts(installation))[1:] == [("link_ended", "administrator", "the-administrator", ana)]
    before = await _contents(installation)
    assert await _end(installation, ana) is False
    assert await _contents(installation) == before


@pytest.mark.asyncio
async def test_ending_one_that_ran_out_is_no_act(installation):
    ana = await _person(installation)
    await _make(installation, ana, now=NOON)
    assert await _end(installation, ana, NOON + timedelta(days=30)) is False
    (link,) = await _links(installation, ana)
    assert link.key_hash is None and link.ended_at == link.ends_at
    assert [act for act, *_ in await _acts(installation)] == ["link_made"]


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["turned off and on", "password reset"])
async def test_what_closes_the_account_s_door_ends_the_link_for_good(installation, how):
    ana = await _person(installation)
    made = await _make(installation, ana)
    if how == "password reset":
        assert await installation.users.replace_password(ana, "x", needs_setup=True)
    else:
        identity = account_acts.local_identity(ana)
        assert await installation.users.disable_identity(*identity, actor=ADMINISTRATOR)
        assert await installation.users.enable_identity(*identity, actor=ADMINISTRATOR)
    assert await _find(installation, made.key) is None
    assert await password_links.choose(installation.users, made.key, OWN) is None
    link, *reset = await _links(installation, ana)
    assert link.key_hash is None and link.ended_at is not None and len(reset) == (how == "password reset")
    who = ("operator", None) if how == "password reset" else ("administrator", "the-administrator")
    assert [act[1:3] for act in await _acts(installation) if act[0] == "link_ended"] == [who]
    assert (await _make(installation, ana)).instead_of_another is False


@pytest.mark.asyncio
async def test_a_failure_while_the_link_is_ended_leaves_the_account_on(installation):
    ana = await _person(installation)
    made = await _make(installation, ana)
    before = await _contents(installation)
    with installation.failing("UPDATE password_links") as met, pytest.raises(OperationalError):
        await installation.users.disable_identity(*account_acts.local_identity(ana), actor=ADMINISTRATOR)
    assert met and await _contents(installation) == before and await _find(installation, made.key)


# -- All or nothing -----------------------------------------------------------


@pytest.mark.asyncio
async def test_a_failure_at_any_write_leaves_the_link_before_as_it_was(installation):
    ana = await _person(installation)
    await _token(installation, ana, "anas")
    earlier = await _make(installation, ana)
    before = await _contents(installation)
    for write in ("UPDATE users", "UPDATE personal_access_tokens", "UPDATE password_links", "INSERT INTO password_links", "INSERT INTO account_acts"):
        with installation.failing(write) as met, pytest.raises(OperationalError):
            await _make(installation, ana)
        assert met and await _contents(installation) == before, write
    assert await _find(installation, earlier.key)


@pytest.mark.asyncio
async def test_a_failure_at_any_write_stores_no_password_and_uses_nothing_up(installation):
    ana = await _person(installation)
    made = await _make(installation, ana)
    before = await _contents(installation)
    for write in ("UPDATE users", "UPDATE password_links SET key_hash", "UPDATE password_links SET notice_due", "INSERT INTO account_acts"):
        with installation.failing(write) as met, pytest.raises(OperationalError):
            await password_links.choose(installation.users, made.key, OWN)
        assert met and await _contents(installation) == before, write
    assert await password_links.choose(installation.users, made.key, OWN)


# -- At the same moment -------------------------------------------------------

WORKER = """
import asyncio, json, sys
from datetime import UTC, datetime
from app.gateway.auth import account_acts, password_links
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from deerflow.persistence.engine import close_engine, get_session_factory, init_engine

async def hashed(password):
    await asyncio.sleep(0)
    return "hash-of-" + password

async def main():
    options = json.loads(sys.argv[1])
    await init_engine(options.pop("backend"), **options)
    password_links.hash_password_async = hashed
    users = SQLiteUserRepository(get_session_factory())
    # Who is right is asked here, not how long somebody waits at the door.
    users._impatient_session = users._sf

    async def do(what, value):
        if what == "use":
            return (await password_links.choose(users, value, "x")) is not None
        async with users._sf() as session:
            made = await password_links.make(session, value, kind="new", actor=account_acts.OPERATOR, today=datetime.now(UTC).date())
            await session.commit()
            return made.key

    loop = asyncio.get_running_loop()
    print("ready", flush=True)
    while line := (await loop.run_in_executor(None, sys.stdin.readline)).strip():
        print(json.dumps(await asyncio.gather(*(do(*order) for order in json.loads(line)))), flush=True)
    await close_engine()

asyncio.run(main())
"""


@pytest.mark.asyncio
async def test_two_processes_make_and_use_fifty_times_and_one_link_is_open_at_most(installation, database_options):
    ana = await _person(installation)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(str(BACKEND / part) for part in (".", "packages/harness", "packages/extension-api"))}
    processes = [subprocess.Popen([sys.executable, "-c", WORKER, json.dumps(database_options)], cwd=BACKEND, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) for _ in range(2)]
    used = 0
    try:
        for process in processes:
            assert await asyncio.to_thread(process.stdout.readline) == "ready\n"
        for round_ in range(50):
            key = (await _make(installation, ana)).key
            use, make = ["use", key], ["make", ana]
            orders = ([[use, use], [use, use]], [[use, make], [make, use]], [[make, make], [use, make]])[round_ % 3]
            for process, order in zip(processes, orders, strict=True):
                process.stdin.write(json.dumps(order) + "\n")
            for process in processes:
                process.stdin.flush()
            answers = [answer for process in processes for answer in json.loads(await asyncio.to_thread(process.stdout.readline))]
            wins, keys = answers.count(True), [answer for answer in answers if isinstance(answer, str)]
            assert wins == 1 if not keys else wins <= 1, (round_, answers)
            used += wins
            links = await _links(installation, ana)
            assert sum(link.used_at is not None for link in links) == used
            assert all((link.key_hash is None) == bool(link.used_at or link.ended_at) and not (link.used_at and link.ended_at) for link in links)
            assert sum(link.key_hash is not None for link in links) == bool(keys)
            assert [bool(await _find(installation, key)) for key in keys].count(True) == bool(keys)
            assert ((await _account(installation, ana))["password_hash"] is None) == bool(keys)
    finally:
        for process in processes:
            process.kill()
            process.communicate()


# -- The person's own copy ----------------------------------------------------


@pytest.mark.asyncio
async def test_the_person_s_download_names_their_links_without_the_hash(installation):
    ana, bo = await _person(installation), await _person(installation, "bo")
    assert await account_export.password_links_export_document(ana) is None
    made = await _make(installation, ana, now=NOON)
    await _make(installation, bo)
    (row,) = await account_export.password_links_export_document(ana)
    assert (row["account_id"], row["kind"], row["last_day"], row["made_at"]) == (ana, "new", "2026-12-17", NOON.isoformat())
    assert "key_hash" not in row
    assert hashlib.sha256(made.key.encode()).hexdigest() not in json.dumps(row)
    assert set(row) == {column.name for column in PasswordLinkRow.__table__.c} - {"key_hash"}


def test_the_last_day_is_a_day_without_a_time():
    assert password_links.last_day_and_end(date(2026, 12, 31)) == (date(2027, 1, 7), datetime(2027, 1, 8, 12, tzinfo=UTC))
