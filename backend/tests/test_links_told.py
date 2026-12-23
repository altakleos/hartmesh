"""What a person reads of the links made for their account, and which of them they are told about."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from support.account_installation import PASSWORD, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway.auth import account_acts, password_links, people_page
from app.gateway.auth.password_links import FIRST, NEW, RESET
from app.gateway.routers import password_links as routes
from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository
from deerflow.persistence.user.password_link import PasswordLinkRow

MINE, TOLD = "/api/v1/auth/my-links", "/api/v1/auth/my-links/told"
OWN = "My-0wn-Choice!"
NOBODY = {"kind": "gone", "name": None}


@pytest.fixture(autouse=True)
def open_door(monkeypatch):
    monkeypatch.setattr(people_page, "PEOPLE_PAGE_READY", True)


@pytest_asyncio.fixture
async def ana(installation):
    return str((await installation.provider.create_user("ana@example.com", PASSWORD)).id)


async def _link(installation, account_id, *, kind=NEW, by=account_acts.OPERATOR, made=2, used=1, ended=None, told=None, notice=False, open_until=None):
    """A link as it stands in the database; times are given in days ago."""
    now = datetime.now(UTC)
    ago = lambda days: None if days is None else now - timedelta(days=days)  # noqa: E731
    row = PasswordLinkRow(
        id=str(uuid4()),
        account_id=account_id,
        key_hash=uuid4().hex if open_until is not None else None,
        kind=kind,
        made_by_kind=by.kind,
        made_by_id=by.id,
        made_at=ago(made),
        last_day=(now + timedelta(days=5)).date(),
        ends_at=now + timedelta(days=5 if open_until is None else open_until),
        used_at=ago(used) if open_until is None and ended is None else None,
        ended_at=ago(ended),
        session_version=0,
        told_at=ago(told),
        notice_due=notice,
    )
    async with installation.sf() as session, session.begin():
        session.add(row)
    return row.id


async def _make(installation, account_id, *, kind=NEW, by=account_acts.OPERATOR):
    async with installation.sf() as session, session.begin():
        return await password_links.make(session, account_id, kind=kind, actor=by, today=datetime.now(UTC).date())


async def _use(installation, account_id, password=OWN, **values):
    made = await _make(installation, account_id, **values)
    async with installation.browser() as browser:
        assert (await browser.post("/api/v1/auth/links/choose", json={"key": made.key, "password": password})).status_code == 200
        return made.id, dict(browser.cookies)


def _browser(installation, cookies):
    browser = installation.browser()
    browser.cookies.update(cookies)
    browser.headers["x-csrf-token"] = cookies["csrf_token"]
    return browser


async def _signed_in(installation, name="ana", password=PASSWORD):
    async with installation.browser() as browser:
        assert (await sign_in(browser, f"{name}@example.com", password)).status_code == 200
        return dict(browser.cookies)


async def _notices(installation, cookies):
    async with _browser(installation, cookies) as browser:
        answer = await browser.get(MINE)
        assert answer.status_code == 200 and "no-store" in answer.headers["cache-control"]
        return {link["id"] for link in answer.json()["links"] if link["notice"]}


async def _ok(installation, cookies, *ids):
    async with _browser(installation, cookies) as browser:
        answer = await browser.post(TOLD, json={"ids": list(ids)})
        assert answer.status_code == 200, answer.text
        return {link["id"] for link in answer.json()["links"] if link["notice"]}


@pytest.mark.asyncio
async def test_the_list_says_who_made_each_one_and_what_became_of_it(installation, ana):
    casey, gone, nameless = [await installation.provider.create_user(f"{name}@example.com", PASSWORD, system_role="admin") for name in ("casey", "gone", "nameless")]
    await installation.write("UPDATE users SET display_name = 'Casey Dorn' WHERE id = :id", id=str(casey.id))
    await installation.write("UPDATE users SET display_name = 'casey@example.com' WHERE id = :id", id=str(nameless.id))
    await installation.write("UPDATE users SET display_name = 'Gone Gast', released_at = created_at WHERE id = :id", id=str(gone.id))
    by = lambda user: account_acts.administrator(user.id)  # noqa: E731
    expected = [
        (await _link(installation, ana, by=by(casey), made=1, used=0.5), NEW, {"kind": "person", "name": "Casey Dorn"}, "used"),
        (await _link(installation, ana, by=by(nameless), made=2, ended=1), NEW, {"kind": "person", "name": "nameless@example.com"}, "over"),
        (await _link(installation, ana, made=3, used=2, kind=RESET), RESET, {"kind": "provider", "name": None}, "used"),
        (await _link(installation, ana, by=by(gone), made=4, open_until=1), NEW, NOBODY, "open"),
        (await _link(installation, ana, by=account_acts.administrator("never-was"), made=5, ended=4), NEW, NOBODY, "over"),
        # Used within the time that counts, though made before it.
        (await _link(installation, ana, made=92, used=89, kind=FIRST), FIRST, {"kind": "provider", "name": None}, "used"),
    ]
    await _link(installation, ana, made=95, used=91)
    await _link(installation, ana, made=91, ended=89)
    await _link(installation, str(casey.id), made=1)
    async with _browser(installation, await _signed_in(installation)) as browser:
        text = (await browser.get(MINE)).text
        links = (await browser.get(MINE)).json()["links"]
    assert [(link["id"], link["kind"], link["made_by"], link["state"]) for link in links] == expected
    assert "Gone" not in text and "gone@" not in text and "key" not in text
    stored = {row["id"]: row for row in await installation.rows("password_links")}
    for link in links:
        assert link.keys() == {"id", "kind", "made_by", "made_at", "state", "used_at", "notice"}
        assert datetime.fromisoformat(link["made_at"]).tzinfo is not None
        assert (link["used_at"] is not None) == (link["state"] == "used") == (stored[link["id"]]["used_at"] is not None)


@pytest.mark.asyncio
async def test_a_link_that_ran_out_by_itself_no_longer_works_in_the_list(installation, ana):
    ran_out = await _link(installation, ana, made=9, open_until=-1)
    async with _browser(installation, await _signed_in(installation)) as browser:
        assert [(link["id"], link["state"]) for link in (await browser.get(MINE)).json()["links"]] == [(ran_out, "over")]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "link,told",
    [
        pytest.param({"kind": NEW}, True, id="a new link"),
        pytest.param({"kind": RESET}, True, id="the operator's reset"),
        pytest.param({"kind": FIRST}, False, id="the first link of the account"),
        pytest.param({"kind": NEW, "told": 0.5}, False, id="told before"),
        pytest.param({"kind": NEW, "ended": 1}, False, id="never used"),
        pytest.param({"kind": NEW, "made": 92, "used": 89}, True, id="used 89 days ago"),
        pytest.param({"kind": NEW, "made": 95, "used": 91}, False, id="used 91 days ago"),
    ],
)
async def test_whoever_signs_in_with_the_password_is_told_once(installation, ana, link, told):
    made = await _link(installation, ana, **link)
    cookies = await _signed_in(installation)
    assert await _notices(installation, cookies) == ({made} if told else set())
    if told:
        assert await _notices(installation, await _signed_in(installation)) == {made}, "until it was dismissed"
        assert await _ok(installation, cookies, made) == set()
        assert await _notices(installation, await _signed_in(installation)) == set()


@pytest.mark.asyncio
async def test_nobody_is_told_of_the_link_they_came_in_with(installation, ana):
    link, cookies = await _use(installation, ana)
    assert await _notices(installation, cookies) == set()
    assert await _notices(installation, await _signed_in(installation, password=OWN)) == {link}


@pytest.mark.asyncio
async def test_whoever_set_the_account_up_with_a_second_link_is_not_told_of_a_new_password(installation, ana):
    await _link(installation, ana, kind=FIRST, made=4, ended=3)
    await _link(installation, ana, made=3, used=2)
    later = await _link(installation, ana, made=2, used=1)
    # There was no password before the second link. The third one did replace a password.
    assert await _notices(installation, await _signed_in(installation)) == {later}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [NEW, FIRST])
async def test_a_stranger_who_used_one_and_pressed_ok_hides_nothing(installation, ana, kind):
    theirs, _ = await _use(installation, ana, "The-Strangers-1!", kind=kind)
    as_a_stranger = await _signed_in(installation, password="The-Strangers-1!")
    await _ok(installation, as_a_stranger, theirs)
    old = await _link(installation, ana, made=95, used=91)
    mine, cookies = await _use(installation, ana)
    assert await _notices(installation, cookies) == {theirs}
    async with _browser(installation, as_a_stranger) as browser:
        assert (await browser.post(TOLD, json={"ids": [theirs, mine, old]})).status_code == 401
    assert await _notices(installation, cookies) == {theirs}


@pytest.mark.asyncio
async def test_ok_is_for_the_links_that_were_shown_and_for_one_s_own(installation, ana):
    bo = str((await installation.provider.create_user("bo@example.com", PASSWORD)).id)
    first, second = await _link(installation, ana, made=4, used=3), await _link(installation, ana, made=2, used=1)
    of_bo, unused = await _link(installation, bo), await _link(installation, ana, ended=1)
    cookies, of_bo_s = await _signed_in(installation), await _signed_in(installation, "bo")
    assert await _notices(installation, cookies) == {first, second}
    assert await _ok(installation, cookies, first, of_bo, unused, "no such link") == {second}
    told = {row["id"]: row["told_at"] for row in await installation.rows("password_links")}
    assert told[first] is not None and told[second] is told[of_bo] is told[unused] is None
    assert await _ok(installation, cookies, first) == {second}
    assert {row["id"]: row["told_at"] for row in await installation.rows("password_links")} == told, "saying it twice changes nothing"
    assert await _notices(installation, of_bo_s) == {of_bo}


@pytest.mark.asyncio
async def test_an_ok_that_was_let_in_before_the_session_ended_dismisses_nothing(installation, ana, monkeypatch):
    """The stranger's last press arrives while the person's own link is being used."""
    theirs = await _link(installation, ana)
    as_a_stranger, hold = await _signed_in(installation), installation.users.hold_account
    waits, goes_on = asyncio.Event(), asyncio.Event()

    async def slowly(session, account_id):
        waits.set()
        await goes_on.wait()
        return await hold(session, account_id)

    monkeypatch.setattr(installation.users, "hold_account", slowly)
    async with _browser(installation, as_a_stranger) as browser:
        pressing = asyncio.create_task(browser.post(TOLD, json={"ids": [theirs]}))
        await asyncio.wait_for(waits.wait(), 10)
        _, cookies = await _use(installation, ana)
        goes_on.set()
        assert (await pressing).status_code == 401
    assert await _notices(installation, cookies) == {theirs}


@pytest.mark.asyncio
async def test_a_sign_in_that_gets_no_session_marks_nothing(installation, ana):
    await _link(installation, ana)
    user = await installation.users.get_user_by_id(ana)
    assert not await installation.users.record_local_sign_in(ana, token_version=user.token_version + 1)
    assert [row["notice_due"] for row in await installation.rows("password_links")] == [False]


@pytest.mark.asyncio
async def test_the_doors_are_shut_to_whoever_has_no_business_there(installation, ana, monkeypatch):
    ok = {"ids": [await _link(installation, ana)]}
    installation.app.state.pat_repo = PersonalAccessTokenRepository(installation.sf)
    cookies = await _signed_in(installation)
    before = sorted(map(repr, await installation.rows("password_links")))
    refusal = lambda answer: (answer.status_code, answer.json()["detail"]["code"])  # noqa: E731
    async with installation.browser() as nobody:
        assert (await nobody.get(MINE)).status_code == 401
    async with _browser(installation, cookies) as browser:
        for body in ({}, {"ids": "all"}, {"ids": []}, {"ids": [1]}, {"ids": ["x" * 65]}, {"ids": ["x"] * 501}, {**ok, "all": True}):
            assert refusal(await browser.post(TOLD, json=body)) == (422, "not_understood"), body
        for part in ("FROM password_links", "UPDATE password_links"):
            with installation.failing(part) as met:
                assert refusal(await browser.post(TOLD, json=ok)) == (503, "busy")
            assert met
        browser.headers.pop("x-csrf-token")
        assert (await browser.post(TOLD, json=ok)).status_code == 403
        browser.headers["x-csrf-token"] = cookies["csrf_token"]
        token = (await browser.post("/api/v1/auth/pats", json={"name": "script", "scopes": ["threads:read"]})).json()["token"]
        await installation.write("UPDATE users SET needs_setup = :yes WHERE id = :id", yes=True, id=ana)
        assert refusal(await browser.get(MINE)) == (403, "setup_required")
        await installation.write("UPDATE users SET needs_setup = :no, oauth_provider = 'sso', oauth_id = 'sub' WHERE id = :id", no=False, id=ana)
        monkeypatch.setattr(routes, "sign_on_only", lambda: True)
        assert refusal(await browser.get(MINE)) == refusal(await browser.post(TOLD, json=ok)) == (403, "sign_on_required")
        monkeypatch.setattr(people_page, "PEOPLE_PAGE_READY", False)
        for answer in (await browser.get(MINE), await browser.post(TOLD, json=ok)):
            assert (answer.status_code, answer.json()) == (404, {"detail": "Not Found"})
    monkeypatch.setattr(people_page, "PEOPLE_PAGE_READY", True)
    monkeypatch.setattr(routes, "sign_on_only", lambda: False)
    async with installation.browser() as script:
        assert (await script.get(MINE, headers={"authorization": f"Bearer {token}"})).status_code == 403
    assert sorted(map(repr, await installation.rows("password_links"))) == before


@pytest.mark.asyncio
async def test_without_sign_in_there_are_no_links_of_one_s_own(installation, monkeypatch):
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "1")
    async with installation.browser() as browser:
        answer = await browser.get(MINE)
    assert (answer.status_code, answer.json()["detail"]["code"]) == (403, "not_allowed")
