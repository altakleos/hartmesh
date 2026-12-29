"""The first set-up opens once: whatever becomes of the administrators, no visitor can take the installation."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from support.account_installation import ISSUER, PASSWORD, set_up
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from support.account_installation import patient_doors as patient_doors

from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.accounts import AccountsCommand
from app.gateway.auth.models import User
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio


def _company(email="owner@example.com", role="admin", **values):
    return User(email=email, system_role=role, oauth_provider="sso", oauth_id=f"sub-{email}", oauth_issuer=ISSUER, **values)


async def _closed(installation):
    accounts = await installation.rows("users")
    async with installation.browser() as visitor:
        status = await visitor.get("/api/v1/auth/setup-status")
        answer = await set_up(visitor, "stranger@example.com")
    assert status.json()["needs_setup"] is False, "nobody is sent to a page that refuses them"
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "system_already_initialized" and "access_token" not in answer.cookies
    assert await installation.provider.create_first_admin("stranger@example.com", PASSWORD) is None, "the write decides too, not only the look before it"
    assert await installation.rows("users") == accounts


async def _end(installation, person, how):
    users = installation.users
    command = AccountsCommand(users, tokens=None, schedules=None)
    if how in ("off", "deleted"):
        await command.run("disable", email=person.email, allow_no_administrator=True)
    if how == "deleted":
        assert (await command.run("release-seat", email=person.email, allow_no_administrator=True))["returncode"] == 0
    if how == "limited":
        await users.limit_role(ISSUER, person.oauth_id, "user", allow_no_administrator=True)
    if how == "limit lifted":
        await users.limit_role(ISSUER, person.oauth_id, "user", allow_no_administrator=True)
        await users.lift_role_limit(ISSUER, person.oauth_id)
    if how == "role taken by the company":
        # Not the last administrator while signing in, but the other one is gone since.
        deputy = await users.create_user(_company("deputy@example.com"))
        await users.record_sign_in(str(person.id), system_role="user", oauth_issuer=ISSUER, last_sign_in_at=person.created_at)
        await users.disable_identity(ISSUER, deputy.oauth_id, actor=OPERATOR, allow_no_administrator=True)


ENDS = ["on", "off", "deleted", "limited", "limit lifted", "role taken by the company"]


@pytest.mark.parametrize("how", ENDS)
async def test_it_stays_closed_whatever_becomes_of_the_only_administrator(installation, how):
    person = await installation.users.create_user(_company())
    await _end(installation, person, how)
    await _closed(installation)


@pytest.mark.parametrize("how", ["on", "off", "deleted"])
async def test_it_stays_closed_for_an_administrator_with_a_password(installation, how):
    async with installation.browser() as browser:
        assert (await browser.get("/api/v1/auth/setup-status")).json()["needs_setup"] is True
        assert (await set_up(browser)).status_code == 201
    await _end(installation, await installation.users.get_user_by_email("owner@example.com"), how)
    await _closed(installation)


@pytest.mark.parametrize("how", ENDS)
async def test_an_administrator_an_older_gateway_made_during_the_upgrade_counts(installation, how):
    """That release knows no fact: the account is there and nothing says so, until something happens to it."""
    person = await installation.users.create_user(_company())
    await installation.write("DELETE FROM installation_facts")
    await _end(installation, person, how)
    await _closed(installation)


async def test_somebody_who_becomes_administrator_at_a_sign_in_counts(installation):
    person = await installation.users.create_user(_company(role="user"))
    assert await installation.rows("installation_facts") == []
    await installation.users.record_sign_in(str(person.id), system_role="admin", oauth_issuer=ISSUER, last_sign_in_at=person.created_at)
    await installation.users.record_sign_in(str(person.id), system_role="user", oauth_issuer=ISSUER, last_sign_in_at=person.created_at)
    await _closed(installation)


async def test_an_administrator_whose_new_address_somebody_has_counts(installation):
    """The sign-in is written a second time without the address, and so is the fact."""
    await installation.provider.create_user("ana@example.com", PASSWORD)
    person = await installation.users.create_user(_company(role="user"))
    followed = await installation.users.record_sign_in(str(person.id), system_role="admin", oauth_issuer=ISSUER, last_sign_in_at=person.created_at, email="ana@example.com")
    assert not followed
    assert (await installation.users.get_user_by_id(str(person.id))).system_role == "admin"
    assert [row["name"] for row in await installation.rows("installation_facts")] == ["administrator_existed"]


async def test_people_without_an_administrator_leave_it_open(installation):
    await installation.provider.create_user("ana@example.com", PASSWORD)
    await installation.users.limit_role(ISSUER, "sub-bo@example.com", "user")
    await installation.users.create_user(_company("bo@example.com"))
    assert await installation.rows("installation_facts") == [], "a limit from before the first sign-in: never an administrator"
    async with installation.browser() as browser:
        assert (await browser.get("/api/v1/auth/setup-status")).json()["needs_setup"] is True
        assert (await set_up(browser, "ana@example.com")).status_code == 400, "somebody has the address"
        assert await installation.rows("installation_facts") == [], "a refused set-up closes nothing"
        assert (await set_up(browser)).status_code == 201


@pytest.mark.usefixtures("patient_doors")
async def test_of_set_ups_at_the_same_moment_one_wins(installation):
    async with installation.browser() as browser:
        answers = await asyncio.gather(*(set_up(browser, f"visitor{number}@example.com") for number in range(6)))
    assert sorted(answer.status_code for answer in answers) == [201] + [409] * 5
    assert [row["system_role"] for row in await installation.rows("users")] == ["admin"]
    assert [row["name"] for row in await installation.rows("installation_facts")] == ["administrator_existed"]


@pytest.mark.usefixtures("patient_doors")
@pytest.mark.parametrize("committed", [True, False])
async def test_a_set_up_waits_for_an_administrator_who_is_just_signing_in(installation, committed):
    async with installation.sf() as session:
        await installation.users._insert_user(session, _company())
        visitor = asyncio.create_task(installation.users.create_first_admin(User(email="stranger@example.com", system_role="admin")))
        await asyncio.sleep(0.4)
        assert not visitor.done()
        await (session.commit() if committed else session.rollback())
    won = await asyncio.wait_for(visitor, 30)
    assert (won is None) is committed
    assert len(await installation.rows("users")) == 1


async def _several(installation):
    """In the order they were made: deleted, off, on."""
    people = [await installation.provider.create_user(f"{name}@example.com", PASSWORD, system_role="admin") for name in ("gone", "off", "on")]
    command = AccountsCommand(installation.users, tokens=None, schedules=None)
    for person in people[:2]:
        await command.run("disable", email=person.email)
    await command.run("release-seat", email=people[0].email)
    return people


async def test_the_administrator_meant_is_not_a_deleted_one_and_rather_one_who_is_on(installation):
    gone, off, on = await _several(installation)
    assert (await installation.users.first_administrator()).id == on.id
    await installation.users.end_sessions(str(on.id))
    async with installation.sf() as session:
        await session.delete(await session.get(UserRow, str(on.id)))
        await session.commit()
    assert (await installation.users.first_administrator()).id == off.id
    async with installation.sf() as session:
        await session.delete(await session.get(UserRow, str(off.id)))
        await session.commit()
    assert await installation.users.first_administrator() is None and gone.id


async def test_a_reset_gives_no_password_to_a_deleted_administrator(installation, monkeypatch, capsys):
    from app.gateway.auth import reset_admin
    from deerflow import config
    from deerflow.persistence import engine

    _gone, _off, on = await _several(installation)
    monkeypatch.setattr(config, "get_app_config", lambda: SimpleNamespace(auth=SimpleNamespace(local=SimpleNamespace(enabled=True)), database=None))
    monkeypatch.setattr(engine, "init_engine_from_config", AsyncMock())
    monkeypatch.setattr(engine, "close_engine", AsyncMock())
    monkeypatch.setattr(reset_admin, "write_initial_credentials", lambda *_args, **_kwargs: "credentials.txt")
    assert await reset_admin._run(None) == 0
    assert "on@example.com" in capsys.readouterr().out
    assert [row["email"] for row in await installation.rows("users") if row["needs_setup"]] == [on.email]


@pytest.mark.parametrize("left", ["somebody", "nobody", "no first set-up yet"])
async def test_chats_without_an_owner_never_go_to_a_deleted_administrator(installation, left, caplog):
    from app.gateway.app import _ensure_admin_user

    if left == "somebody":
        _gone, _off, on = await _several(installation)
    elif left == "nobody":
        person = await installation.provider.create_user("gone@example.com", PASSWORD, system_role="admin")
        await _end(installation, person, "deleted")
    store = AsyncMock()
    store.asearch = AsyncMock(return_value=[SimpleNamespace(key="chat", value={"metadata": {}})])
    with caplog.at_level("INFO"):
        await _ensure_admin_user(SimpleNamespace(state=SimpleNamespace(store=store)))
    if left == "somebody":
        assert store.aput.await_args.args[2]["metadata"]["user_id"] == str(on.id)
    else:
        store.aput.assert_not_called()
    assert ("/setup" in caplog.text) is (left == "no first set-up yet"), "nobody is sent to a page that refuses them"
