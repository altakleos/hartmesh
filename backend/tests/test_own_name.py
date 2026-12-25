"""``/api/v1/auth/name``: a password account sets or clears the name it is shown by."""

import json
from uuid import uuid4

import pytest
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_links_for_people import _code, _new_link, _rename, _row, _seats
from test_links_for_people import store as store
from test_password_link_routes import _choose
from test_people_routes import _added, _signed_in
from test_people_routes import casey as casey
from test_people_routes import page as page

from app.gateway.auth import people as directory
from app.gateway.auth import repositories

pytestmark = pytest.mark.asyncio

OWN_NAME = "/api/v1/auth/name"


async def _save(browser, name, act_id=None, **more):
    body = {"act_id": act_id or str(uuid4()), "name": name, **more}
    return await browser.post(OWN_NAME, json=body, headers={"X-CSRF-Token": browser.cookies.get("csrf_token") or ""})


async def _acts(page):
    return await page.installation.rows("account_acts")


async def test_a_lone_admin_gets_a_name(page, casey):
    act_id = str(uuid4())
    saved = await _save(casey, "  Casey\tExample\x00 ", act_id)
    assert (saved.status_code, saved.json(), saved.headers["cache-control"]) == (200, {"name": "Casey Example"}, "no-store"), saved.text
    assert (await casey.get("/api/v1/auth/me")).json()["name"] == "Casey Example"
    person = await page.person(casey, casey.id)
    assert (person["name"], person["you"]) == ("Casey Example", True)
    assert [found["name"] for found in await directory.lookup_people(query=None, ids=[casey.id], limit=5)] == ["Casey Example"]
    (act,) = await _acts(page)
    assert (act["id"], act["act"], act["actor_kind"], act["actor_id"], act["account_id"], bool(act["changed"])) == (act_id, "renamed", "person", casey.id, casey.id, True)
    assert "Casey Example" not in json.dumps(act, default=str)

    # A link made afterwards says who made it.
    toni = await _signed_in(page)
    key = (await _new_link(casey, toni)).json()["key"]
    async with page.browser() as browser:
        assert (await _choose(browser, key)).status_code == 200
        (link,) = (await browser.get("/api/v1/auth/my-links")).json()["links"]
        assert link["made_by"] == {"kind": "person", "name": "Casey Example"}

    # Taken away again.
    assert (await _save(casey, "  ")).json() == {"name": None}
    assert (await _row(page, casey.id))["display_name"] is None


async def test_a_user_role_cannot_rename_others(page, casey):
    toni = await _signed_in(page)
    kim = await _added(page, "kim")
    async with page.browser() as browser:
        await page.session_of(browser, toni)
        assert (await _save(browser, "Toni Example")).json() == {"name": "Toni Example"}
        assert (await browser.get("/api/v1/auth/me")).json()["name"] == "Toni Example"
        before = await page.everything()
        for other in (kim, casey.id):
            assert _code(await _rename(browser, other, "Somebody Else")) == (403, "not_allowed")
            assert (await _save(browser, "Somebody Else", account_id=other)).status_code == 422
        assert await page.everything() == before
    assert (await _row(page, kim))["display_name"] is None


async def test_a_company_account_cannot_rename_itself(page, casey):
    ana = await page.company("ana")
    async with page.browser() as browser:
        await page.session_of(browser, ana)
        before = await page.everything()
        assert _code(await _save(browser, "Another Name")) == (409, "company_account")
        assert await page.everything() == before


async def test_own_name_validation_matches_the_people_route(page, casey):
    before = await page.everything()
    for name in ("casey@example.com", "Casey <casey@example.com>"):
        assert _code(await _save(casey, name)) == (422, "not_understood"), name
    assert await page.everything() == before
    assert (await _save(casey, "n" * 199 + " " + "n")).json() == {"name": "n" * 199}
    assert (await _save(casey, "n" * 201)).json() == {"name": "n" * 200}
    # A NUL and half a surrogate are dropped, as on the People route.
    sent = json.dumps({"act_id": str(uuid4()), "name": "Ca\ud800se\x00y"})
    headers = {"X-CSRF-Token": casey.cookies["csrf_token"], "content-type": "application/json"}
    kept = await casey.post(OWN_NAME, content=sent, headers=headers)
    assert (kept.status_code, kept.json()) == (200, {"name": "Casey"}), kept.text


async def test_a_press_sent_twice_acts_once_and_can_be_asked_about(page, casey):
    act_id = str(uuid4())

    async def asked(browser=casey, of=act_id):
        answer = await browser.get(OWN_NAME, params={"act_id": of})
        assert (answer.status_code, answer.headers["cache-control"]) == (200, "no-store"), answer.text
        return answer.json()

    assert await asked() == {"done": False, "name": None}
    assert (await _save(casey, "Casey Example", act_id)).status_code == 200
    assert await asked() == {"done": True, "name": "Casey Example"}
    await _save(casey, "Casey Later")
    late = await _save(casey, "Casey Example", act_id)
    assert (late.status_code, late.json()) == (200, {"name": "Casey Later"}), "answered again, not done again"
    assert len(await _acts(page)) == 2
    # The id of somebody else's press says nothing and does nothing.
    toni = await _signed_in(page)
    async with page.browser() as browser:
        await page.session_of(browser, toni)
        assert await asked(browser) == {"done": False, "name": None}
        assert _code(await _save(browser, "Toni", act_id)) == (409, "act_id_used")


async def test_only_in_an_own_signed_in_session(page, casey):
    from app.gateway.auth.pat import generate_pat_token, pat_token_digest

    raw = generate_pat_token()
    await page.installation.app.state.pat_repo.create(user_id=casey.id, name="mail", scopes=["threads:read"], token_digest=pat_token_digest(raw))
    before = await page.everything()
    async with page.browser() as browser:
        assert (await _save(browser, "Casey")).status_code in (401, 403)
        assert (await browser.get(OWN_NAME, params={"act_id": str(uuid4())})).status_code == 401
        browser.headers["Authorization"] = f"Bearer {raw}"
        assert [(await _save(browser, "Casey")).status_code, (await browser.get(OWN_NAME, params={"act_id": str(uuid4())})).status_code] == [403, 403]
    # Without the header that says the page itself asks.
    assert (await casey.post(OWN_NAME, json={"act_id": str(uuid4()), "name": "Casey"})).status_code == 403
    after = await page.everything()
    assert after[:-1] == before[:-1]


async def test_a_session_ended_meanwhile_changes_nothing(page, casey, monkeypatch):
    serialize = repositories.sqlite.SQLiteUserRepository.serialize_accounts
    asked = []

    async def meanwhile(session):
        if not asked:
            asked.append(1)
            await page.installation.users.end_sessions(casey.id)
        await serialize(session)

    monkeypatch.setattr(repositories.sqlite.SQLiteUserRepository, "serialize_accounts", staticmethod(meanwhile))
    assert (await _save(casey, "Casey")).status_code == 401
    assert asked and not await _acts(page) and (await _row(page, casey.id))["display_name"] is None


async def test_a_failed_write_changes_nothing_and_a_name_takes_no_seat(page, casey):
    # Refused as the commit writes, so the answer says no more than for an administrator: nobody knows.
    with page.installation.failing("INSERT INTO account_acts") as met:
        assert (await _save(casey, "Casey")).status_code == 500 and met
    assert (await _row(page, casey.id))["display_name"] is None
    page.installation.users.seats_allowed = _seats(0)
    assert (await _save(casey, "Casey")).status_code == 200, "a name takes no seat"
