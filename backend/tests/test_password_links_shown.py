"""When the web is told that there is something about password links, and that there is news of them."""

import asyncio
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import event
from support.account_installation import PASSWORD
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_links_told import _browser, _link, _notices, _ok, _signed_in

from app.gateway.auth import account_acts, people_page
from app.gateway.deps import get_config
from app.gateway.internal_auth import create_internal_auth_headers
from app.gateway.routers import auth
from deerflow.config.app_config import AppConfig
from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository

FEATURES, SETUP = "/api/features", "/api/v1/auth/setup-status"


@pytest.fixture(autouse=True)
def config(installation, monkeypatch):
    config = AppConfig.from_file(str(Path(__file__).resolve().parents[2] / "config.example.yaml"))
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: config)
    installation.app.dependency_overrides[get_config] = lambda: config
    monkeypatch.setattr(people_page, "PEOPLE_PAGE_READY", True)
    return config


@pytest_asyncio.fixture
async def ana(installation):
    return str((await installation.provider.create_user("ana@example.com", PASSWORD)).id)


async def _asked(installation, path, cookies=None, **headers):
    """The answer and the statements it took."""
    statements = []

    def note(_connection, _cursor, statement, *_rest):
        statements.append(statement)

    auth._SETUP_STATUS_CACHE.clear()
    event.listen(installation.engine.sync_engine, "before_cursor_execute", note)
    try:
        async with _browser(installation, cookies) if cookies else installation.browser() as browser:
            return await browser.get(path, headers=headers), statements
    finally:
        event.remove(installation.engine.sync_engine, "before_cursor_execute", note)


async def _shown(installation, cookies):
    answer, _ = await _asked(installation, FEATURES, cookies)
    assert answer.status_code == 200, answer.text
    return answer.json().get("password_links", "absent")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "link,news",
    [
        pytest.param(None, False, id="no link"),
        pytest.param({}, False, id="a used one that is no news"),
        pytest.param({"notice": True}, True, id="news"),
        pytest.param({"notice": True, "made": 92, "used": 89}, True, id="used 89 days ago"),
        pytest.param({"notice": True, "made": 95, "used": 91}, False, id="used 91 days ago"),
    ],
)
async def test_the_features_say_whether_a_listed_link_is_news(installation, ana, link, news):
    bo = str((await installation.provider.create_user("bo@example.com", PASSWORD)).id)
    cookies = await _signed_in(installation)
    if link is not None:
        await _link(installation, ana, **link)
    await _link(installation, bo, notice=not news)
    assert await _shown(installation, cookies) == {"news": news}
    assert bool(await _notices(installation, cookies)) is news


@pytest.mark.asyncio
async def test_it_is_no_news_any_more_once_all_of_it_was_dismissed(installation, ana):
    first, second = await _link(installation, ana, notice=True), await _link(installation, ana, notice=True)
    cookies = await _signed_in(installation)
    await _ok(installation, cookies, first)
    assert await _shown(installation, cookies) == {"news": True}
    await _ok(installation, cookies, second)
    assert await _shown(installation, cookies) == {"news": False}


@pytest.mark.asyncio
async def test_one_more_query_while_it_is_open_and_none_before(installation, ana, monkeypatch):
    for _ in range(3):
        await _link(installation, ana, notice=True)
    cookies = await _signed_in(installation)
    await _asked(installation, FEATURES, cookies)
    opened, with_it = await _asked(installation, FEATURES, cookies)
    monkeypatch.setattr(people_page, "PEOPLE_PAGE_READY", False)
    closed, without = await _asked(installation, FEATURES, cookies)
    about = [statement for statement in with_it if "password_links" in statement]
    # What works again for somebody turned on again is one query more, open and closed with the same page.
    returned = [statement for statement in with_it if "account_returned_work" in statement]
    assert len(about) == len(returned) == 1 and [statement for statement in with_it if statement not in about + returned] == without
    assert not any("password_links" in statement for statement in without)
    field = '"password_links":{"news":true},'
    assert opened.text.count(field) == 1 and opened.text.replace(field, "") == closed.text


@pytest.mark.asyncio
async def test_only_a_password_account_s_own_browser_is_told(installation, ana, config):
    await _link(installation, ana, notice=True)
    installation.app.state.pat_repo = PersonalAccessTokenRepository(installation.sf)
    cookies = await _signed_in(installation)
    async with _browser(installation, cookies) as browser:
        token = (await browser.post("/api/v1/auth/pats", json={"name": "script", "scopes": ["threads:read"]})).json()["token"]
    assert await _shown(installation, cookies) == {"news": True}

    for headers, status in (({"authorization": f"Bearer {token}"}, 403), (create_internal_auth_headers(owner_user_id=ana), 200)):
        answer, statements = await _asked(installation, FEATURES, **headers)
        assert answer.status_code == status and "password_links" not in answer.text
        assert not any("password_links" in statement for statement in statements)

    for change, back, status in (
        ("needs_setup = :yes", "needs_setup = :no", 403),
        ("token_version = token_version + 1", "token_version = token_version - 1", 401),
    ):
        await installation.write(f"UPDATE users SET {change} WHERE id = :id", id=ana, **({"yes": True} if ":yes" in change else {}))
        answer, _ = await _asked(installation, FEATURES, cookies)
        assert answer.status_code == status and "news" not in answer.text
        await installation.write(f"UPDATE users SET {back} WHERE id = :id", id=ana, **({"no": False} if ":no" in back else {}))
    assert await _shown(installation, cookies) == {"news": True}

    config.auth.local.enabled = False
    answer, _ = await _asked(installation, FEATURES, cookies)
    assert answer.status_code == 401 and "news" not in answer.text
    await installation.write("UPDATE users SET oauth_provider = 'sso', oauth_id = 'sub' WHERE id = :id", id=ana)
    assert await _shown(installation, cookies) == "absent"
    config.auth.local.enabled = True
    assert await _shown(installation, cookies) == "absent"


@pytest.mark.asyncio
async def test_an_account_that_is_turned_off_is_told_nothing(installation, ana):
    await _link(installation, ana, notice=True)
    cookies = await _signed_in(installation)
    await installation.users.disable_identity(*account_acts.local_identity(ana), actor=account_acts.OPERATOR)
    answer, _ = await _asked(installation, FEATURES, cookies)
    assert answer.status_code == 401 and "news" not in answer.text


@pytest.mark.asyncio
async def test_without_sign_in_there_is_nothing_about_links(installation, monkeypatch):
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "1")
    answer, _ = await _asked(installation, FEATURES)
    assert answer.status_code == 200 and "password_links" not in answer.json()


@pytest.mark.asyncio
async def test_the_other_features_do_not_depend_on_the_links(installation, ana):
    await _link(installation, ana, notice=True)
    cookies = await _signed_in(installation)
    with installation.failing("FROM password_links") as met:
        assert await _shown(installation, cookies) == {"news": False}
    assert met


@pytest.mark.asyncio
async def test_the_sign_in_page_knows_whether_there_can_be_links(installation, config, monkeypatch):
    opened, with_it = await _asked(installation, SETUP)
    async with installation.browser() as browser:
        both = await asyncio.gather(browser.get(SETUP), browser.get(SETUP))
    assert opened.json()["password_links"] is True and {answer.text for answer in both} == {opened.text}

    monkeypatch.setattr(people_page, "PEOPLE_PAGE_READY", False)
    closed, without = await _asked(installation, SETUP)
    field = ',"password_links":true'
    assert opened.text.count(field) == 1 and opened.text.replace(field, "") == closed.text
    assert with_it == without

    monkeypatch.setattr(people_page, "PEOPLE_PAGE_READY", True)
    config.auth.local.enabled = False
    only_the_company, statements = await _asked(installation, SETUP)
    assert only_the_company.json() == {"needs_setup": False, "registration_enabled": False, "sign_on_only": True} and statements == []
