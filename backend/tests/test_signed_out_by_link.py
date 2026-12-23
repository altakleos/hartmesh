"""A session that a new link ended says so to its own person, for as long as the link can be used."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
import sqlalchemy as sa
from langgraph_sdk import Auth
from sqlalchemy.exc import OperationalError
from support.account_installation import PASSWORD, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway import langgraph_auth, stream_auth
from app.gateway.auth import account_acts, create_access_token, password_links
from deerflow.persistence.user.password_link import PasswordLinkRow

OWN = "My-0wn-Choice!"
ME = "/api/v1/auth/me"


async def _make(installation, account_id, *, now=None):
    now = now or datetime.now(UTC)
    async with installation.sf() as session, session.begin():
        return await password_links.make(session, account_id, kind="new", actor=account_acts.OPERATOR, today=now.date(), now=now)


@pytest_asyncio.fixture
async def ana(installation):
    """Signed in, and the cookie her browser still holds after everything that happens to the account."""
    user = await installation.provider.create_user("ana@example.com", PASSWORD)
    async with installation.browser() as browser:
        await sign_in(browser, "ana@example.com")
        assert (await browser.get(ME)).status_code == 200
        yield SimpleNamespace(id=str(user.id), browser=browser, cookie=browser.cookies["access_token"])


async def _code(browser, path=ME):
    answer = await browser.get(path)
    return answer.status_code, answer.json()["detail"]["code"]


async def _in_the_other_server(cookie):
    with pytest.raises(Auth.exceptions.HTTPException) as refused:
        await langgraph_auth.authenticate(SimpleNamespace(cookies={"access_token": cookie}, method="GET", headers={}))
    return refused.value.status_code, refused.value.detail


@pytest.mark.asyncio
async def test_every_way_in_refuses_the_old_session_and_says_why_where_it_can(installation, ana):
    made = await _make(installation, ana.id)
    assert await _code(ana.browser) == (401, "new_link")
    assert await _code(ana.browser, "/api/models") == (401, "new_link")
    status, detail = await _in_the_other_server(ana.cookie)
    assert status == 401 and "new link" in detail
    assert await stream_auth._authenticate_ws(SimpleNamespace(cookies={"access_token": ana.cookie})) is None
    assert made.key not in (await ana.browser.get(ME)).text


@pytest.mark.asyncio
@pytest.mark.parametrize("over", ["used", "ended", "ran out", "off", "deleted", "company", "only the company signs in"])
async def test_a_link_that_can_t_be_used_is_no_reason(installation, ana, over, monkeypatch):
    made = await _make(installation, ana.id)
    assert await _code(ana.browser) == (401, "new_link")
    if over == "used":
        assert await password_links.choose(installation.users, made.key, OWN)
    elif over == "ended":
        async with installation.sf() as session, session.begin():
            await password_links.end(session, ana.id, actor=account_acts.OPERATOR)
    elif over == "ran out":
        async with installation.sf() as session, session.begin():
            await session.execute(sa.update(PasswordLinkRow).values(ends_at=datetime.now(UTC) - timedelta(seconds=1)))
    elif over == "off":
        await installation.write("INSERT INTO disabled_identities (issuer, subject, disabled_at) VALUES (:issuer, :id, :at)", issuer=account_acts.local_identity(ana.id)[0], id=ana.id, at=datetime.now(UTC))
    elif over == "deleted":
        await installation.write("UPDATE users SET released_at = created_at WHERE id = :id", id=ana.id)
    elif over == "company":
        await installation.write("UPDATE users SET oauth_provider = 'sso', oauth_id = 'sub' WHERE id = :id", id=ana.id)
    else:
        monkeypatch.setattr("app.gateway.auth.mode.sign_on_only", lambda: True)
    status, code = await _code(ana.browser)
    assert status == 401 and code != "new_link"
    assert "new link" not in (await _in_the_other_server(ana.cookie))[1]


@pytest.mark.asyncio
async def test_only_a_session_from_before_the_link_was_ended_by_it(installation, ana):
    await _make(installation, ana.id)
    raised = next(row["token_version"] for row in await installation.rows("users") if row["id"] == ana.id)
    # Something else moved the account on after the link was made.
    await installation.write("UPDATE users SET token_version = token_version + 1 WHERE id = :id", id=ana.id)
    for version, code in ((raised - 1, "new_link"), (raised, "token_invalid"), (raised + 7, "token_invalid")):
        ana.browser.cookies.clear()
        ana.browser.cookies.set("access_token", create_access_token(ana.id, token_version=version))
        assert await _code(ana.browser) == (401, code), version


@pytest.mark.asyncio
async def test_nobody_else_learns_of_the_link(installation, ana):
    bo = await installation.provider.create_user("bo@example.com", PASSWORD)
    await _make(installation, ana.id)
    strangers = {
        "nobody": None,
        "rubbish": "rubbish",
        "signed by somebody else": ana.cookie[:-4] + ("aaaa" if ana.cookie[-4:] != "aaaa" else "bbbb"),
        "too old": create_access_token(ana.id, expires_delta=timedelta(seconds=-1), token_version=0),
        "another account": create_access_token(str(bo.id), token_version=99),
    }
    for who, cookie in strangers.items():
        async with installation.browser() as browser:
            if cookie:
                browser.cookies.set("access_token", cookie)
            status, code = await _code(browser)
            assert status == 401 and code != "new_link", who
    async with installation.browser() as browser:
        refused = await sign_in(browser, "ana@example.com")
        assert (refused.status_code, refused.json()["detail"]["code"]) == (401, "invalid_credentials")


@pytest.mark.asyncio
async def test_without_the_reason_the_session_is_refused_as_ever(installation, ana):
    await _make(installation, ana.id)
    with installation.failing("FROM password_links") as met:
        assert await _code(ana.browser) == (401, "token_invalid")
        assert await _in_the_other_server(ana.cookie) == (401, "Token revoked (password changed)")
    assert met


@pytest.mark.asyncio
async def test_a_live_session_costs_no_look_at_the_links(installation, ana):
    with installation.failing("password_links") as met:
        assert (await ana.browser.get(ME)).status_code == 200
        # Ended by something else: she has a password, so no link can be open.
        await installation.write("UPDATE users SET token_version = token_version + 1 WHERE id = :id", id=ana.id)
        assert await _code(ana.browser) == (401, "token_invalid")
    assert not met
    with pytest.raises(OperationalError), installation.failing("FROM password_links"):
        await installation.rows("password_links")
