"""Whoever has just been signed out stores no access token any more, on both databases."""

import asyncio
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from support.account_installation import PASSWORD, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway.auth import account_acts, password_links
from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository


async def _link(installation, account_id):
    async with installation.sf() as session, session.begin():
        await password_links.make(session, account_id, kind="new", actor=account_acts.OPERATOR, today=datetime.now(UTC).date())


ENDED = {
    "a link was made": _link,
    "turned off": lambda installation, account_id: installation.users.disable_identity(*account_acts.local_identity(account_id), actor=account_acts.OPERATOR),
    "password reset": lambda installation, account_id: installation.users.replace_password(account_id, "x", needs_setup=True),
}


@pytest_asyncio.fixture
async def ana(installation):
    installation.app.state.pat_repo = PersonalAccessTokenRepository(installation.sf)
    return str((await installation.provider.create_user("ana@example.com", PASSWORD)).id)


async def _ask(browser):
    return await browser.post("/api/v1/auth/pats", json={"name": "n", "scopes": ["threads:read"]}, headers={"X-CSRF-Token": browser.cookies["csrf_token"]})


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ENDED)
async def test_a_token_asked_for_just_before_the_session_ends_is_not_stored_after(installation, ana, monkeypatch, how):
    create = PersonalAccessTokenRepository.create

    async def later(self, **values):
        monkeypatch.setattr(PersonalAccessTokenRepository, "create", create)
        await ENDED[how](installation, ana)
        return await create(self, **values)

    async with installation.browser() as browser:
        await sign_in(browser, "ana@example.com")
        assert (await _ask(browser)).status_code == 201
        before = await installation.rows("personal_access_tokens")
        monkeypatch.setattr(PersonalAccessTokenRepository, "create", later)
        refused = await _ask(browser)
        dead = await browser.get("/api/v1/auth/me")
        assert refused.status_code == 401
        assert how == "turned off" or refused.json()["detail"]["code"] == dead.json()["detail"]["code"]
    after = await installation.rows("personal_access_tokens")
    assert [row["id"] for row in after] == [row["id"] for row in before]


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ENDED)
async def test_a_token_that_is_being_stored_is_waited_for(installation, ana, how):
    """The other way round: the change comes second, sees the token, and ends it too where a link was made or the account turned off."""
    storing, go_on = asyncio.Event(), asyncio.Event()

    async def held(session):
        assert await installation.users.hold_account(session, ana)
        storing.set()
        await go_on.wait()

    token = asyncio.create_task(PersonalAccessTokenRepository(installation.sf).create(user_id=ana, name="n", scopes=[], token_digest="d", admit=held))
    await asyncio.wait_for(storing.wait(), 10)
    change = asyncio.create_task(ENDED[how](installation, ana))
    await asyncio.sleep(0.4)
    assert not change.done()
    go_on.set()
    await asyncio.wait_for(asyncio.gather(token, change), 20)
    (row,) = await installation.rows("personal_access_tokens")
    assert (row["revoked_at"] is not None) == (how in ("a link was made", "turned off"))


@pytest.mark.asyncio
async def test_a_failed_question_stores_nothing(installation, ana):
    async def refuse(_session):
        raise PermissionError

    with pytest.raises(PermissionError):
        await PersonalAccessTokenRepository(installation.sf).create(user_id=ana, name="n", scopes=[], token_digest="d", admit=refuse)
    assert await installation.rows("personal_access_tokens") == []
