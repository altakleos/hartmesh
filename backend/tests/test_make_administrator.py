"""The routes that give and end the administrator role."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError
from support.account_installation import ISSUER, PASSWORD, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_people_routes import LIST, _added, _config, _signed_in
from test_people_routes import casey as casey
from test_people_routes import page as page

from app.gateway.auth import people_page
from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.login_throttle import MemoryLoginThrottleStore
from app.gateway.auth.repositories import sqlite as repository
from app.subagent_batches.identity import resolve_batch_principal

pytestmark = pytest.mark.asyncio

MAKE, TAKE = "make-administrator", "no-longer-administrator"
YOU = {"kind": "you", "name": None}


@pytest.fixture(autouse=True)
def store(monkeypatch):
    tries = MemoryLoginThrottleStore()
    monkeypatch.setattr("app.gateway.routers.auth._throttle_store", lambda _request: tries)
    monkeypatch.setattr(people_page, "ADMINISTRATORS_READY", True)
    return tries


async def _ask(browser, account, what, act_id=None, **body):
    content = json.dumps({"act_id": act_id or str(uuid4()), **body})
    return await browser.post(f"{LIST}/{account}/{what}", content=content, headers={"X-CSRF-Token": browser.cookies.get("csrf_token") or "", "Content-Type": "application/json"})


async def _change(browser, account, what, **body):
    return await _ask(browser, account, what, **{"own_password": PASSWORD, **body})


def _code(answer):
    return answer.status_code, answer.json()["detail"]["code"]


async def _everything(page):
    return [*await page.everything(), sorted(map(str, await page.installation.rows("administrator_sources")))]


async def _role(page, account):
    return next(row["system_role"] for row in await page.installation.rows("users") if row["id"] == account)


async def _sources(page, account):
    return {row["source"]: (row["by_kind"], row["by_id"]) for row in await page.installation.rows("administrator_sources") if row["account_id"] == account}


async def _acts(page, *words):
    return [(row["act"], row["account_id"], row["actor_id"], bool(row["changed"])) for row in await page.installation.rows("account_acts") if row["act"] in words]


# -- Making, and taking back ------------------------------------------------------


async def test_an_open_session_gains_and_loses_the_role_without_ending(page, casey):
    toni = await _signed_in(page)
    async with page.browser() as browser:
        assert (await sign_in(browser, "toni@example.com")).status_code == 200
        assert _code(await browser.get(LIST)) == (403, "not_allowed")
        made = await _change(casey, toni, MAKE)
        assert (made.status_code, made.headers["cache-control"]) == (200, "no-store"), made.text
        said = made.json()
        assert (said["act"]["act"], said["act"]["done"]) == ("made_administrator", True)
        given = said["person"]["administrator"]
        assert given == {"set_by": "here", "by": YOU, "at": given["at"]} and datetime.fromisoformat(given["at"]).tzinfo is not None
        assert said["person"]["may"] == ["turn_off", "new_link", "change_name", "no_longer_administrator"]
        assert await _sources(page, toni) == {"here": ("administrator", casey.id)}
        assert (await browser.get("/api/v1/auth/me")).json()["system_role"] == "admin"
        assert (await browser.get(LIST)).status_code == 200

        taken = await _change(casey, toni, TAKE)
        assert taken.status_code == 200 and taken.json()["person"]["administrator"] is None
        assert taken.json()["person"]["may"] == ["turn_off", "new_link", "change_name", "make_administrator"]
        assert _code(await browser.get(LIST)) == (403, "not_allowed")
        me = await browser.get("/api/v1/auth/me")
        assert (me.status_code, me.json()["system_role"]) == (200, "user"), "still signed in"
    assert await _sources(page, toni) == {}
    assert await _acts(page, "made_administrator", "no_longer_administrator") == [("made_administrator", toni, casey.id, True), ("no_longer_administrator", toni, casey.id, True)]


async def test_one_since_the_start_can_be_taken_back_by_whom_was_made_one(page, casey):
    toni = await _signed_in(page)
    assert (await _change(casey, toni, MAKE)).status_code == 200
    async with page.browser() as browser:
        await page.session_of(browser, toni)
        person = await page.person(browser, casey.id)
        assert (person["administrator"]["set_by"], person["administrator"]["by"], "no_longer_administrator" in person["may"]) == ("start", None, True)
        assert (await _change(browser, casey.id, TAKE)).status_code == 200
    assert (await _role(page, casey.id), await _sources(page, casey.id)) == ("user", {})


async def test_one_from_before_sources_were_recorded_counts_as_one_since_the_start(page, casey):
    kim = await _signed_in(page, "kim", "admin")
    await page.installation.write("DELETE FROM administrator_sources")
    assert (await page.person(casey, kim))["administrator"]["set_by"] == "start"
    assert (await _change(casey, kim, TAKE)).status_code == 200
    assert (await _role(page, kim), await _sources(page, kim)) == ("user", {})


async def test_who_made_it_last_is_named_after_an_earlier_release_took_it_away(page, casey):
    toni, kim = await _signed_in(page), await _signed_in(page, "kim", "admin")
    async with page.browser() as browser:
        await page.session_of(browser, kim)
        assert (await _change(browser, toni, MAKE)).status_code == 200
    await page.installation.write("UPDATE users SET system_role = 'user' WHERE id = :id", id=toni)
    assert (await page.person(casey, toni))["administrator"] is None
    assert (await _change(casey, toni, MAKE)).json()["person"]["administrator"]["by"] == YOU
    assert await _sources(page, toni) == {"here": ("administrator", casey.id)}


async def test_company_accounts_need_no_password_and_the_list_s_own_stay(page):
    ana, bo = await page.company("ana", system_role="admin"), await page.company("bo")
    page.config = _config(passwords=False)
    page.config.auth.oidc.providers["sso"].admin_emails = ["ana@example.com"]
    async with page.browser() as browser:
        await page.session_of(browser, ana)
        assert (await page.person(browser, bo))["own_password_for_role"] is False
        assert (await _ask(browser, bo, MAKE)).status_code == 200
        assert (await page.person(browser, bo))["administrator"]["set_by"] == "here"
        assert (await _ask(browser, bo, TAKE)).status_code == 200
        assert (await _role(page, bo), await _sources(page, bo)) == ("user", {})
        assert (await _ask(browser, bo, MAKE)).status_code == 200
    async with page.browser() as browser:
        await page.session_of(browser, bo)
        person = await page.person(browser, ana)
        assert (person["administrator"], person["why_not"]["no_longer_administrator"]) == ({"set_by": "provider", "by": None, "at": person["administrator"]["at"]}, "set_by_provider")
        before = await _everything(page)
        assert _code(await _ask(browser, ana, TAKE)) == (409, "set_by_provider")
        assert await _everything(page) == before


async def test_turning_an_account_off_keeps_its_role_which_can_be_ended_meanwhile(page, casey):
    toni = await _signed_in(page)
    assert (await _change(casey, toni, MAKE)).status_code == 200
    assert (await page.act(casey, toni, "turn-off")).status_code == 200
    assert (await _role(page, toni), await _sources(page, toni)) == ("admin", {"here": ("administrator", casey.id)})
    assert (await page.act(casey, toni, "turn-on")).status_code == 200
    assert (await page.person(casey, toni))["administrator"]["set_by"] == "here"
    assert (await page.act(casey, toni, "turn-off")).status_code == 200
    off = await page.person(casey, toni)
    assert (off["administrator"]["set_by"], "no_longer_administrator" in off["may"]) == ("here", True)
    assert (await _change(casey, toni, TAKE)).status_code == 200
    assert (await page.act(casey, toni, "turn-on")).json()["person"]["administrator"] is None


async def test_whoever_is_off_keeps_the_role_while_nobody_else_could_administer(page):
    """Turned on again, they could come back; without the role nobody could."""
    ana, lou, kim = await page.company("ana", system_role="admin"), await _signed_in(page, "lou", "admin"), await _signed_in(page, "kim")
    page.config = _config(providers=())
    await page.off(lou, allow_no_administrator=True)
    async with page.browser() as browser:
        # Ana's session goes on, but she could not sign in again.
        await page.session_of(browser, ana)
        person, before = await page.person(browser, lou), await _everything(page)
        assert ("no_longer_administrator" in person["may"], person["why_not"].get("no_longer_administrator")) == (False, "last_administrator")
        assert _code(await _ask(browser, lou, TAKE)) == (409, "last_administrator")
        assert await _everything(page) == before
        assert (await _ask(browser, kim, MAKE)).status_code == 200
        assert "no_longer_administrator" in (await page.person(browser, lou))["may"]
        assert (await _ask(browser, lou, TAKE)).status_code == 200
    assert (await _role(page, lou), await _role(page, kim)) == ("user", "admin")


# -- Refused, and nothing is changed ----------------------------------------------


async def _never(page):
    return await _added(page)


async def _has_a_link(page):
    account = await _signed_in(page)
    await page.installation.write("UPDATE users SET password_hash = NULL WHERE id = :id", id=account)
    return account


async def _waits_for_set_up(page):
    account = await _signed_in(page)
    await page.installation.write("UPDATE users SET needs_setup = true WHERE id = :id", id=account)
    return account


async def _off(page):
    account = await _signed_in(page)
    await page.off(account)
    return account


async def _limited(page):
    account = await page.company("bo")
    await page.installation.users.limit_role(ISSUER, "sub-bo", "user")
    return account


async def _claimed(page):
    page.config = _config()
    page.config.auth.oidc.providers["sso"] = page.config.auth.oidc.providers["sso"].model_copy(update={"access_roles": {"boss": "admin"}})
    return await page.company("bo")


async def _no_way_in(page):
    page.config = _config(providers=())
    return await page.company("bo")


@pytest.mark.parametrize(
    ("somebody", "code"),
    [(_never, "not_signed_in_yet"), (_has_a_link, "not_signed_in_yet"), (_waits_for_set_up, "not_signed_in_yet"), (_off, "turned_off"), (_limited, "role_limit"), (_claimed, "claim_decides"), (_no_way_in, "cannot_sign_in")],
)
async def test_who_cannot_be_made_one(page, casey, somebody, code):
    account = await somebody(page)
    person = await page.person(casey, account)
    assert ("make_administrator" in person["may"], person["why_not"]["make_administrator"]) == (False, code)
    before = await _everything(page)
    assert _code(await _change(casey, account, MAKE)) == (409, code)
    assert await _everything(page) == before


@pytest.mark.parametrize("closed", ["company", "passwords"])
async def test_an_administrator_with_no_way_in_is_refused_as_the_page_says(page, casey, closed):
    """They have the role, and still nobody is told that it was done."""
    if closed == "company":
        account, browser = await page.company("bo", system_role="admin"), casey
        page.config = _config(providers=())
    else:
        account, browser = await _signed_in(page, role="admin"), page.browser()
        await page.session_of(browser, await page.company("ana", system_role="admin"))
        page.config = _config(passwords=False)
    person, before = await page.person(browser, account), await _everything(page)
    assert (person["administrator"], person["why_not"]["make_administrator"]) == (None, "cannot_sign_in")
    for what in (MAKE, TAKE):
        assert _code(await _change(browser, account, what)) == (409, "cannot_sign_in")
    assert await _everything(page) == before
    if browser is not casey:
        await browser.aclose()


async def test_where_the_sign_in_s_claim_decides_nobody_takes_the_role_either(page, casey):
    bo = await _claimed(page)
    await page.installation.users.record_sign_in(bo, system_role="admin", oauth_issuer=ISSUER, last_sign_in_at=datetime.now(UTC))
    person = await page.person(casey, bo)
    assert (person["administrator"]["set_by"], person["why_not"]["no_longer_administrator"]) == ("claim", "claim_decides")
    assert _code(await _change(casey, bo, TAKE)) == (409, "claim_decides")
    toni = await _signed_in(page)
    assert (await _change(casey, toni, MAKE)).status_code == 200, "a password account has no claim"


@pytest.mark.parametrize("what", [MAKE, TAKE])
async def test_not_oneself_not_somebody_unknown_and_not_the_deleted(page, casey, what):
    toni = await _signed_in(page)
    await page.installation.write("UPDATE users SET released_at = created_at WHERE id = :id", id=toni)
    before = await _everything(page)
    for account, expected in ((casey.id, (409, "self")), (str(uuid4()), (404, "not_found")), ("toni", (404, "not_found")), (toni, (404, "not_found"))):
        assert _code(await _change(casey, account, what)) == expected
    for body in ({"act_id": "1"}, {"role": "admin"}, {"own_password": 5}, {"own_password": "\ud800"}):
        refused = await _change(casey, toni, what, **body)
        assert _code(refused) == (422, "not_understood")
    assert await _everything(page) == before


async def test_the_only_one_who_can_sign_in_stays(page):
    """Whoever asks has the role and no way to sign in here again, so they do not count."""
    ana, lou = await page.company("ana", system_role="admin"), await _signed_in(page, "lou", "admin")
    page.config = _config(providers=())
    async with page.browser() as browser:
        await page.session_of(browser, ana)
        assert (await page.person(browser, lou))["why_not"]["no_longer_administrator"] == "last_administrator"
        before = await _everything(page)
        assert _code(await _ask(browser, lou, TAKE)) == (409, "last_administrator")
        assert await _everything(page) == before


@pytest.mark.parametrize("what", [MAKE, TAKE])
async def test_one_s_own_password(page, casey, store, what):
    toni = await _signed_in(page, role="user" if what == MAKE else "admin")
    assert (await page.person(casey, toni))["own_password_for_role"] is True
    before = await _everything(page)
    assert _code(await _ask(casey, toni, what)) == (403, "own_password_required")
    for _ in range(5):
        assert _code(await _ask(casey, toni, what, own_password="Wr0ng!Pass99")) == (403, "own_password_wrong")
    assert _code(await _change(casey, toni, what)) == (429, "too_many_tries")
    assert await _everything(page) == before


async def test_a_password_changed_meanwhile_proves_nothing(page, casey, monkeypatch):
    from app.gateway.routers import people

    toni, confirm = await _signed_in(page), people.confirm_own_password

    async def then_changed(*args):
        proved = await confirm(*args)
        await page.installation.write("UPDATE users SET password_hash = 'another' WHERE id = :id", id=casey.id)
        return proved

    monkeypatch.setattr(people, "confirm_own_password", then_changed)
    before = await _role(page, toni)
    assert _code(await _change(casey, toni, MAKE)) == (503, "busy")
    assert (await _role(page, toni), await _sources(page, toni), await _acts(page, "made_administrator")) == (before, {}, [])


async def test_only_an_administrator_s_own_session(page, casey):
    from app.gateway.auth.pat import generate_pat_token, pat_token_digest

    toni, kim, raw = await _signed_in(page), await _signed_in(page, "kim"), generate_pat_token()
    await page.installation.app.state.pat_repo.create(user_id=casey.id, name="mail", scopes=["threads:read"], token_digest=pat_token_digest(raw))
    async with page.browser() as browser:
        browser.headers["Authorization"] = f"Bearer {raw}"
        assert (await _change(browser, kim, MAKE)).status_code == 403
        del browser.headers["Authorization"]
        await page.session_of(browser, toni)
        assert _code(await _change(browser, kim, MAKE)) == (403, "not_allowed")
        assert _code(await _change(browser, casey.id, TAKE)) == (403, "not_allowed")
    assert await _acts(page, "made_administrator", "no_longer_administrator") == []


async def test_a_caller_demoted_during_the_request_changes_nothing(page, casey, monkeypatch):
    toni, _ = await _signed_in(page), await _signed_in(page, "kim", "admin")
    serialize, asked = repository.SQLiteUserRepository.serialize_accounts, []

    async def meanwhile(session):
        if not asked:
            asked.append(1)
            await page.installation.write("UPDATE users SET system_role = 'user' WHERE id = :id", id=casey.id)
        await serialize(session)

    monkeypatch.setattr(repository.SQLiteUserRepository, "serialize_accounts", staticmethod(meanwhile))
    assert _code(await _change(casey, toni, MAKE)) == (403, "not_allowed")
    assert asked and (await _role(page, toni), await _acts(page, "made_administrator")) == ("user", [])


# -- The same press again, and failures ---------------------------------------------


async def test_the_same_press_acts_once_and_another_one_changes_nothing(page, casey):
    toni, act_id = await _signed_in(page), str(uuid4())
    first = await _change(casey, toni, MAKE, act_id=act_id)
    assert (await _change(casey, toni, TAKE)).status_code == 200
    again = await _change(casey, toni, MAKE, act_id=act_id)
    assert (first.status_code, again.status_code, again.json()["act"]["done"]) == (200, 200, True)
    assert again.json()["person"]["administrator"] is None, "as things stand now"
    assert _code(await _change(casey, toni, TAKE, act_id=act_id)) == (409, "act_id_used")
    assert (await _change(casey, toni, TAKE)).status_code == 200, "it is so already"
    assert [act[-1] for act in await _acts(page, "made_administrator", "no_longer_administrator")] in ([True, True, False], [True, False, True], [False, True, True])


@pytest.mark.parametrize("statement", ["INSERT INTO administrator_sources", "UPDATE users SET system_role", "INSERT INTO account_acts"])
async def test_what_cannot_be_stored_changes_nothing(page, casey, statement):
    toni = await _signed_in(page)
    before = await _everything(page)
    with page.installation.failing(statement) as met:
        assert _code(await _change(casey, toni, MAKE)) == (503, "busy") and met
    assert await _everything(page) == before


async def test_a_lost_commit_is_not_known(page, casey):
    toni, engine = await _signed_in(page), page.installation.engine.sync_engine

    def lost(_connection):
        raise OperationalError("COMMIT", {}, Exception("connection lost"))

    def from_now(_connection, _cursor, statement, *_rest):
        if statement.startswith("INSERT INTO account_acts"):
            event.listen(engine, "commit", lost, once=True)

    event.listen(engine, "after_cursor_execute", from_now)
    try:
        unknown = await _change(casey, toni, MAKE)
    finally:
        event.remove(engine, "after_cursor_execute", from_now)
    assert unknown.status_code == 500 and "code" not in unknown.text


# -- At the same moment ---------------------------------------------------------------


async def test_of_two_opposite_demotions_only_one_succeeds(page, casey):
    kim = await _signed_in(page, "kim", "admin")
    pair = {casey.id: kim, kim: casey.id}
    async with page.browser() as first, page.browser() as second:
        await page.session_of(first, casey.id)
        await page.session_of(second, kim)
        for round_ in range(50):
            answers = await asyncio.gather(_change(first, kim, TAKE), _change(second, casey.id, TAKE))
            assert sorted(answer.status_code for answer in answers) == [200, 403], (round_, [answer.text for answer in answers])
            left = [account for account in pair if await _role(page, account) == "admin"]
            assert len(left) == 1, round_
            winner = first if left == [casey.id] else second
            assert (await _change(winner, pair[left[0]], MAKE)).status_code == 200


async def _limit(page, account):
    return await page.installation.users.limit_role(ISSUER, "sub-bo", "user")


async def _refuse(page, account):
    return await page.off(account)


async def _delete(page, account):
    """What of a deletion this act can meet: the lock, and the account that is gone after it."""
    async with page.installation.sf() as session:
        await repository.SQLiteUserRepository.serialize_accounts(session)
        await session.execute(text("UPDATE users SET released_at = created_at WHERE id = :id"), {"id": account})
        await session.commit()


async def _make_a_link(page, account):
    from app.gateway.auth import password_links

    async with page.installation.sf() as session, session.begin():
        await password_links.make(session, account, kind=password_links.NEW, actor=OPERATOR, today=datetime.now(UTC).date())


@pytest.mark.parametrize(
    ("beside", "company", "codes"),
    [(_limit, True, {"role_limit"}), (_refuse, False, {"turned_off"}), (_delete, False, {"not_found"}), (_make_a_link, False, {"not_signed_in_yet"})],
    ids=["limited", "turned off", "deleted", "given a link"],
)
async def test_whoever_is_first_counts(page, casey, beside, company, codes):
    account = await page.company("bo") if company else await _signed_in(page)
    made, other = await asyncio.gather(_change(casey, account, MAKE), beside(page, account), return_exceptions=True)
    assert not isinstance(made, Exception) and not isinstance(other, Exception), (made, other)
    assert made.status_code == 200 or made.json()["detail"]["code"] in codes, made.text
    if beside is _limit:
        assert (await _role(page, account), await _sources(page, account)) == ("user", {})
    else:
        assert (await _role(page, account) == "admin") == bool(await _sources(page, account)) == (made.status_code == 200)


# -- What is running --------------------------------------------------------------------


async def test_a_batch_bound_to_the_session_stops_and_an_ordinary_one_runs_as_user(page, casey, monkeypatch):
    monkeypatch.setattr("app.subagent_batches.identity.account_refusal", lambda _user: None)
    toni = await _signed_in(page, role="admin")
    session_bound = {"token_version": 0, "system_role": "admin", "oauth_provider": None, "oauth_id": None}
    spec = {"user_role": "user", "oauth_provider": None, "oauth_id": None}
    load = page.installation.users.get_user_by_id

    async def principal(scope, **said):
        monkeypatch.setattr("app.subagent_batches.identity.known_agent_batch_scope", lambda _spec: SimpleNamespace(**session_bound) if scope else None)
        monkeypatch.setattr("app.subagent_batches.identity.is_ordinary_batch_spec", lambda _spec: True)
        return await resolve_batch_principal({"id": "1", "user_id": toni, "execution_spec": {**spec, **said}}, load_user=load)

    assert (await principal(True)).role == "admin"
    assert (await _change(casey, toni, TAKE)).status_code == 200
    with pytest.raises(PermissionError):
        await principal(True)
    with pytest.raises(PermissionError):
        await principal(False, user_role="admin")
    assert (await principal(False)).role == "user"


# -- Not open yet ------------------------------------------------------------------------


async def test_while_it_is_closed_nothing_of_it_is_there(page, casey, monkeypatch):
    toni = await _signed_in(page)
    assert (await _change(casey, toni, MAKE)).status_code == 200
    monkeypatch.setattr(people_page, "ADMINISTRATORS_READY", False)
    person = await page.person(casey, toni)
    assert (person["administrator"], person["may"], person["why_not"]) == ({"set_by": None}, ["turn_off", "new_link", "change_name"], {}) and "own_password_for_role" not in person
    before, unknown = await _everything(page), await casey.get("/api/v1/no-such-thing")
    for what in (MAKE, TAKE):
        closed = await _change(casey, toni, what)
        assert (closed.status_code, closed.content) == (404, unknown.content)
    assert await _everything(page) == before
    assert "ADMINISTRATORS_READY = True\n" in Path(people_page.__file__).read_text(encoding="utf-8")
