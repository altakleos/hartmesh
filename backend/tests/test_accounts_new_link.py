"""The operator's command for a new link: the same link as the page makes, for whoever has no other way in."""

import json
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from support.account_installation import PASSWORD, set_up, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_password_link_routes import _choose
from test_people_routes import _config
from test_people_routes import page as page

from app.gateway.auth import accounts, password_links
from app.gateway.auth.accounts import AccountsCommand, CommandError

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def command(page):
    runner = AccountsCommand(page.installation.users, tokens=page.installation.app.state.pat_repo, schedules=None)

    async def run(**selector):
        return await runner.run("new-link", **selector)

    return run


async def _contents(page):
    return [sorted(map(str, await page.installation.rows(table))) for table in ("users", "password_links", "account_acts")]


async def test_the_only_administrator_gets_in_again(page, command):
    async with page.browser() as browser:
        owner = (await set_up(browser)).json()["id"]
        made = await command(email="Owner@example.com")
        assert made == {
            "command": "new-link",
            "identity": {"kind": "local", "id": owner, "email": "owner@example.com"},
            "path": made["path"],
            "last_day": str(datetime.now(UTC).date() + timedelta(days=7)),
            "instead_of_another": False,
            "note": made["note"],
            "returncode": 0,
        }
        assert (await browser.get("/api/v1/auth/me")).status_code == 401
        assert (await sign_in(browser, "owner@example.com")).status_code == 401
        again = await command(account_id=owner)
        assert again["instead_of_another"] is True
        browser.cookies.clear()
        assert (await set_up(browser, "stranger@example.com")).status_code == 409, "the first set-up stays closed meanwhile"
        dead, alive = (one["path"].removeprefix("/start#") for one in (made, again))
        browser.cookies.clear()
        assert [(await _choose(browser, key)).status_code for key in (dead, alive)] == [410, 200]
        assert (await browser.get("/api/v1/auth/me")).json()["system_role"] == "admin"
    acts = [(row["act"], row["actor_kind"], row["actor_id"]) for row in await page.installation.rows("account_acts") if row["act"].startswith("link_made")]
    assert acts == [("link_made", "operator", None)] * 2


async def test_what_the_command_refuses_changes_nothing(page, command):
    ana = await page.company("ana")
    off = str((await page.installation.provider.create_user("off@example.com", PASSWORD)).id)
    await page.off(off)
    before = await _contents(page)
    for selector, words in (({"account_id": ana}, "company account"), ({"email": "off@example.com"}, "turned off"), ({"email": "nobody@example.com"}, "no account"), ({}, "address the account")):
        with pytest.raises(CommandError, match=words):
            await command(**selector)
    toni = str((await page.installation.provider.create_user("toni@example.com", PASSWORD)).id)
    before = await _contents(page)
    with page.installation.failing("INSERT INTO password_links") as met, pytest.raises(CommandError) as failed:
        await command(account_id=toni)
    assert met and "INSERT" not in str(failed.value) and "OperationalError" in str(failed.value)
    page.config = _config(passwords=False)
    with pytest.raises(CommandError, match="company account"):
        await command(account_id=toni)
    assert await _contents(page) == before


async def test_the_command_line_knows_it_only_once_the_page_is_there(monkeypatch, capsys):
    monkeypatch.setattr(accounts, "_run", None)
    for ready in (False, True):
        monkeypatch.setattr(accounts.people_page, "PEOPLE_PAGE_READY", ready)
        assert accounts.main(["new-link", "--id", "x", "--role", "user"]) == 1
        said = json.loads(capsys.readouterr().out)
        assert said["command"] == ("new-link" if ready else None)
        assert ("invalid choice" in said["error"]) != ready
    assert password_links.NEW == "new"
