"""The database can't take the time of a sign-in: who gets in all the same, and how long they wait for it."""

import logging
import sqlite3
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from support.account_installation import ISSUER, PASSWORD, set_up, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway.auth import user_provisioning
from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.oidc import OIDCIdentity
from app.gateway.auth.oidc_state import OIDCStatePayload
from app.gateway.auth.user_provisioning import get_or_provision_oidc_user
from app.gateway.routers import auth
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER, OIDCAuthConfig, OIDCProviderConfig

pytestmark = pytest.mark.asyncio
EMAIL = "ana@example.com"
STAMP = ("UPDATE users", "last_sign_in_at")
TRY_AGAIN = "Login is temporarily unavailable. Try again shortly."


@asynccontextmanager
async def _obstacle(installation, kind, *refused, whole_table=False):
    """Another writer holds what the sign-in wants to write, or the database takes no writes at all."""
    if kind == "refuses writes":
        with installation.failing(*(refused or STAMP)) as met:
            yield
        assert met
    elif installation.engine.dialect.name == "sqlite":
        other = sqlite3.connect(installation.engine.url.database, isolation_level=None)
        try:
            other.execute("BEGIN IMMEDIATE")
            yield
        finally:
            other.close()
    else:
        async with installation.engine.connect() as other:
            await other.execute(sa.text("LOCK TABLE users IN SHARE MODE" if whole_table else "SELECT id FROM users FOR UPDATE"))
            yield
            await other.rollback()


async def _account(installation, kind, door):
    if door == "password":
        person = await installation.provider.create_user(EMAIL, PASSWORD)
    else:
        person = await installation.provider.create_oauth_user(email=EMAIL, oauth_provider="sso", oauth_id="sub-ana", oauth_issuer=ISSUER)
    if kind == "signed in before":
        await installation.write("UPDATE users SET last_sign_in_at = '2026-11-01 10:00:00'")
    elif kind == "from an earlier release":
        await installation.write("UPDATE users SET sign_ins_recorded = false")
    return person


def _company(monkeypatch, **claims):
    """The company's answer, in front of the Gateway's own callback route."""
    config = OIDCAuthConfig(enabled=True, providers={"sso": OIDCProviderConfig(display_name="Company", issuer=ISSUER, client_id="one", client_secret="FAKE-CREDENTIAL-SENTINEL-NOT-A-KEY", **claims.pop("config", {}))})
    identity = OIDCIdentity(provider="sso", subject="sub-ana", email=claims.pop("email", EMAIL), email_verified=True, name="Ana", claims=claims, id_token_claims=claims)

    async def options():
        return config

    async def answer(*_args, **_kwargs):
        return identity

    monkeypatch.setattr(auth, "_oidc_config", options)
    monkeypatch.setattr(auth, "_get_oidc_service", lambda: SimpleNamespace(discover=answer, authenticate_callback=answer))
    monkeypatch.setattr(auth, "get_state_cookie", lambda *_args: OIDCStatePayload(provider="sso", state="one", nonce="one", code_verifier="one", next_path="/workspace"))
    return config.providers["sso"], identity


async def _come_in(browser, door):
    since = time.monotonic()
    answer = await (sign_in(browser, EMAIL) if door == "password" else browser.get("/api/v1/auth/callback/sso?code=one&state=one"))
    return answer, time.monotonic() - since


async def _patience(installation):
    async with installation.engine.connect() as connection:
        return (await connection.exec_driver_sql("PRAGMA busy_timeout" if installation.engine.dialect.name == "sqlite" else "SHOW lock_timeout")).scalar_one()


@pytest.mark.parametrize("obstacle", ["locked", "refuses writes"])
@pytest.mark.parametrize("kind", ["signed in before", "made now, never signed in", "from an earlier release"])
@pytest.mark.parametrize("door", ["password", "company"])
async def test_who_gets_in_when_the_time_cannot_be_noted(installation, monkeypatch, caplog, door, kind, obstacle):
    caplog.set_level(logging.WARNING)
    _company(monkeypatch)
    person = await _account(installation, kind, door)
    before, patience = await installation.rows("users"), await _patience(installation)
    async with installation.browser() as browser:
        async with _obstacle(installation, obstacle):
            answer, waited = await _come_in(browser, door)
            if kind != "made now, never signed in":
                assert "access_token" in answer.cookies
                assert (await browser.get("/api/v1/auth/me")).json()["email"] == EMAIL
        print(f"{door}, {kind}, {obstacle}: {waited:.2f} s")
        assert waited < 4, "about a second, and what a busy machine adds"
        if obstacle == "locked":
            assert waited > 0.9, "it does wait for a short writer"
        if kind == "made now, never signed in":
            assert "access_token" not in answer.cookies and "was refused" in caplog.text
            if door == "password":
                assert answer.status_code == 503 and answer.json()["detail"] == TRY_AGAIN
            else:
                assert answer.headers["location"] == "/login?error=sso_failed"
        else:
            assert f"The time of a sign-in to account {person.id} was not noted" in caplog.text
        assert await installation.rows("users") == before
        assert await _patience(installation) == patience, "the connection waits as before for everybody else"
        again, _ = await _come_in(browser, door)
        assert "access_token" in again.cookies
    assert (await installation.rows("users"))[0]["last_sign_in_at"] != before[0]["last_sign_in_at"]


@pytest.mark.parametrize("obstacle", ["locked", "refuses writes"])
@pytest.mark.parametrize("door", ["register", "initialize", "company"])
async def test_a_new_account_that_cannot_be_stored_can_be_tried_again(installation, monkeypatch, door, obstacle):
    _company(monkeypatch)

    async def come(browser):
        if door == "company":
            return (await _come_in(browser, door))[0]
        if door == "initialize":
            return await set_up(browser)
        return await browser.post("/api/v1/auth/register", json={"email": EMAIL, "password": PASSWORD})

    async with installation.browser() as browser:
        async with _obstacle(installation, obstacle, "INSERT INTO users", whole_table=True):
            since = time.monotonic()
            answer = await come(browser)
            waited = time.monotonic() - since
        print(f"{door}, {obstacle}: {waited:.2f} s")
        assert waited < 4 and "access_token" not in answer.cookies
        if door == "company":
            assert answer.headers["location"] == "/login?error=sso_failed"
        else:
            assert answer.status_code == 503 and answer.json()["detail"] == TRY_AGAIN
        assert await installation.rows("users") == [] and await installation.rows("installation_facts") == []
        assert "access_token" in (await come(browser)).cookies


@pytest.mark.parametrize("door", ["password", "company"])
@pytest.mark.parametrize("meanwhile", ["turned off", "deleted"])
async def test_an_account_that_is_off_stays_out_also_without_the_record(installation, monkeypatch, door, meanwhile):
    _company(monkeypatch)
    person = await _account(installation, "signed in before", door)
    real = installation.provider.let_in_unrecorded

    async def first_the_operator(user, cause):
        if meanwhile == "turned off":
            await installation.users.disable_identity(*((LOCAL_ACCOUNT_ISSUER, str(person.id)) if door == "password" else (ISSUER, "sub-ana")), actor=OPERATOR)
        else:
            await installation.write("UPDATE users SET released_at = CURRENT_TIMESTAMP")
        return await real(user, cause)

    monkeypatch.setattr(installation.provider, "let_in_unrecorded", first_the_operator)
    async with installation.browser() as browser:
        async with _obstacle(installation, "refuses writes"):
            answer, _ = await _come_in(browser, door)
    assert "access_token" not in answer.cookies
    stored = await installation.users.get_user_by_id(str(person.id))
    assert (stored.disabled_at if meanwhile == "turned off" else stored.released_at) is not None


async def test_a_password_changed_meanwhile_wins_also_without_the_record(installation, monkeypatch):
    await _account(installation, "signed in before", "password")
    real = installation.provider.let_in_unrecorded

    async def first_another_password(user, cause):
        await installation.write("UPDATE users SET password_hash = 'another-hash', token_version = token_version + 1")
        return await real(user, cause)

    monkeypatch.setattr(installation.provider, "let_in_unrecorded", first_another_password)
    async with installation.browser() as browser:
        async with _obstacle(installation, "refuses writes"):
            answer, _ = await _come_in(browser, "password")
    assert answer.status_code == 401 and "access_token" not in answer.cookies


@pytest.mark.parametrize("change", ["gives", "takes"])
async def test_a_role_the_company_changed_is_never_higher_than_what_is_stored_and_never_kept(installation, monkeypatch, change):
    """What could not be stored does not count: a new administrator waits, a former one does not get in as one."""
    mapping = {"access_claim": "groups", "access_values": ["boss", "staff"], "access_roles": {"boss": "admin", "staff": "user"}}
    config, identity = _company(monkeypatch, groups=["boss" if change == "gives" else "staff"], email="new@example.com", config=mapping)
    await _account(installation, "signed in before", "company")
    if change == "takes":
        await installation.write("UPDATE users SET system_role = 'admin'")
        await installation.provider.create_user("second@example.com", PASSWORD, system_role="admin")
    async with _obstacle(installation, "refuses writes"):
        if change == "gives":
            person = (await get_or_provision_oidc_user("sso", config, identity, installation.provider))["user"]
            assert (person.system_role, person.email) == ("user", EMAIL), "the account as it is stored"
        else:
            with pytest.raises(user_provisioning.HTTPException) as refused:
                await get_or_provision_oidc_user("sso", config, identity, installation.provider)
            assert refused.value.status_code == 503
    after = (await get_or_provision_oidc_user("sso", config, identity, installation.provider))["user"]
    assert after.system_role == ("admin" if change == "gives" else "user") and after.email == "new@example.com"


async def test_the_last_administrator_whose_claim_was_withdrawn_gets_in_as_when_it_can_be_stored(installation, monkeypatch):
    mapping = {"access_claim": "groups", "access_values": ["boss", "staff"], "access_roles": {"boss": "admin", "staff": "user"}}
    config, identity = _company(monkeypatch, groups=["staff"], config=mapping)
    await _account(installation, "signed in before", "company")
    await installation.write("UPDATE users SET system_role = 'admin'")
    async with _obstacle(installation, "refuses writes"):
        assert (await get_or_provision_oidc_user("sso", config, identity, installation.provider))["user"].system_role == "admin"


async def test_an_old_password_hash_does_not_wait_longer(installation, monkeypatch):
    await _account(installation, "signed in before", "password")
    monkeypatch.setattr("app.gateway.auth.local_provider.needs_rehash", lambda _hash: True)
    async with installation.browser() as browser:
        async with _obstacle(installation, "locked"):
            answer, waited = await _come_in(browser, "password")
    print(f"old hash: {waited:.2f} s")
    assert "access_token" in answer.cookies and waited < 5
