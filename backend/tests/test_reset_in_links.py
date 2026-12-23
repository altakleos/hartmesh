"""The operator's reset of a password stands among the links of its account, and changes nothing else."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.exc import OperationalError
from support.account_installation import PASSWORD, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway.auth import account_acts, password_links, people_page, reset_admin
from deerflow.persistence.user.password_link import PasswordLinkRow

OWN, ANA = "My-0wn-Choice!", "ana@example.com"


@pytest_asyncio.fixture
async def ana(installation):
    return str((await installation.provider.create_user(ANA, PASSWORD, system_role="admin")).id)


@pytest.fixture
def reset(installation, monkeypatch):
    """Run the operator's command; gives the one-time passwords it wrote down."""
    written = []
    config = SimpleNamespace(auth=SimpleNamespace(local=SimpleNamespace(enabled=True)), database=None)

    async def run():
        with monkeypatch.context() as patched:
            patched.setattr("deerflow.config.get_app_config", lambda: config)
            patched.setattr("deerflow.persistence.engine.init_engine_from_config", AsyncMock())
            patched.setattr("deerflow.persistence.engine.close_engine", AsyncMock())
            patched.setattr(reset_admin, "write_initial_credentials", lambda _email, password, **_label: written.append(password))
            assert await reset_admin._run(ANA) == 0
        return written[-1]

    run.written = written
    return run


async def _links(installation):
    async with installation.sf() as session:
        return list(await session.scalars(sa.select(PasswordLinkRow).order_by(PasswordLinkRow.made_at)))


async def _finish(browser, password, own=OWN):
    """What the page ``/setup`` sends."""
    signed_in = await sign_in(browser, ANA, password)
    assert signed_in.status_code == 200 and signed_in.json()["needs_setup"] is True
    return await browser.post("/api/v1/auth/change-password", json={"current_password": password, "new_password": own, "new_email": ANA}, headers={"X-CSRF-Token": browser.cookies["csrf_token"]})


async def _make(installation, account_id):
    async with installation.sf() as session, session.begin():
        return await password_links.make(session, account_id, kind="new", actor=account_acts.OPERATOR, today=datetime.now(UTC).date())


@pytest.mark.asyncio
async def test_a_reset_and_the_set_up_after_it_are_listed_and_told(installation, ana, reset, monkeypatch):
    version = (await installation.users.get_user_by_id(ana)).token_version
    password = await reset()
    (link,) = await _links(installation)
    assert (link.account_id, link.kind, link.made_by_kind, link.made_by_id, link.key_hash) == (ana, "reset", "operator", None, None)
    assert (link.used_at, link.ended_at, link.session_version) == (None, None, version + 1)
    async with installation.sf() as session:
        assert [(own.state, own.made_by["kind"]) for own in await password_links.of_account(session, ana)] == [("open", "provider")]
    async with installation.browser() as browser:
        assert (await _finish(browser, password)).status_code == 200
        monkeypatch.setattr(people_page, "PEOPLE_PAGE_READY", True)
        (listed,) = (await browser.get("/api/v1/auth/my-links")).json()["links"]
        assert (listed["kind"], listed["state"], listed["notice"]) == ("reset", "used", False) and listed["used_at"]
        assert (await sign_in(browser, ANA, OWN)).status_code == 200
        assert [own["notice"] for own in (await browser.get("/api/v1/auth/my-links")).json()["links"]] == [True]
    # An act is something for the page about people; a reset is none of theirs.
    assert await installation.rows("account_acts") == []


@pytest.mark.asyncio
async def test_what_a_reset_replaces_is_over(installation, ana, reset):
    first = await reset()
    second = await reset()
    before, now = await _links(installation)
    assert before.ended_at is not None and before.used_at is None and now.ended_at is None
    async with installation.browser() as browser:
        assert (await sign_in(browser, ANA, first)).status_code == 401
        assert (await _finish(browser, second)).status_code == 200
    before, now = await _links(installation)
    assert before.used_at is None and now.used_at is not None


@pytest.mark.asyncio
async def test_a_newer_link_ends_a_reset_nobody_has_used(installation, ana, reset):
    password = await reset()
    made = await _make(installation, ana)
    assert made.instead_of_another is False, "there was no link that somebody could have been sent"
    assert await password_links.choose(installation.users, made.key, OWN)
    old, new = await _links(installation)
    assert (old.kind, old.used_at, new.kind) == ("reset", None, "new")
    assert old.ended_at is not None and new.used_at is not None
    async with installation.browser() as browser:
        assert (await sign_in(browser, ANA, password)).status_code == 401


@pytest.mark.asyncio
async def test_a_reset_outlives_turning_off_as_its_password_does(installation, ana, reset):
    await installation.provider.create_user("bo@example.com", PASSWORD, system_role="admin")
    password, identity = await reset(), account_acts.local_identity(ana)
    assert await installation.users.disable_identity(*identity, actor=account_acts.OPERATOR)
    assert await installation.users.enable_identity(*identity, actor=account_acts.OPERATOR)
    async with installation.browser() as browser:
        assert (await _finish(browser, password)).status_code == 200
    (link,) = await _links(installation)
    assert link.used_at is not None and link.ended_at is None


@pytest.mark.asyncio
async def test_finishing_a_set_up_brings_back_what_a_stranger_dismissed(installation, ana, reset):
    made = await _make(installation, ana)
    assert await password_links.choose(installation.users, made.key, "The-Strangers-1!")
    async with installation.sf() as session, session.begin():
        await session.execute(sa.update(PasswordLinkRow).values(told_at=datetime.now(UTC) - timedelta(minutes=1)))
    password = await reset()
    async with installation.browser() as browser:
        assert (await _finish(browser, password)).status_code == 200
    assert [(link.kind, link.notice_due) for link in await _links(installation)] == [("new", True), ("reset", False)]


@pytest.mark.asyncio
async def test_other_passwords_leave_no_trace_here(installation, ana):
    async with installation.browser() as browser:
        await sign_in(browser, ANA)
        body = {"current_password": PASSWORD, "new_password": OWN, "new_email": "ana.other@example.com"}
        assert (await browser.post("/api/v1/auth/change-password", json=body, headers={"X-CSRF-Token": browser.cookies["csrf_token"]})).status_code == 200
    assert await _links(installation) == []


@pytest.mark.asyncio
async def test_a_reset_and_its_row_are_stored_together(installation, ana, reset):
    users = await installation.rows("users")
    with installation.failing("INSERT INTO password_links") as met, pytest.raises(OperationalError):
        await reset()
    assert met and reset.written == [] and await installation.rows("users") == users
    password = await reset()
    users, links = await installation.rows("users"), await installation.rows("password_links")
    user = await installation.users.get_user_by_id(ana)
    with installation.failing("UPDATE password_links") as met, pytest.raises(OperationalError):
        await installation.provider.replace_password(user, "hash", new_email=ANA)
    assert met and await installation.rows("users") == users and await installation.rows("password_links") == links
    async with installation.browser() as browser:
        assert (await _finish(browser, password)).status_code == 200
