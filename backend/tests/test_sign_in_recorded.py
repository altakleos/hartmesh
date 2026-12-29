"""Every door that gives a session records the sign-in first."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from support.account_installation import ISSUER, PASSWORD, set_up, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from support.account_installation import patient_doors as patient_doors

from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.local_accounts import add_local_account
from app.gateway.auth.models import User
from app.gateway.auth.oidc import OIDCIdentity
from app.gateway.auth.user_provisioning import get_or_provision_oidc_user
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER, OIDCProviderConfig

pytestmark = pytest.mark.asyncio
STAMP = ("UPDATE users", "last_sign_in_at")


async def _person(installation, email):
    return next(row for row in await installation.rows("users") if row["email"] == email)


def _just_now(value, since):
    value = value if value.tzinfo else value.replace(tzinfo=UTC)
    return since - timedelta(seconds=1) <= value <= datetime.now(UTC) + timedelta(seconds=1)


async def test_registration_and_the_first_set_up_are_sign_ins(installation):
    since = datetime.now(UTC)
    async with installation.browser() as browser:
        assert (await browser.post("/api/v1/auth/register", json={"email": "ana@example.com", "password": PASSWORD})).status_code == 201
        assert (await set_up(browser)).status_code == 201
    for email in ("ana@example.com", "owner@example.com"):
        row = await _person(installation, email)
        assert _just_now(row["last_sign_in_at"], since) and row["sign_ins_recorded"]


async def test_a_password_sign_in_is_recorded_and_changes_nothing_else(installation):
    await installation.provider.create_user("ana@example.com", PASSWORD)
    before = await _person(installation, "ana@example.com")
    assert before["last_sign_in_at"] is None and before["sign_ins_recorded"], "certain: nobody signed in to it yet"
    since = datetime.now(UTC)
    async with installation.browser() as browser:
        answer = await sign_in(browser, "ana@example.com")
        assert answer.status_code == 200 and "access_token" in answer.cookies
        assert (await browser.get("/api/v1/auth/me")).json()["email"] == "ana@example.com"
    after = await _person(installation, "ana@example.com")
    assert _just_now(after.pop("last_sign_in_at"), since)
    before.pop("last_sign_in_at")
    assert after == before, "no address of the browser, nothing about it: only the time"


async def test_an_added_person_has_not_signed_in_until_they_use_the_one_time_password(installation):
    added = await add_local_account(installation.provider, "ana@example.com", added_by=OPERATOR)
    row = await _person(installation, "ana@example.com")
    assert row["sign_ins_recorded"] and row["last_sign_in_at"] is None
    async with installation.browser() as browser:
        assert (await sign_in(browser, "ana@example.com", added.one_time_password)).json()["needs_setup"] is True
    assert (await _person(installation, "ana@example.com"))["last_sign_in_at"] is not None


@pytest.mark.parametrize("wrong", ["a password", "an address"])
async def test_a_refused_sign_in_is_no_sign_in(installation, wrong):
    await installation.provider.create_user("ana@example.com", PASSWORD)
    async with installation.browser() as browser:
        answer = await (sign_in(browser, "ana@example.com", "wrong") if wrong == "a password" else sign_in(browser, "bo@example.com"))
    assert answer.status_code == 401 and not answer.cookies.get("access_token")
    assert (await _person(installation, "ana@example.com"))["last_sign_in_at"] is None


async def test_no_session_is_given_when_the_first_sign_in_cannot_be_recorded(installation):
    await installation.provider.create_user("ana@example.com", PASSWORD)
    async with installation.browser() as browser:
        with installation.failing(*STAMP) as met:
            answer = await sign_in(browser, "ana@example.com")
        assert met and answer.status_code == 503 and "access_token" not in answer.cookies
        assert "disk" not in answer.text and "UPDATE" not in answer.text
        assert (await _person(installation, "ana@example.com"))["last_sign_in_at"] is None
        assert (await sign_in(browser, "ana@example.com")).status_code == 200, "the next try is not locked out"


@pytest.mark.parametrize("door", ["register", "initialize"])
async def test_a_new_account_and_its_sign_in_are_one_write(installation, door):
    async with installation.browser() as browser:
        with installation.failing("INSERT INTO users", "last_sign_in_at") as met:
            answer = await browser.post(f"/api/v1/auth/{door}", json={"email": "ana@example.com", "password": PASSWORD})
    assert met and answer.status_code >= 500 and "access_token" not in answer.cookies
    assert await installation.rows("users") == [] and await installation.rows("installation_facts") == []


@pytest.mark.parametrize("meanwhile", ["turned off", "a new password"])
async def test_what_happens_to_the_account_while_the_password_is_checked_wins(installation, monkeypatch, meanwhile):
    person = await installation.provider.create_user("ana@example.com", PASSWORD)
    real = installation.provider.authenticate

    async def authenticate(credentials):
        found = await real(credentials)
        if meanwhile == "turned off":
            await installation.users.disable_identity(LOCAL_ACCOUNT_ISSUER, str(person.id), actor=OPERATOR)
        else:
            await installation.users.replace_password(str(person.id), "another-hash", needs_setup=True)
        return found

    monkeypatch.setattr(installation.provider, "authenticate", authenticate)
    async with installation.browser() as browser:
        answer = await sign_in(browser, "ana@example.com")
    assert answer.status_code == 401 and "access_token" not in answer.cookies
    assert answer.json()["detail"]["code"] == ("account_disabled" if meanwhile == "turned off" else "invalid_credentials")
    assert (await _person(installation, "ana@example.com"))["last_sign_in_at"] is None


@pytest.mark.usefixtures("patient_doors")
async def test_sign_ins_of_one_person_at_the_same_moment_all_succeed(installation):
    await installation.provider.create_user("ana@example.com", PASSWORD)
    since = datetime.now(UTC)
    async with installation.browser() as one, installation.browser() as two, installation.browser() as three:
        answers = await asyncio.gather(*(sign_in(browser, "ana@example.com") for browser in (one, two, three)))
        assert [answer.status_code for answer in answers] == [200] * 3
        assert [(await browser.get("/api/v1/auth/me")).status_code for browser in (one, two, three)] == [200] * 3
    assert _just_now((await _person(installation, "ana@example.com"))["last_sign_in_at"], since)


async def test_an_older_copy_of_the_account_does_not_take_the_sign_in_back(installation):
    copy = await installation.provider.create_user("ana@example.com", PASSWORD)
    async with installation.browser() as browser:
        await sign_in(browser, "ana@example.com")
    await installation.users.update_user(copy)
    assert (await _person(installation, "ana@example.com"))["last_sign_in_at"] is not None


async def test_an_account_made_by_the_release_before_stays_unknown(installation):
    """Its row says nothing about recording, as a Gateway that is still running during the upgrade writes it."""
    await installation.write("INSERT INTO users (id, email, system_role, created_at, needs_setup, token_version) VALUES ('ana', 'ana@example.com', 'user', CURRENT_TIMESTAMP, false, 0)")
    assert not (await _person(installation, "ana@example.com"))["sign_ins_recorded"]


async def test_the_company_account_is_recorded_as_before(installation):
    config = OIDCProviderConfig(display_name="Company", issuer=ISSUER, client_id="one", client_secret="FAKE-CREDENTIAL-SENTINEL-NOT-A-KEY")
    identity = OIDCIdentity(provider="sso", subject="sub-ana", email="ana@example.com", email_verified=True, name="Ana", claims={})
    since = datetime.now(UTC)
    assert (await get_or_provision_oidc_user("sso", config, identity, installation.provider))["created"]
    first = await _person(installation, "ana@example.com")
    assert first["sign_ins_recorded"] and _just_now(first["last_sign_in_at"], since)
    with installation.failing(*STAMP) as met:
        assert not (await get_or_provision_oidc_user("sso", config, identity, installation.provider))["created"]
    assert met and (await _person(installation, "ana@example.com"))["last_sign_in_at"] == first["last_sign_in_at"]
    await get_or_provision_oidc_user("sso", config, identity, installation.provider)
    assert (await _person(installation, "ana@example.com"))["last_sign_in_at"] > first["last_sign_in_at"]


async def test_a_sign_in_can_be_recorded_with_the_change_that_opens_the_door(installation):
    """What a later door needs: the same write, in a transaction of its own that may still fail."""
    person = await installation.users.create_user(User(email="ana@example.com"))
    async with installation.sf() as session:
        assert await installation.users.stamp_sign_in(session, str(person.id), token_version=0)
        await session.rollback()
    assert (await _person(installation, "ana@example.com"))["last_sign_in_at"] is None
    async with installation.sf() as session:
        assert not await installation.users.stamp_sign_in(session, str(person.id), token_version=1), "an old session version"
        assert await installation.users.stamp_sign_in(session, str(person.id), token_version=0)
        await session.commit()
    assert (await _person(installation, "ana@example.com"))["last_sign_in_at"] is not None
