"""What is done to an account is recorded in the transaction that does it, with who did it."""

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta

import pytest
from support.account_installation import ISSUER, PASSWORD, set_up
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway.auth import account_acts
from app.gateway.auth.accounts import AccountsCommand, released_email_for
from app.gateway.auth.local_accounts import add_local_account
from app.gateway.auth.models import User
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER

pytestmark = pytest.mark.asyncio


async def _acts(installation):
    return sorted(await installation.rows("account_acts"), key=lambda row: row["at"])


def _said(row):
    return row["act"], row["actor_kind"], row["actor_id"], row["account_id"], row["issuer"], row["subject"]


async def _company(installation, subject="sub-ana", provider="sso", email="ana@example.com"):
    return await installation.users.create_user(User(email=email, display_name="Ana Example", oauth_provider=provider, oauth_id=subject, oauth_issuer=ISSUER + "/"))


def _command(installation):
    return AccountsCommand(installation.users, tokens=None, schedules=None)


async def test_an_administrator_adds_a_person(installation):
    async with installation.browser() as browser:
        owner = (await set_up(browser)).json()["id"]
        assert await _acts(installation) == [], "the first set-up and a registration are nobody's act on somebody else"
        await browser.get("/api/v1/auth/me")
        ana = {"email": "ana@example.com", "today": str(datetime.now(UTC).date())}
        answer = await browser.post("/api/v1/auth/users", json=ana, headers={"X-CSRF-Token": browser.cookies["csrf_token"]})
        assert answer.status_code == 201, answer.text
        again = await browser.post("/api/v1/auth/users", json=ana, headers={"X-CSRF-Token": browser.cookies["csrf_token"]})
        assert again.status_code == 400
    person = answer.json()
    (act,) = [act for act in await _acts(installation) if act["act"] == "added"]
    assert _said(act) == ("added", "administrator", owner, person["id"], LOCAL_ACCOUNT_ISSUER, person["id"])
    stored = json.dumps(await _acts(installation), default=str)
    for private in ("ana@example.com", "owner@example.com", person["key"], "installation.test", "127.0.0.1"):
        assert private not in stored


async def test_the_operator_turns_off_on_and_deletes(installation):
    added = await add_local_account(installation.provider, "ana@example.com", added_by=account_acts.OPERATOR)
    account = str(added.user.id)
    command = _command(installation)
    since = datetime.now(UTC)
    for name in ("disable", "disable", "enable", "enable", "disable"):
        assert (await command.run(name, email="ana@example.com"))["returncode"] == 0
    for email in ("ana@example.com", released_email_for(account)):
        assert (await command.run("release-seat", email=email))["returncode"] == 0
    acts = await _acts(installation)
    assert [act["act"] for act in acts] == ["added", "turned_off", "turned_on", "turned_off", "deleted"], "said once each: a repeated command does nothing new"
    assert {_said(act)[1:] for act in acts} == {("operator", None, account, LOCAL_ACCOUNT_ISSUER, account)}
    assert len({act["id"] for act in acts}) == 5
    for act in acts[1:]:
        at = act["at"] if act["at"].tzinfo else act["at"].replace(tzinfo=UTC)
        assert since - timedelta(seconds=1) <= at <= datetime.now(UTC)


async def test_a_person_with_two_accounts_and_one_without_any(installation):
    one = await _company(installation)
    two = await _company(installation, provider="other", email="ana.two@example.com")
    await _command(installation).run("disable", issuer=ISSUER, subject="sub-nobody")
    await installation.users.disable_identity(ISSUER, "sub-ana", actor=account_acts.administrator("dora"))
    nobody, *both = await _acts(installation)
    assert _said(nobody) == ("turned_off", "operator", None, None, ISSUER, "sub-nobody")
    assert {_said(act) for act in both} == {("turned_off", "administrator", "dora", str(person.id), ISSUER, "sub-ana") for person in (one, two)}
    await installation.users.enable_identity(ISSUER + "/", "sub-ana", actor=account_acts.administrator("dora"))
    assert {_said(act) for act in (await _acts(installation))[3:]} == {("turned_on", "administrator", "dora", str(person.id), ISSUER, "sub-ana") for person in (one, two)}


@pytest.mark.parametrize("act", ["add", "disable", "enable", "release-seat"])
async def test_an_act_that_cannot_be_recorded_does_not_happen(installation, act):
    if act != "add":
        await add_local_account(installation.provider, "ana@example.com", added_by=account_acts.OPERATOR)
    if act in ("enable", "release-seat"):
        await _command(installation).run("disable", email="ana@example.com")
    before = [await installation.rows(table) for table in ("users", "disabled_identities", "account_acts")]
    with installation.failing("INSERT INTO account_acts") as met, pytest.raises(Exception, match="disk is full"):
        if act == "add":
            await add_local_account(installation.provider, "ana@example.com", added_by=account_acts.OPERATOR)
        else:
            await _command(installation).run(act, email="ana@example.com")
    assert met
    assert [await installation.rows(table) for table in ("users", "disabled_identities", "account_acts")] == before


async def test_an_act_that_does_not_happen_is_not_recorded(installation, monkeypatch):
    from deerflow.agent_instances import ownership

    await add_local_account(installation.provider, "ana@example.com", added_by=account_acts.OPERATOR)

    async def lost(*_args, **_kwargs):
        raise RuntimeError("lost")

    monkeypatch.setattr(ownership, "accounts_turned_off", lost)
    with pytest.raises(RuntimeError, match="lost"):
        await _command(installation).run("disable", email="ana@example.com")
    assert [act["act"] for act in await _acts(installation)] == ["added"]


async def test_acts_at_the_same_moment_agree_with_what_is_so_in_the_end(installation):
    person = await _company(installation)
    users = installation.users
    assert sum(change.changed for change in await asyncio.gather(*(users.disable_identity(ISSUER, "sub-ana", actor=account_acts.OPERATOR) for _ in range(5)))) == 1
    assert [act["act"] for act in await _acts(installation)] == ["turned_off"]
    await asyncio.gather(*(turn(ISSUER, "sub-ana", actor=account_acts.OPERATOR) for _ in range(8) for turn in (users.enable_identity, users.disable_identity)))
    acts = [act["act"] for act in await _acts(installation)]
    off = (await users.get_user_by_id(str(person.id))).disabled_at is not None
    assert acts == ["turned_off" if place % 2 == 0 else "turned_on" for place in range(len(acts))], "one after the other, each on what the last one left"
    assert (acts[-1] == "turned_off") is off


async def test_the_time_is_one_moment_wherever_the_server_stands(installation, monkeypatch):
    try:
        monkeypatch.setenv("TZ", "Asia/Tokyo")
        time.tzset()
        await _company(installation)
        await installation.users.disable_identity(ISSUER, "sub-ana", actor=account_acts.OPERATOR)
        (act,), (refusal,) = await _acts(installation), await installation.rows("disabled_identities")
        at = act["at"] if act["at"].tzinfo else act["at"].replace(tzinfo=UTC)
        assert abs(datetime.now(UTC) - at) < timedelta(minutes=1) and act["at"] == refusal["disabled_at"]
    finally:
        monkeypatch.undo()
        time.tzset()


@pytest.mark.parametrize(
    ("values", "wrong"),
    [
        ({"act": "praised"}, "act"),
        ({"detail": {"name": "Ana Example"}}, "numbers"),
        ({"detail": {"ana@example.com": 1}}, "numbers"),
        ({"identity": None, "account_id": None}, "account"),
    ],
)
async def test_what_must_not_be_recorded_is_refused(installation, values, wrong):
    async with installation.sf() as session:
        with pytest.raises(ValueError, match=wrong):
            account_acts.record(session, **{"act": "added", "actor": account_acts.OPERATOR, "account_id": "ana", "identity": (ISSUER, "sub-ana")} | values)


async def test_an_actor_is_who_they_say(installation):
    with pytest.raises(ValueError, match="administrator"):
        account_acts.administrator("")


async def test_registration_is_not_an_act(installation):
    async with installation.browser() as browser:
        assert (await browser.post("/api/v1/auth/register", json={"email": "ana@example.com", "password": PASSWORD})).status_code == 201
    assert await _acts(installation) == []


async def test_a_caller_can_name_the_act_so_that_a_repeat_is_known(installation):
    async def turn():
        async with installation.sf() as session:
            account_acts.record(session, "turned_off", actor=account_acts.administrator("dora"), account_id="ana", identity=(ISSUER, "sub-ana"), act_id="chosen-by-the-page", detail={"schedules": 2})
            await session.commit()

    await turn()
    (act,) = await _acts(installation)
    assert (act["id"], act["detail"]) == ("chosen-by-the-page", {"schedules": 2})
    with pytest.raises(Exception, match="(?i)unique"):
        await turn()
