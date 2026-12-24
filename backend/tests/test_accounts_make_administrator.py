"""``accounts make-administrator``, and the sources of the role in ``accounts list``."""

import json
from datetime import datetime

import pytest
import pytest_asyncio
from support.account_installation import ISSUER, PASSWORD, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_password_link_routes import _choose
from test_people_routes import _added, _config, _signed_in
from test_people_routes import page as page

from app.gateway.auth import accounts, administrators, people_page
from app.gateway.auth.account_acts import OPERATOR, administrator
from app.gateway.auth.account_rules import LastAdministrator
from app.gateway.auth.accounts import AccountsCommand, CommandError
from app.gateway.auth.oidc import OIDCIdentity
from app.gateway.auth.user_provisioning import get_or_provision_oidc_user

pytestmark = pytest.mark.asyncio
COMMAND = "make-administrator"
CLAIM = {"access_claim": "groups", "access_values": ["boss"], "access_roles": {"boss": "admin"}}


@pytest_asyncio.fixture
async def run(page, monkeypatch):
    monkeypatch.setattr(people_page, "ADMINISTRATORS_READY", True)
    runner = AccountsCommand(page.installation.users, tokens=page.installation.app.state.pat_repo, schedules=None)

    async def run(command=COMMAND, **selector):
        return await runner.run(command, **selector)

    return run


async def _contents(page):
    return [sorted(map(str, await page.installation.rows(table))) for table in ("users", "administrator_sources", "password_links", "account_acts", "installation_facts")]


async def _sources(page, account):
    return {row["source"]: (row["by_kind"], row["by_id"]) for row in await page.installation.rows("administrator_sources") if row["account_id"] == account}


async def _made(page):
    return [(row["account_id"], row["actor_kind"], row["actor_id"], row["issuer"]) for row in await page.installation.rows("account_acts") if row["act"] == "made_administrator"]


async def _company_sign_in(page, **configured):
    provider = page.config.auth.oidc.providers["sso"].model_copy(update=configured)
    identity = OIDCIdentity(provider="sso", subject="sub-bo", email="bo@example.com", email_verified=True, name="Bo", claims={}, id_token_claims={})
    return (await get_or_provision_oidc_user("sso", provider, identity, page.installation.provider))["user"]


async def test_with_the_one_administrator_off_a_user_gets_the_role_in_an_open_session(page, run):
    ana, toni = await _signed_in(page, "ana", "admin"), await _signed_in(page)
    await run("disable", account_id=ana, allow_no_administrator=True)
    async with page.browser() as browser:
        assert (await sign_in(browser, "toni@example.com")).status_code == 200
        said = await run(email="Toni@example.com")
        assert {key: said[key] for key in ("command", "identity", "verdict", "changed", "link_ended", "returncode")} == {
            "command": COMMAND,
            "identity": {"kind": "local", "id": toni, "email": "toni@example.com"},
            "verdict": "made",
            "changed": True,
            "link_ended": False,
            "returncode": 0,
        }
        assert said["account"]["role"] == "admin" and "new-link" not in said["note"]
        person = (await browser.get("/api/v1/people")).json()
        assert person["people"], "with the session they had"
    before = await _contents(page)
    again = await run(account_id=toni)
    assert (again["verdict"], again["changed"], again["returncode"]) == ("already", False, 0)
    assert await _contents(page) == before and [made[:3] for made in await _made(page)] == [(toni, "operator", None)]


async def test_an_unused_link_is_ended_once_and_a_later_one_works(page, run):
    toni = await _added(page)
    first = (await run("new-link", account_id=toni))["path"].removeprefix("/start#")
    said = await run(account_id=toni)
    assert said["link_ended"] is True and "the link that waited for this person has ended" in said["note"] and "accounts new-link" in said["note"]
    async with page.browser() as browser:
        assert (await _choose(browser, first)).status_code == 410
        second = (await run("new-link", account_id=toni))["path"].removeprefix("/start#")
        again = await run(account_id=toni)
        assert (again["verdict"], again["link_ended"]) == ("already", False)
        assert "new-link" not in again["note"] and "the link made for this person still works" in again["note"], "a further one would end it"
        assert (await _choose(browser, second)).status_code == 200, "the same command again leaves the new link alone"
        assert (await browser.get("/api/v1/auth/me")).json()["system_role"] == "admin"


async def test_a_sign_in_off_the_list_leaves_it_and_the_page_ends_it(page, run):
    ana, bo = await page.company("ana", system_role="admin"), await page.company("bo", last_sign_in_at=None)
    said = await run(issuer=ISSUER, subject="sub-bo")
    assert (said["verdict"], said["identity"]) == ("made", {"issuer": ISSUER, "subject": "sub-bo"})
    assert "new-link" not in said["note"] and await _made(page) == [(bo, "operator", None, ISSUER)]
    assert (await _company_sign_in(page, admin_emails=["ana@example.com"])).system_role == "admin"
    async with page.browser() as browser:
        await page.session_of(browser, ana)
        person = await page.person(browser, bo)
        assert (person["administrator"]["set_by"], person["administrator"]["by"]) == ("here", {"kind": "provider", "name": None})
        assert "no_longer_administrator" in person["may"]
    async with page.installation.sf() as session, session.begin():
        assert await administrators.change(session, bo, make=False, actor=administrator(ana))
    assert await _sources(page, bo) == {}


async def test_an_administrator_by_the_list_gets_the_operator_s_word_beside_it(page, run):
    await page.company("ana", system_role="admin")
    bo = await page.company("bo", system_role="admin")
    _name_in_settings(page, "ana@example.com", "bo@example.com")
    for verdict in ("made", "already"):
        said = await run(account_id=bo)
        assert said["verdict"] == verdict
        assert "administrators here can end it" not in said["note"] and "nobody here can end it" in said["note"]
    assert await _sources(page, bo) == {"provider": (None, None), "here": ("operator", None)}
    _name_in_settings(page)
    assert "administrators here can end it" in (await run(account_id=bo))["note"]
    assert (await _company_sign_in(page, admin_emails=["ana@example.com"])).system_role == "admin"
    assert await _sources(page, bo) == {"here": ("operator", None)}


def _name_in_settings(page, *addresses):
    page.config = _config()
    page.config.auth.oidc.providers["sso"].admin_emails = list(addresses)


async def _said(browser, page, run, account):
    """What the page and the operator's list say of an administrator, and whether somebody may take it back."""
    person = await page.person(browser, account)
    (entry,) = [entry for entry in (await run("list"))["accounts"] if entry["id"] == account]
    if person["administrator"] is None:
        assert entry["administrator_sources"] == []
        return None
    return person["administrator"]["set_by"], [source["source"] for source in entry["administrator_sources"]], person["why_not"].get("no_longer_administrator", "may" if "no_longer_administrator" in person["may"] else None)


BY_THE_LIST = ("provider", ["provider"], "set_by_provider")


async def test_clearing_the_setting_and_filling_it_again_stores_nothing(page, run):
    ana = await _signed_in(page, "ana", "admin")
    bo, kim = await page.company("bo", system_role="admin"), await page.company("kim", system_role="admin")
    async with page.browser() as browser:
        await page.session_of(browser, ana)
        _name_in_settings(page, "ana@example.com", "bo@example.com")
        assert [await _said(browser, page, run, account) for account in (bo, kim)] == [BY_THE_LIST] * 2
        before = await _contents(page)
        _name_in_settings(page)
        assert [await _said(browser, page, run, account) for account in (bo, kim)] == [("start", ["start"], "may")] * 2
        person = await page.person(browser, bo)
        assert (person["administrator"]["by"], person["administrator"]["at"]) == (None, None), "no day beside words that say since the start"
        assert await _contents(page) == before, "looking changes nothing"
        assert (await _company_sign_in(page)).system_role == "admin"
        assert set(await _sources(page, bo)) == {"provider"}
        _name_in_settings(page, "ana@example.com")
        assert [await _said(browser, page, run, account) for account in (bo, kim)] == [BY_THE_LIST] * 2
        refused = await page.act(browser, kim, "no-longer-administrator")
        assert (refused.status_code, await _sources(page, kim)) == (409, {"provider": (None, None)})
        assert (await _company_sign_in(page)).system_role == "user"
        assert await _said(browser, page, run, bo) is None


async def test_a_role_ended_without_a_list_needs_a_new_entry_and_a_sign_in(page, run):
    ana, bo = await page.company("ana", system_role="admin"), await page.company("bo", system_role="admin")
    await run(account_id=bo)
    _name_in_settings(page)
    async with page.browser() as browser:
        await page.session_of(browser, ana)
        assert await _said(browser, page, run, bo) == ("here", ["here", "start"], "may")
        assert (await page.act(browser, bo, "no-longer-administrator")).status_code == 200
        assert (await _said(browser, page, run, bo), await _sources(page, bo)) == (None, {})
        assert (await _company_sign_in(page)).system_role == "user"
        _name_in_settings(page, "ana@example.com")
        assert (await _company_sign_in(page)).system_role == "user"
        _name_in_settings(page, "ana@example.com", "bo@example.com")
        assert await _said(browser, page, run, bo) is None, "the entry alone changes no account"
        assert (await _company_sign_in(page)).system_role == "admin"
        assert await _said(browser, page, run, bo) == BY_THE_LIST


async def test_without_a_list_the_last_administrator_is_protected_as_well(page, run):
    ana, bo = await page.company("ana", system_role="admin"), await page.company("bo", system_role="admin")

    async def take(account, by):
        async with page.installation.sf() as session, session.begin():
            return await administrators.change(session, account, make=False, actor=administrator(by))

    _name_in_settings(page, "ana@example.com")
    with pytest.raises(administrators.AdministratorRefused, match="set_by_provider"):
        await take(bo, ana)
    _name_in_settings(page)
    assert await take(bo, ana) is True
    with pytest.raises(LastAdministrator):
        await take(ana, bo)
    assert set(await _sources(page, ana)) == {"provider"}


async def test_whoever_an_administrator_made_is_one_already(page, run):
    ana, toni = await _signed_in(page, "ana", "admin"), await _signed_in(page)
    async with page.installation.sf() as session, session.begin():
        await administrators.change(session, toni, make=True, actor=administrator(ana))
    assert (await run(account_id=toni))["verdict"] == "already"
    assert await _sources(page, toni) == {"here": ("administrator", ana)}


async def _off(page):
    account = await _signed_in(page)
    await page.off(account)
    return account


async def _limited(page):
    account = await page.company("bo")
    await page.installation.users.limit_role(ISSUER, "sub-bo", "user")
    return account


async def _claimed(page, role="user"):
    page.config.auth.oidc.providers["sso"] = page.config.auth.oidc.providers["sso"].model_copy(update=CLAIM)
    return await page.company("bo", system_role=role)


async def _claimed_already(page):
    return await _claimed(page, "admin")


async def _no_way_in(page):
    page.config = _config(providers=())
    return await page.company("bo")


async def _deleted(page):
    account = await _signed_in(page)
    await page.installation.write("UPDATE users SET released_at = created_at WHERE id = :id", id=account)
    return account


@pytest.mark.parametrize(
    ("somebody", "words"),
    [(_off, "accounts enable"), (_limited, "lift-role-limit"), (_claimed, "company's sign-in says"), (_claimed_already, "company's sign-in says"), (_no_way_in, "not offered here"), (_deleted, "deleted")],
)
async def test_whom_the_command_refuses(page, run, somebody, words):
    account = await somebody(page)
    before = await _contents(page)
    with pytest.raises(CommandError, match=words):
        await run(account_id=account)
    assert await _contents(page) == before


async def test_nobody_and_a_database_that_refuses(page, run):
    toni = await _added(page)
    await run("new-link", account_id=toni)
    before = await _contents(page)
    for selector, words in (({"email": "nobody@example.com"}, "no account"), ({"issuer": ISSUER, "subject": "sub-nobody"}, "no account"), ({}, "address the account")):
        with pytest.raises(CommandError, match=words):
            await run(**selector)
    for statement in ("INSERT INTO administrator_sources", "INSERT INTO account_acts", "UPDATE users"):
        with page.installation.failing(statement) as met, pytest.raises(CommandError) as failed:
            await run(account_id=toni)
        assert met and statement not in str(failed.value) and "OperationalError" in str(failed.value)
        assert await _contents(page) == before


async def test_the_list_names_where_each_role_comes_from(page, run, monkeypatch):
    _name_in_settings(page, "kim@example.com")
    ana = await _signed_in(page, "ana", "admin")
    toni, lou = await _signed_in(page), await _signed_in(page, "lou")
    kim, bo = await page.company("kim", system_role="admin"), await page.company("bo", system_role="admin")
    async with page.installation.sf() as session, session.begin():
        await administrators.change(session, toni, make=True, actor=administrator(ana))
    await run(account_id=bo)

    async def listed():
        said = {entry["id"]: entry for entry in (await run("list"))["accounts"]}
        times = [source["at"] for entry in said.values() for source in entry["administrator_sources"] if source["at"]]
        assert times and all(datetime.fromisoformat(at).tzinfo is not None for at in times)
        return {account: [(source["source"], source["by"], source["at"] is not None) for source in entry["administrator_sources"]] for account, entry in said.items()}

    assert await listed() == {
        ana: [("start", None, True)],
        toni: [("here", {"kind": "administrator", "id": ana}, True)],
        lou: [],
        kim: [("provider", None, True)],
        bo: [("here", {"kind": "operator", "id": None}, True), ("provider", None, True)],
    }
    await page.installation.write("DELETE FROM administrator_sources WHERE account_id = :kim", kim=kim)
    assert (await listed())[kim] == [("provider", None, False)], "an earlier release did not say since when"
    page.config.auth.oidc.providers["sso"] = page.config.auth.oidc.providers["sso"].model_copy(update=CLAIM)
    assert {account: sources for account, sources in (await listed()).items() if account in (toni, bo)} == {toni: [("here", {"kind": "administrator", "id": ana}, True)], bo: [("claim", None, True)]}
    monkeypatch.setattr(people_page, "ADMINISTRATORS_READY", False)
    assert not [entry for entry in (await run("list"))["accounts"] if "administrator_sources" in entry]


async def test_the_help_explains_both_commands_that_let_somebody_in(monkeypatch, capsys):
    for ready in (False, True):
        monkeypatch.setattr(people_page, "PEOPLE_PAGE_READY", ready)
        monkeypatch.setattr(people_page, "ADMINISTRATORS_READY", ready)
        with pytest.raises(SystemExit):
            accounts.main(["--help"])
        said = " ".join(capsys.readouterr().out.split())
        assert ("ends the current password, the sessions, the access tokens and an earlier link" in said, "make-administrator gives" in said) == (ready, ready)
    assert all(f"accounts {command} --email" in accounts.__doc__ for command in ("new-link", COMMAND))


async def test_the_command_line_knows_it_only_once_it_is_opened(monkeypatch, capsys):
    monkeypatch.setattr(accounts, "_run", None)
    for ready in (False, True):
        monkeypatch.setattr(people_page, "ADMINISTRATORS_READY", ready)
        assert accounts.main([COMMAND, "--id", "x", "--role", "user"]) == 1
        said = json.loads(capsys.readouterr().out)
        assert said["command"] == (COMMAND if ready else None)
        assert ("invalid choice" in said["error"]) != ready


async def test_a_password_that_was_reset_is_no_reason_for_a_new_link(page, run):
    account = str((await page.installation.provider.create_user("toni@example.com", PASSWORD, needs_setup=True)).id)
    said = await run(account_id=account)
    assert said["verdict"] == "made" and "new-link" not in said["note"]
    assert await _sources(page, account) == {"here": (OPERATOR.kind, None)}
