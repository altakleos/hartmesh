"""Who an address belongs to, how a name is kept, and one's own password asked for once more."""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException, Request
from support.account_installation import ISSUER, PASSWORD, set_up, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_login_throttle import _FakeRedis

from app.gateway.auth import login_throttle, own_password
from app.gateway.auth.login_throttle import LoginThrottleUnavailable, MemoryLoginThrottleStore, RedisLoginThrottleStore
from app.gateway.auth.models import User
from app.gateway.auth.oidc import OIDCIdentity
from app.gateway.auth.own_password import confirm_own_password
from app.gateway.auth.password import hash_password
from app.gateway.auth.user_provisioning import get_or_provision_oidc_user
from app.gateway.routers import auth as auth_routes
from deerflow.config.auth_config import OIDCProviderConfig
from deerflow.persistence.user.directory import clean_display_name

ANA = "ana@example.com"


async def _company_sign_in(installation, *, email=ANA, subject="sub-ana", name="Ana"):
    config = OIDCProviderConfig(display_name="Company", issuer=ISSUER, client_id="one", client_secret="FAKE-CREDENTIAL-SENTINEL-NOT-A-KEY")
    identity = OIDCIdentity(provider="sso", subject=subject, email=email, email_verified=True, name=name, claims={})
    return (await get_or_provision_oidc_user("sso", config, identity, installation.provider))["user"]


# ── Whose address it is ───────────────────────────────────────────────────

HOLDERS = {
    "a password": ({"password_hash": "$dfv2$x"}, None),
    "neither a password nor an identity": ({}, None),
    "an identity": ({"oauth_provider": "sso", "oauth_id": "sub-other", "oauth_issuer": ISSUER}, "sso_email_taken"),
    "an identity and a password": ({"oauth_provider": "sso", "oauth_id": "sub-other", "oauth_issuer": ISSUER, "password_hash": "$dfv2$x"}, "sso_email_taken"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("moment", ["before", "at the same moment"])
@pytest.mark.parametrize("holder", HOLDERS)
async def test_the_refusal_follows_the_holders_identity(installation, monkeypatch, holder, moment):
    fields, code = HOLDERS[holder]

    async def take():
        await installation.users.create_user(User(email=ANA, **fields))

    if moment == "before":
        await take()
    else:
        create = installation.provider.create_oauth_user

        async def taken_first(**values):
            await take()
            return await create(**values)

        monkeypatch.setattr(installation.provider, "create_oauth_user", taken_first)

    with pytest.raises(HTTPException) as refused:
        await _company_sign_in(installation)
    assert (refused.value.status_code, getattr(refused.value, "redirect_code", None)) == (409, code)
    assert ("belongs to another person" in refused.value.detail) == (code is not None)
    assert len(await installation.rows("users")) == 1


# ── The operator's reset ──────────────────────────────────────────────────


@pytest.fixture
def reset(installation, monkeypatch, capsys):
    """Runs the command; says how it ended, what it printed and whose credentials it wrote."""
    from app.gateway.auth import reset_admin
    from deerflow import config
    from deerflow.persistence import engine

    monkeypatch.setattr(config, "get_app_config", lambda: SimpleNamespace(auth=SimpleNamespace(local=SimpleNamespace(enabled=True)), database=None))
    monkeypatch.setattr(engine, "init_engine_from_config", AsyncMock())
    monkeypatch.setattr(engine, "close_engine", AsyncMock())
    written = []
    monkeypatch.setattr(reset_admin, "write_initial_credentials", lambda email, *_args, **_kwargs: written.append(email) or "credentials.txt")

    async def run(email=None):
        written.clear()
        code = await reset_admin._run(email)
        said = capsys.readouterr()
        return code, said.out, said.err, list(written)

    return run


BESIDE = "a password of its own beside the company sign-in"


async def _administrator(installation, name, *, company=False, **fields):
    """Made in this order, so the first one is the oldest."""
    if company:
        fields = {"oauth_provider": "sso", "oauth_id": f"sub-{name}", "oauth_issuer": ISSUER, **fields}
    else:
        fields = {"password_hash": "$dfv2$x", **fields}
    return await installation.users.create_user(User(**{"email": f"{name}@example.com", "system_role": "admin", **fields}))


async def _turn_off(installation, name):
    from app.gateway.auth.accounts import AccountsCommand

    command = AccountsCommand(installation.users, tokens=None, schedules=None, wait_seconds=0)
    assert (await command.run("disable", email=f"{name}@example.com", allow_no_administrator=True))["returncode"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("password", [None, "$dfv2$from-before"])
@pytest.mark.parametrize("other_is_company", [False, True])
async def test_a_company_account_gets_no_password_while_an_administrator_with_one_can_sign_in(installation, reset, password, other_is_company):
    await _administrator(installation, "ana", company=True, password_hash=password)
    await _administrator(installation, "toni", company=other_is_company, password_hash="$dfv2$x")
    before = await installation.rows("users")
    code, out, err, written = await reset("Ana@Example.com")
    assert (code, out, written) == (1, "", [])
    assert "company account" in err and "--email toni@example.com" in err
    assert await installation.rows("users") == before


OTHERS = {
    "nobody": None,
    "one who is off": {},
    "one who has not finished the set-up": {"needs_setup": True},
    "one without a password": {"password_hash": None},
    "one of the company without a password": {"company": True},
    "somebody who is no administrator": {"system_role": "user"},
}


@pytest.mark.asyncio
@pytest.mark.parametrize("other", OTHERS)
async def test_a_company_account_gets_a_password_when_nobody_else_can_use_one(installation, reset, other):
    ana = await _administrator(installation, "ana", company=True, password_hash="$dfv2$from-before")
    if OTHERS[other] is not None:
        await _administrator(installation, "toni", **OTHERS[other])
    if other == "one who is off":
        await _turn_off(installation, "toni")
    code, out, err, written = await reset("ana@example.com")
    assert (code, err, written) == (0, "", [ANA])
    assert BESIDE in out
    after = await installation.users.get_user_by_email(ANA)
    assert after.password_hash != ana.password_hash and after.needs_setup and after.oauth_id == "sub-ana"


@pytest.mark.asyncio
async def test_an_account_with_a_password_is_reset_as_ever(installation, reset):
    await _administrator(installation, "ana", company=True)
    await _administrator(installation, "toni")
    await _administrator(installation, "bo", system_role="user")
    for name in ("bo", "toni"):
        code, out, err, written = await reset(f"{name}@example.com")
        assert (code, err, written) == (0, "", [f"{name}@example.com"]) and BESIDE not in out


@pytest.mark.asyncio
async def test_without_an_address_an_administrator_with_a_password_goes_first(installation, reset):
    await _administrator(installation, "ana", company=True)
    await _administrator(installation, "bo", company=True, password_hash="$dfv2$x")
    await _administrator(installation, "toni")
    await _administrator(installation, "kim")
    assert (await installation.users.first_administrator()).email == ANA, "who else asks for the first one gets the oldest, as before"
    for expected, beside in (("toni", False), ("kim", False), ("bo", True), ("ana", True)):
        code, out, err, written = await reset()
        assert (code, err, written) == (0, "", [f"{expected}@example.com"])
        assert (BESIDE in out) is beside
        await _turn_off(installation, expected)


@pytest.mark.asyncio
@pytest.mark.parametrize("providers", [{}, {"another": ISSUER}, {"sso": "https://another.example.com"}])
@pytest.mark.parametrize(("email", "beside_a_password"), [(None, False), (ANA, False), (ANA, True)])
async def test_administrators_left_over_from_the_company_sign_in_still_get_in(installation, reset, monkeypatch, providers, email, beside_a_password):
    """The deployment changed to local passwords, or to another provider; theirs is no way in any more."""
    from app.gateway.auth import account_rules

    monkeypatch.setattr(account_rules, "sign_in_ways", lambda: account_rules.SignInWays(passwords=True, providers=providers))
    await _administrator(installation, "ana", company=True)
    await _administrator(installation, "bo", company=True)
    if beside_a_password:
        await _administrator(installation, "toni")
    code, out, err, written = await reset(email)
    assert (code, err, written) == (0, "", [ANA])
    assert BESIDE not in out, "there is no company sign-in for this account"
    async with installation.browser() as browser:
        await installation.write("UPDATE users SET password_hash = :hash WHERE email = :email", hash=hash_password(PASSWORD), email=ANA)
        answer = await sign_in(browser, ANA)
        assert (answer.status_code, answer.json()["needs_setup"]) == (200, True)
        headers = {"X-CSRF-Token": browser.cookies["csrf_token"]}
        answer = await browser.post("/api/v1/auth/change-password", headers=headers, json={"current_password": PASSWORD, "new_password": "An0ther!Pass77", "new_email": ANA})
        assert answer.status_code == 200
        me = await browser.get("/api/v1/auth/me")
        assert (me.status_code, me.json()["system_role"]) == (200, "admin")


# ── Names ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("Ana Lima", "Ana Lima"),
        ("  Ana Lima ", "Ana Lima"),
        ("Ana  Lima", "Ana  Lima"),
        ("Zoë Müller-李", "Zoë Müller-李"),
        ("a" * 200, "a" * 200),
        ("a" * 201, "a" * 200),
        ("a" * 199 + " b", "a" * 199),
        (" " * 5 + "a" * 200, "a" * 200),
        ("A\x00na", "Ana"),
        ("Ana\tLima\nSouza", "Ana Lima Souza"),
        ("An\x07a\x7f \x9bLima", "Ana Lima"),
        ("Ana\ud83d", "Ana"),
        ("Ana \U0001f600", "Ana \U0001f600"),
        ("Ana \U0001f469\u200d\U0001f4bb", "Ana \U0001f469\u200d\U0001f4bb"),
        ("\u200f\u05e7\u05d9\u05d9\u05e1\u05d9 (Casey)\u200e", "\u200f\u05e7\u05d9\u05d9\u05e1\u05d9 (Casey)\u200e"),
        ("\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645", "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645"),
        ("\u0915\u094d\u200d\u0937", "\u0915\u094d\u200d\u0937"),
        ("\u2067\u05e7\u05d9\u05d9\u05e1\u05d9\u2069 Lima", "\u05e7\u05d9\u05d9\u05e1\u05d9 Lima"),
        *((f"Ana{mark} Lima", "Ana Lima") for mark in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"),
        ("Ana\u2028Lima\u2029", "Ana Lima"),
        ("\u202e" * 200 + "Ana", "Ana"),
        ("\u200b" * 200 + "Ana", None),
        ("\u200b", None),
        ("\u3164", None),
        ("\u115f\u1160\uffa0", None),
        ("\u2800 \u2800", None),
        ("\u200d\u200c\u200e\u200f\ufeff\u00ad\u2060", None),
        ("\u0301\ufe0f", None),
        ("\U000e0041\U000e0101\u2065", None),
        ("\u3164A", "\u3164A"),
        ("\U0001f600", "\U0001f600"),
        ("\u674e", "\u674e"),
        ("7", "7"),
        ("\x00\ud800 \t", None),
        (" \u00a0\u3000", None),
        ("", None),
        (None, None),
        (["Ana"], None),
    ],
)
def test_a_name_is_cleaned(given, kept):
    assert clean_display_name(given) == kept


@pytest.mark.asyncio
async def test_a_name_from_the_company_account_can_be_stored(installation):
    user = await _company_sign_in(installation, name=" A\x00n\x1ba\ud83d\r\nLima" + "a" * 300)
    (row,) = await installation.rows("users")
    assert row["display_name"] == ("Ana  Lima" + "a" * 300)[:200] == user.display_name
    assert row["display_name_search"].startswith("ana lima")
    await _company_sign_in(installation, name="\x00 \ud800")
    assert (await installation.rows("users"))[0]["display_name"] is None


# ── One's own password ────────────────────────────────────────────────────


def _request(address="203.0.113.7"):
    app = SimpleNamespace(state=SimpleNamespace())
    return Request({"type": "http", "method": "POST", "path": "/", "headers": [], "client": (address, 1), "app": app})


@pytest.fixture(params=["memory", "redis"])
def limits(request, monkeypatch):
    """The counters of one test, three tries for an account and eight for a source."""
    store = MemoryLoginThrottleStore() if request.param == "memory" else RedisLoginThrottleStore("redis://unused", key_prefix="t", client=_FakeRedis())
    policy = SimpleNamespace(account_max_attempts=3, account_lockout_seconds=300, source_window_seconds=900, source_max_distinct_accounts=50, source_max_failures=8, source_lockout_seconds=900)
    monkeypatch.setattr(auth_routes, "_resolve_throttle", AsyncMock(return_value=(policy, store)))
    monkeypatch.setattr(own_password, "sign_on_only", lambda: False)
    return SimpleNamespace(store=store, policy=policy)


@pytest.fixture
def ana():
    return User(email="Ana@example.com", password_hash=hash_password(PASSWORD))


async def _refusal(user, password, request=None):
    with pytest.raises(HTTPException) as refused:
        await confirm_own_password(request or _request(), user, password)
    return refused.value.status_code, refused.value.detail["code"]


@pytest.mark.asyncio
async def test_the_right_password_hands_on_what_was_verified_and_starts_the_count_anew(limits, ana):
    assert await _refusal(ana, "wrong") == await _refusal(ana, "wrong") == (403, "own_password_wrong")
    assert await confirm_own_password(_request(), ana, PASSWORD) == ana.password_hash
    assert await _refusal(ana, "wrong") == await _refusal(ana, "wrong") == (403, "own_password_wrong")
    assert await confirm_own_password(_request(), ana, PASSWORD) == ana.password_hash


@pytest.mark.asyncio
async def test_too_many_tries_are_refused_unread(limits, ana, monkeypatch):
    for _ in range(3):
        assert await _refusal(ana, "wrong") == (403, "own_password_wrong")
    read = AsyncMock()
    monkeypatch.setattr(own_password, "verify_password_async", read)
    assert await _refusal(ana, PASSWORD, _request("198.51.100.9")) == (429, "too_many_tries")
    read.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_tries_are_those_of_one_account_whatever_its_address(limits, ana):
    for _ in range(3):
        await _refusal(ana, "wrong")
    ana.email = "ana.lima@example.com"
    assert await _refusal(ana, PASSWORD) == (429, "too_many_tries")
    toni = User(email="Ana@example.com", password_hash=ana.password_hash)
    assert await confirm_own_password(_request(), toni, PASSWORD) == toni.password_hash


@pytest.mark.asyncio
async def test_after_the_lock_the_right_password_is_taken_again(limits, ana, monkeypatch):
    for _ in range(3):
        await _refusal(ana, "wrong")
    now = login_throttle.time.time()
    monkeypatch.setattr(login_throttle, "time", SimpleNamespace(time=lambda: now + 299))
    assert await _refusal(ana, PASSWORD) == (429, "too_many_tries")
    monkeypatch.setattr(login_throttle, "time", SimpleNamespace(time=lambda: now + 301))
    assert await confirm_own_password(_request(), ana, PASSWORD) == ana.password_hash


@pytest.mark.asyncio
@pytest.mark.parametrize("password", [None, "", "half a letter \ud83d"])
async def test_what_can_be_no_password_is_a_wrong_one(limits, ana, password):
    assert await _refusal(ana, password) == (403, "own_password_wrong")


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["a company account", "sign-on only"])
async def test_nobody_is_asked_for_a_password_they_cannot_use(limits, ana, monkeypatch, why):
    if why == "sign-on only":
        monkeypatch.setattr(own_password, "sign_on_only", lambda: True)
    else:
        ana.password_hash = None
    auth_routes._resolve_throttle.side_effect = AssertionError("nothing is counted")
    assert await confirm_own_password(_request(), ana, None) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["own_locked", "record_own_failure"])
async def test_without_the_counter_nothing_is_confirmed(limits, ana, monkeypatch, method):
    monkeypatch.setattr(limits.store, method, AsyncMock(side_effect=LoginThrottleUnavailable()))
    assert await _refusal(ana, PASSWORD if "locked" in method else "wrong") == (503, "busy")


@pytest.mark.asyncio
async def test_a_right_password_counts_although_the_counter_cannot_be_cleared(limits, ana, monkeypatch):
    monkeypatch.setattr(limits.store, "clear_own", AsyncMock(side_effect=LoginThrottleUnavailable()))
    assert await confirm_own_password(_request(), ana, PASSWORD) == ana.password_hash


@pytest.mark.asyncio
async def test_neither_the_answer_nor_the_log_repeats_the_password(limits, ana, caplog):
    with caplog.at_level(logging.DEBUG):
        for _ in range(4):
            with pytest.raises(HTTPException) as refused:
                await confirm_own_password(_request(), ana, "Not-Mine-7731")
            assert "Not-Mine-7731" not in str(refused.value.detail)
    assert "locked after 3 failed attempts" in caplog.text and "Not-Mine-7731" not in caplog.text


@pytest.mark.asyncio
async def test_asking_for_the_password_holds_up_no_other_change(installation, limits, monkeypatch):
    """The accounts' lock is free while the password is checked."""
    async with installation.browser() as browser:
        assert (await set_up(browser)).status_code == 201
    owner = await installation.users.get_user_by_email("owner@example.com")
    whole, free = own_password.verify_password_async, []

    async def meanwhile(*args):
        async with installation.sf() as session, session.begin():
            await asyncio.wait_for(installation.users.serialize_accounts(session), 5)
        free.append(True)
        return await whole(*args)

    monkeypatch.setattr(own_password, "verify_password_async", meanwhile)
    assert await confirm_own_password(_request(), owner, PASSWORD) == owner.password_hash
    assert free == [True]


# ── A stranger's tries and one's own ──────────────────────────────────────

OWNER = "owner@example.com"


async def _change(browser, current, new="An0ther!Pass77"):
    headers = {"X-CSRF-Token": browser.cookies["csrf_token"]}
    return await browser.post("/api/v1/auth/change-password", headers=headers, json={"current_password": current, "new_password": new})


@pytest.mark.asyncio
async def test_no_failed_sign_in_keeps_the_owner_from_changing_the_password(installation, limits, counter):
    async with installation.browser() as browser, installation.browser() as stranger:
        assert (await set_up(browser)).status_code == 201
        owner = await installation.users.get_user_by_email(OWNER)
        # Whatever is sent as an address, the account's identity among it.
        for name in (OWNER, OWNER, OWNER, str(owner.id), str(owner.id), str(owner.id), f"own:{owner.id}", f"own:{owner.id}", f"own:{owner.id}"):
            assert (await sign_in(stranger, name, "wrong")).status_code in (401, 429)
        assert await limits.store.account_locked(OWNER, limits.policy)
        assert (await sign_in(stranger, OWNER)).status_code == 429, "from the same source as the owner"
        assert await confirm_own_password(_request(), owner, PASSWORD) == owner.password_hash
        assert (await _change(browser, PASSWORD)).status_code == 200


@pytest.mark.asyncio
async def test_wrong_tries_at_an_open_session_leave_the_sign_in_alone(installation, limits, counter):
    async with installation.browser() as browser, installation.browser() as another:
        assert (await set_up(browser)).status_code == 201
        owner = await installation.users.get_user_by_email(OWNER)
        for _ in range(12):
            await _refusal(owner, "wrong")
        assert await _refusal(owner, PASSWORD) == (429, "too_many_tries")
        assert await limits.store.lockouts(limits.policy) == []
        assert (await sign_in(another, OWNER)).status_code == 200


@pytest.mark.asyncio
async def test_the_right_password_clears_only_the_count_of_its_own_door(installation, limits, counter):
    async with installation.browser() as browser:
        assert (await set_up(browser)).status_code == 201
        owner = await installation.users.get_user_by_email(OWNER)
        for _ in range(2):
            assert (await sign_in(browser, OWNER, "wrong")).status_code == 401
            await _refusal(owner, "wrong")
        assert await confirm_own_password(_request(), owner, PASSWORD) == owner.password_hash
        assert (await sign_in(browser, OWNER, "wrong")).status_code == 401
        assert await limits.store.account_locked(OWNER, limits.policy), "this was the third"
        await limits.store.clear_account(OWNER)
        for _ in range(2):
            await _refusal(owner, "wrong")
        assert (await sign_in(browser, OWNER)).status_code == 200
        await _refusal(owner, "wrong")
        assert await _refusal(owner, PASSWORD) == (429, "too_many_tries")


# ── Tries at the same moment, and the page that changes a password ────────


@pytest.fixture
def counter(limits, monkeypatch):
    """Counts how many passwords are really read, on either way in."""
    from app.gateway.auth import local_provider

    read = []

    async def verify(plain, _hashed):
        read.append(plain)
        await asyncio.sleep(0.01)
        return plain == PASSWORD

    monkeypatch.setattr(own_password, "verify_password_async", verify)
    monkeypatch.setattr(local_provider, "verify_password_async", verify)
    return read


@pytest.mark.asyncio
async def test_of_many_tries_at_once_no_more_are_read_than_the_limit_allows(limits, ana, counter):
    refused = await asyncio.gather(*(_refusal(ana, "wrong", _request(f"198.51.100.{number}")) for number in range(30)))
    assert len(counter) == 3
    assert sorted(refused) == [(403, "own_password_wrong")] * 3 + [(429, "too_many_tries")] * 27


@pytest.mark.asyncio
async def test_the_right_password_locks_nobody_out_however_often_it_comes_at_once(limits, ana, counter):
    for _ in range(2):
        await _refusal(ana, "wrong")
    answers = await asyncio.gather(*(confirm_own_password(_request(), ana, PASSWORD) for _ in range(10)))
    assert answers == [ana.password_hash] * 10
    assert not await limits.store.own_locked(str(ana.id), limits.policy)


@pytest.fixture
def hung(monkeypatch):
    """The first check of a password never ends; the later ones do."""
    from app.gateway.auth import local_provider

    monkeypatch.setattr(login_throttle, "TURN_WAIT_SECONDS", 0.2)
    first = SimpleNamespace(started=asyncio.Event(), end=asyncio.Event())

    async def verify(plain, _hashed):
        if not first.started.is_set():
            first.started.set()
            await first.end.wait()
        return plain == PASSWORD

    monkeypatch.setattr(own_password, "verify_password_async", verify)
    monkeypatch.setattr(local_provider, "verify_password_async", verify)
    return first


@pytest.mark.asyncio
async def test_behind_a_check_that_hangs_nobody_waits_long_and_nothing_is_counted(limits, ana, hung):
    hanging = asyncio.create_task(confirm_own_password(_request(), ana, PASSWORD))
    await hung.started.wait()
    async with asyncio.timeout(5):
        assert await asyncio.gather(*(_refusal(ana, "wrong") for _ in range(5))) == [(503, "busy")] * 5
    hung.end.set()
    assert await hanging == ana.password_hash
    for _ in range(2):
        assert await _refusal(ana, "wrong") == (403, "own_password_wrong")
    assert await confirm_own_password(_request(), ana, PASSWORD) == ana.password_hash


@pytest.mark.asyncio
async def test_a_sign_in_that_hangs_holds_up_neither_the_next_for_long_nor_the_owner(installation, limits, hung):
    async with installation.browser() as browser:
        assert (await set_up(browser)).status_code == 201
        owner = await installation.users.get_user_by_email(OWNER)
        hanging = asyncio.create_task(sign_in(browser, OWNER))
        await hung.started.wait()
        async with asyncio.timeout(5):
            answers = await asyncio.gather(*(sign_in(browser, OWNER, "wrong") for _ in range(5)))
            assert [answer.status_code for answer in answers] == [503] * 5
            assert await confirm_own_password(_request(), owner, PASSWORD) == owner.password_hash
        hung.end.set()
        assert (await hanging).status_code == 200
        assert not await limits.store.account_locked(OWNER, limits.policy)


@pytest.mark.asyncio
async def test_a_try_that_is_given_up_leaves_the_next_one_its_turn(limits, ana, monkeypatch):
    started = asyncio.Event()

    async def never(*_args):
        started.set()
        await asyncio.Event().wait()

    whole = own_password.verify_password_async
    monkeypatch.setattr(own_password, "verify_password_async", never)
    given_up = asyncio.create_task(confirm_own_password(_request(), ana, PASSWORD))
    await started.wait()
    monkeypatch.setattr(own_password, "verify_password_async", whole)
    given_up.cancel()
    assert await asyncio.wait_for(confirm_own_password(_request(), ana, PASSWORD), 10) == ana.password_hash


@pytest.mark.asyncio
async def test_the_sign_in_reads_no_more_at_once_either(installation, limits, counter):
    async with installation.browser() as browser:
        assert (await set_up(browser)).status_code == 201
        answers = await asyncio.gather(*(sign_in(browser, "owner@example.com") for _ in range(6)))
        assert [answer.status_code for answer in answers] == [200] * 6
        counter.clear()
        limits.policy.source_max_failures = 100
        answers = await asyncio.gather(*(sign_in(browser, "owner@example.com", "wrong") for _ in range(12)))
        assert [answer.status_code for answer in answers] == [401] * 12
        assert counter == ["wrong"] * 3


@pytest.mark.asyncio
async def test_no_password_changes_when_only_the_company_account_signs_in_from_now_on(installation, limits, counter, monkeypatch):
    """The page still asks while passwords are on, and they are off when the password would be checked."""
    async with installation.browser() as browser:
        assert (await set_up(browser)).status_code == 201
        before = await installation.rows("users")
        monkeypatch.setattr(own_password, "sign_on_only", lambda: True)
        for current in (PASSWORD, "wrong"):
            answer = await _change(browser, current)
            assert (answer.status_code, answer.json()["detail"]["code"]) == (401, "sign_on_required")
        assert counter == [] and await installation.rows("users") == before


@pytest.mark.asyncio
async def test_changing_the_password_counts_the_tries(installation, limits, counter):
    async with installation.browser() as browser:
        assert (await set_up(browser)).status_code == 201
        released = {"code": "invalid_credentials", "message": "Current password is incorrect"}
        for _ in range(2):
            answer = await _change(browser, "wrong")
            assert (answer.status_code, answer.json()["detail"]) == (400, released)
        answer = await _change(browser, PASSWORD)
        assert (answer.status_code, answer.json()) == (200, {"message": "Password changed successfully"})
        for _ in range(3):
            answer = await _change(browser, "wrong")
            assert (answer.status_code, answer.json()["detail"]) == (400, released)
        counter.clear()
        before = await installation.rows("users")
        answer = await _change(browser, PASSWORD)
        assert (answer.status_code, answer.json()["detail"]["code"]) == (429, "too_many_tries")
        assert counter == [] and await installation.rows("users") == before
        assert (await browser.get("/api/v1/auth/me")).status_code == 200, "this session stays"
