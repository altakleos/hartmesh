"""An administrator adds somebody with a link, makes a new link for them and corrects their name."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.exc import OperationalError
from support.account_installation import PASSWORD, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_password_link_routes import OWN, UNKNOWN, _choose
from test_password_link_routes import everything_said as everything_said
from test_people_routes import LIST, _config, _signed_in
from test_people_routes import casey as casey
from test_people_routes import page as page

from app.gateway.auth import own_password, password_links, people_page
from app.gateway.auth import people as directory
from app.gateway.auth.login_throttle import MemoryLoginThrottleStore
from app.gateway.auth.repositories import sqlite as repository
from deerflow.persistence.channel_connections import ChannelConnectionRepository, ChannelCredentialCipher
from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository

pytestmark = pytest.mark.asyncio

ADD, CHECK = "/api/v1/auth/users", "/api/v1/auth/links/check"
TODAY = datetime.now(UTC).date()
LAST_DAY = str(TODAY + timedelta(days=7))


@pytest.fixture(autouse=True)
def store(monkeypatch):
    tries = MemoryLoginThrottleStore()
    monkeypatch.setattr("app.gateway.routers.auth._throttle_store", lambda _request: tries)
    return tries


async def _post(browser, path, **body):
    return await browser.post(path, json=body, headers={"X-CSRF-Token": browser.cookies.get("csrf_token") or ""})


async def _add(browser, email="sam@example.com", **body):
    return await _post(browser, ADD, **{"email": email, "name": "Sam Example", "today": str(TODAY), **body})


async def _new_link(browser, account, **body):
    return await _post(browser, f"{LIST}/{account}/new-link", **{"act_id": str(uuid4()), "today": str(TODAY), **body})


async def _rename(browser, account, name, act_id=None):
    return await _post(browser, f"{LIST}/{account}/name", act_id=act_id or str(uuid4()), name=name)


async def _everything(page):
    return [*await page.everything(), sorted(map(str, await page.installation.rows("password_links")))]


async def _looks(page, key):
    async with page.browser() as browser:
        return (await browser.post(CHECK, json={"key": key})).status_code


async def _row(page, account):
    return next(row for row in await page.installation.rows("users") if row["id"] == account)


def _code(answer):
    return answer.status_code, answer.json()["detail"]["code"]


# -- Adding somebody ------------------------------------------------------------


async def test_somebody_is_added_with_a_link_and_gets_in(page, casey, everything_said):
    added = await _add(casey, name=" Sam\tExample \x00")
    said = added.json()
    assert (added.status_code, added.headers["cache-control"]) == (201, "no-store"), added.text
    assert said == {"id": said["id"], "address": "sam@example.com", "key": said["key"], "last_day": LAST_DAY}
    stored = await _row(page, said["id"])
    assert (stored["password_hash"], bool(stored["needs_setup"]), stored["system_role"], stored["display_name"]) == (None, False, "user", "Sam Example")
    person = await page.person(casey, said["id"])
    assert person["came"]["how"] == "added" and person["came"]["by"] == {"kind": "you", "name": None}
    assert (person["not_signed_in_yet"], person["group"], person["may"], person["own_password"]) == (True, "waiting", ["turn_off", "delete", "new_link", "change_name"], False)
    assert person["link"] == {"kind": "first", "state": "open", "last_day": LAST_DAY, "by": {"kind": "you", "name": None}, "at": person["link"]["at"]}
    async with page.browser() as sam:
        assert (await sam.post(CHECK, json={"key": said["key"]})).json() == {"kind": "first", "address": "sam@example.com", "signed_in": None}
        assert (await _choose(sam, said["key"])).status_code == 200
        assert (await sam.get("/api/v1/auth/me")).json()["name"] == "Sam Example"
    person = await page.person(casey, said["id"])
    assert (person["link"], person["group"], person["may"]) == (None, "on", ["turn_off", "new_link", "change_name", "make_administrator"])
    acts = json.dumps(await page.installation.rows("account_acts"), default=str)
    assert [word for word in (said["key"], "Sam", "sam@") if word in acts] == []
    assert not [line for line in everything_said if said["key"] in line]


async def test_nobody_is_added_when_it_is_refused(page, casey):
    await _signed_in(page)
    before = await _everything(page)
    seats = page.installation.users.seats_allowed
    for body, expected in (
        ({"email": "TONI@example.com"}, (400, "email_already_exists")),
        ({"email": ""}, (422, "not_an_address")),
        ({"email": "sam at home"}, (422, "not_an_address")),
        ({"today": str(TODAY + timedelta(days=2))}, (422, "wrong_date")),
        ({"today": str(TODAY - timedelta(days=2))}, (422, "wrong_date")),
        ({"today": "yesterday"}, (422, "not_understood")),
        ({"today": 1790000000}, (422, "not_understood")),
        ({"system_role": "admin"}, (422, "not_understood")),
    ):
        refused = await _add(casey, **body)
        assert _code(refused) == expected, refused.text
        assert refused.headers["cache-control"] == "no-store" and "Sam" not in refused.text and "at home" not in refused.text
    # A page that was open during the update sends only the address, and shows the sentence of whatever refusal it gets.
    old_page = await _post(casey, ADD, email="sam@example.com")
    assert _code(old_page) == (409, "old_page") and "Reload" in old_page.json()["detail"]["message"]
    assert await _everything(page) == before
    page.installation.users.seats_allowed = _seats(2)
    assert _code(await _add(casey)) == (409, "no_seats_left")
    page.installation.users.seats_allowed = seats
    for statement in ("INSERT INTO users", "INSERT INTO password_links", "INSERT INTO account_acts"):
        with page.installation.failing(statement) as met:
            assert _code(await _add(casey)) == (503, "busy") and met
    page.config = _config(passwords=False)
    ana = await page.company("ana", system_role="admin")
    before = await _everything(page)
    async with page.browser() as browser:
        await page.session_of(browser, ana)
        assert _code(await _add(browser)) == (403, "sign_on_required")
    assert await _everything(page) == before


def _seats(number):
    async def allowed(_session):
        return number

    return allowed


async def test_while_the_page_is_closed_people_are_added_as_before(page, casey, monkeypatch):
    toni = await _signed_in(page)
    monkeypatch.setattr(people_page, "PEOPLE_PAGE_READY", False)
    added = await _add(casey)
    said = added.json()
    assert (added.status_code, said) == (201, {"id": said["id"], "email": "sam@example.com", "system_role": "user", "needs_setup": True, "one_time_password": said["one_time_password"]})
    assert await page.installation.rows("password_links") == []
    refused = await _add(casey, "sam at home")
    assert refused.json()["detail"][0]["loc"] == ["body", "email"] and refused.headers.get("cache-control") is None
    assert [(await _new_link(casey, toni)).status_code, (await _rename(casey, toni, "Toni")).status_code] == [404, 404]


# -- A new link -----------------------------------------------------------------


async def test_a_new_link_ends_what_was_and_leaves_the_work(page, casey, store):
    toni, raw = await _signed_in(page), "dfp_x"
    await page.installation.app.state.pat_repo.create(user_id=toni, name="mail", scopes=["threads:read"], token_digest=raw)
    await page.installation.write("UPDATE users SET needs_setup = :yes WHERE id = :id", yes=True, id=toni)
    weekly = dict(thread_id="chat", context_mode="reuse_thread", assistant_id=None, title="Weekly", prompt="Go", schedule_type="cron", schedule_spec={"cron": "0 8 * * 1"}, timezone="UTC")
    await ScheduledTaskRepository(page.installation.sf).create(task_id="weekly", user_id=toni, next_run_at=datetime.now(UTC) + timedelta(days=7), **weekly)
    chat = ChannelConnectionRepository(page.installation.sf, cipher=ChannelCredentialCipher.from_key("test"))
    await chat.upsert_connection(owner_user_id=toni, provider="slack", external_account_id="U1", workspace_id="T1")

    async def goes_on():
        return [await page.installation.rows(table) for table in ("scheduled_tasks", "channel_connections")]

    work = await goes_on()
    assert [rows[0]["status"] for rows in work] == ["enabled", "connected"]
    from app.gateway.routers import auth

    policy = await asyncio.to_thread(auth._login_throttle_policy)
    for _ in range(policy.account_max_attempts):
        await store.record_account_failure("toni@example.com", policy)
    assert await store.account_locked("toni@example.com", policy)
    async with page.browser() as browser:
        await page.session_of(browser, toni)
        made = await _new_link(casey, toni)
        assert (made.status_code, made.json()) == (200, {"key": made.json()["key"], "last_day": LAST_DAY, "instead_of_another": False}), made.text
        assert (await browser.get("/api/v1/auth/me")).status_code == 401
        assert (await sign_in(browser, "toni@example.com")).status_code == 401, "the password of before opens nothing"
    assert [row["revoked_at"] is not None for row in await page.installation.rows("personal_access_tokens")] == [True]
    assert not await store.account_locked("toni@example.com", policy)
    stored = await _row(page, toni)
    assert (stored["password_hash"], bool(stored["needs_setup"])) == (None, False)
    assert await page.installation.rows("identity_holds") == [] and await page.installation.rows("account_work") == [], "nothing of theirs is held or ended"
    assert await goes_on() == work
    person = await page.person(casey, toni)
    assert (person["state"], person["group"], person["link"]["kind"], person["link"]["state"]) == ("on", "waiting", "new", "open")
    again = await _new_link(casey, toni)
    assert again.json()["instead_of_another"] is True
    assert [await _looks(page, key) for key in (made.json()["key"], again.json()["key"])] == [410, 200]
    assert (await page.person(casey, toni))["last_change"] is None


async def test_the_same_press_makes_another_link(page, casey):
    """Its key was in the answer that was lost, and only there."""
    toni, act_id = await _signed_in(page), str(uuid4())
    one, two = await asyncio.gather(*(_new_link(casey, toni, act_id=act_id) for _ in range(2)))
    assert (one.status_code, two.status_code) == (200, 200), (one.text, two.text)
    assert sorted(answer.json()["instead_of_another"] for answer in (one, two)) == [False, True]
    assert sorted([await _looks(page, answer.json()["key"]) for answer in (one, two)]) == [200, 410]
    asked = (await page.ask(casey, act_id=act_id))["act"]
    assert (asked["act"], asked["done"]) == ("link_made", True)
    before = await _everything(page)
    kim = await _signed_in(page, "kim")
    before[0] = (await _everything(page))[0]
    assert _code(await _new_link(casey, kim, act_id=act_id)) == (409, "act_id_used")
    assert _code(await page.act(casey, toni, "turn-off", act_id)) == (409, "act_id_used")
    assert await _everything(page) == before


async def test_what_the_list_offers_is_what_the_server_does(page, casey):
    """One account of each kind; what is refused changes nothing."""
    people = {
        "a password": await _signed_in(page),
        "waits for a password": (await _add(casey)).json()["id"],
        "off": await _signed_in(page, "off"),
        "company": await page.company("ana"),
        "myself": str(casey.id),
        "deleted": await _signed_in(page, "gone"),
    }
    await page.off(people["off"])
    await page.installation.write("UPDATE users SET released_at = created_at WHERE id = :id", id=people["deleted"])
    link = {"off": (409, "turned_off"), "company": (409, "company_account"), "myself": (409, "self"), "deleted": (404, "not_found")}
    name = {"company": (409, "company_account"), "myself": (409, "self"), "deleted": (404, "not_found")}
    for who, account in people.items():
        may = person["may"] if (person := await page.person(casey, account)) else []
        for act, call, refusals in (("new_link", _new_link(casey, account), link), ("change_name", _rename(casey, account, f"{who} now"), name)):
            before = await _everything(page)
            answer = await call
            assert (act in may) == (answer.status_code == 200), (who, act, answer.text)
            if who in refusals:
                assert _code(answer) == refusals[who] and await _everything(page) == before
    for body, code in (({"today": str(TODAY + timedelta(days=2))}, "wrong_date"), ({"today": None}, "not_understood"), ({"act_id": "1"}, "not_understood"), ({"own_password": "\ud800"}, "not_understood")):
        before, content = await _everything(page), json.dumps({"act_id": str(uuid4()), "today": str(TODAY), **body})
        refused = await casey.post(f"{LIST}/{people['a password']}/new-link", content=content, headers={"X-CSRF-Token": casey.cookies["csrf_token"], "Content-Type": "application/json"})
        assert _code(refused) == (422, code) and await _everything(page) == before


async def test_where_the_company_signs_people_in_there_are_no_links(page):
    ana, toni = await page.company("ana", system_role="admin"), await _signed_in(page)
    async with page.browser() as browser:
        await page.session_of(browser, ana)
        assert (await _new_link(browser, toni)).status_code == 200
        page.config = _config(passwords=False)
        person, before = await page.person(browser, toni), await _everything(page)
        assert (person["state"], person["link"], person["may"], person["group"]) == ("cannot_sign_in", None, ["delete"], "on")
        assert _code(await _new_link(browser, toni)) == (403, "sign_on_required")
        assert _code(await _rename(browser, toni, "Toni")) == (409, "cannot_sign_in")
        assert await _everything(page) == before


async def test_how_long_a_link_is_said_to_work(page, casey):
    toni = await _signed_in(page)
    key = (await _new_link(casey, toni)).json()["key"]

    async def said():
        link = (await page.person(casey, toni))["link"]
        return link["state"], link["last_day"]

    assert await said() == ("open", LAST_DAY)
    await page.installation.write("UPDATE password_links SET last_day = :day, ends_at = :end", day=TODAY - timedelta(days=2) if page.installation.engine.dialect.name != "sqlite" else str(TODAY - timedelta(days=2)), end=_moment(page, -1))
    assert (await said(), await _looks(page, key)) == (("over", str(TODAY - timedelta(days=2))), 410)
    await _new_link(casey, toni)
    await page.off(toni)
    off = await page.person(casey, toni)
    assert (off["link"]["state"], off["link"]["last_day"], off["group"]) == ("over", None, "off"), "ended before its day"
    await page.act(casey, toni, "turn-on")
    on = await page.person(casey, toni)
    assert (on["link"]["state"], on["link"]["last_day"], on["group"]) == ("over", None, "waiting")
    assert (await _new_link(casey, toni)).json()["instead_of_another"] is False
    async with page.browser() as other:
        await page.session_of(other, await _signed_in(page, "kim", "admin"))
        assert (await page.person(other, toni))["link"]["by"] == {"kind": "person", "name": "casey@example.com"}
        await page.installation.write("UPDATE users SET released_at = created_at WHERE id = :id", id=casey.id)
        assert (await page.person(other, toni))["link"]["by"] is None
        await page.installation.write("UPDATE password_links SET made_by_kind = 'operator', made_by_id = NULL")
        assert (await page.person(other, toni))["link"]["by"] == {"kind": "provider", "name": None}


def _moment(page, days):
    moment = datetime.now(UTC) + timedelta(days=days)
    return moment if page.installation.engine.dialect.name != "sqlite" else moment.replace(tzinfo=None).isoformat(" ")


@pytest.mark.parametrize("how", ["turn-off", "new-link"])
async def test_an_access_token_asked_for_meanwhile_is_not_stored(page, casey, monkeypatch, how):
    """The request was let in; before it stores anything, the page ends the session it came with."""
    toni, create = await _signed_in(page), PersonalAccessTokenRepository.create

    async def later(self, **values):
        monkeypatch.setattr(PersonalAccessTokenRepository, "create", create)
        done = await (_new_link(casey, toni) if how == "new-link" else page.act(casey, toni, how))
        assert done.status_code == 200, done.text
        return await create(self, **values)

    async with page.browser() as browser:
        await page.session_of(browser, toni)
        assert (await _post(browser, "/api/v1/auth/pats", name="first", scopes=["threads:read"])).status_code == 201
        monkeypatch.setattr(PersonalAccessTokenRepository, "create", later)
        assert (await _post(browser, "/api/v1/auth/pats", name="second", scopes=["threads:read"])).status_code == 401
    assert [(row["name"], row["revoked_at"] is not None) for row in await page.installation.rows("personal_access_tokens")] == [("first", True)]


# -- For an administrator's account ----------------------------------------------


async def test_an_administrators_account_asks_for_ones_own_password(page, casey, store):
    kim = await _signed_in(page, "kim", "admin")
    person = await page.person(casey, kim)
    assert person["own_password"] is True and "new_link" in person["may"]
    before = await _everything(page)
    assert _code(await _new_link(casey, kim)) == (403, "own_password_required")
    for wrong in ("", "nonsense"):
        refused = await _new_link(casey, kim, own_password=wrong)
        assert _code(refused) == (403, "own_password_wrong") and await _everything(page) == before
    assert (await _new_link(casey, kim, own_password=PASSWORD)).status_code == 200
    assert (await casey.get("/api/v1/auth/me")).status_code == 200, "and the caller stays signed in"
    before = await _everything(page)
    codes = [_code(await _new_link(casey, kim, own_password="nonsense")) for _ in range(12)]
    assert codes[0] == (403, "own_password_wrong") and codes[-1] == (429, "too_many_tries")
    assert _code(await _new_link(casey, kim, own_password=PASSWORD)) == (429, "too_many_tries")
    assert await _everything(page) == before


async def test_somebody_with_the_company_account_has_no_password_to_ask_for(page, casey):
    ana, kim = await page.company("ana", system_role="admin"), await _signed_in(page, "kim", "admin")
    async with page.browser() as browser:
        await page.session_of(browser, ana)
        assert (await page.person(browser, kim))["own_password"] is False
        assert (await _new_link(browser, kim)).status_code == 200


async def _meanwhile(page, monkeypatch, statement, **values):
    """Just before the caller gets the installation's lock, somebody else changes this."""
    serialize, done = repository.SQLiteUserRepository.serialize_accounts, []

    async def first_the_other(session):
        if not done:
            done.append(1)
            await page.installation.write(statement, **values)
        await serialize(session)

    monkeypatch.setattr(repository.SQLiteUserRepository, "serialize_accounts", staticmethod(first_the_other))


async def test_somebody_made_an_administrator_a_moment_ago_counts_as_one(page, casey, monkeypatch):
    toni = await _signed_in(page)
    before = await _everything(page)
    with monkeypatch.context() as patch:
        await _meanwhile(page, patch, "UPDATE users SET system_role = 'admin' WHERE id = :id", id=toni)
        assert _code(await _new_link(casey, toni)) == (403, "own_password_required")
    assert (await _everything(page))[1:] == before[1:] and (await _row(page, toni))["password_hash"]


async def test_ones_own_password_changed_meanwhile_does_not_count(page, casey, monkeypatch):
    kim = await _signed_in(page, "kim", "admin")
    with monkeypatch.context() as patch:
        await _meanwhile(page, patch, "UPDATE users SET password_hash = 'another' WHERE id = :id", id=casey.id)
        assert _code(await _new_link(casey, kim, own_password=PASSWORD)) == (503, "busy")
    assert await page.installation.rows("password_links") == []


@pytest.mark.parametrize(("change", "status"), [("limited", 403), ("signed out", 401), ("turned off", 401)])
async def test_who_loses_the_say_while_the_password_is_checked_makes_nothing(page, casey, monkeypatch, change, status):
    kim, check = await _signed_in(page, "kim", "admin"), own_password.verify_password_async

    async def meanwhile(*args):
        right = await check(*args)
        if change == "limited":
            await page.installation.write("UPDATE users SET system_role = 'user' WHERE id = :id", id=casey.id)
        elif change == "signed out":
            await page.installation.users.end_sessions(casey.id)
        else:
            await page.off(casey.id)
        return right

    monkeypatch.setattr(own_password, "verify_password_async", meanwhile)
    refused = await _new_link(casey, kim, own_password=PASSWORD)
    assert refused.status_code == status, refused.text
    assert await page.installation.rows("password_links") == [] and (await _row(page, kim))["password_hash"]


async def test_two_administrators_make_a_link_for_each_other(page, casey):
    ids = [str(casey.id), await _signed_in(page, "kim", "admin")]
    stored = {row["id"]: row["password_hash"] for row in await page.installation.rows("users")}
    async with page.browser() as first, page.browser() as second:
        for _ in range(6):
            for browser, account in zip((first, second), ids, strict=True):
                await page.installation.write("UPDATE users SET password_hash = :hash WHERE id = :id", hash=stored[account], id=account)
                await page.session_of(browser, account)
            answers = await asyncio.gather(_new_link(first, ids[1], own_password=PASSWORD), _new_link(second, ids[0], own_password=PASSWORD))
            assert sorted(answer.status_code for answer in answers) == [200, 401], [answer.text for answer in answers]
            assert sum(row["password_hash"] is not None for row in await page.installation.rows("users")) == 1


# -- Certain, or not known, and nothing said ---------------------------------------


async def test_a_link_is_whole_or_was_never_made(page, casey, monkeypatch, everything_said):
    toni = await _signed_in(page)
    before = await _everything(page)
    for statement in ("UPDATE users", "UPDATE personal_access_tokens", "INSERT INTO password_links", "INSERT INTO account_acts"):
        with page.installation.failing(statement) as met:
            assert _code(await _new_link(casey, toni)) == (503, "busy") and met, statement
        assert await _everything(page) == before
    keys, make = [], password_links.new_key

    def noted():
        keys.append(make())
        return keys[-1]

    monkeypatch.setattr(password_links, "new_key", noted)
    original = password_links.make

    async def then_lost(session, *args, **values):
        made = await original(session, *args, **values)

        async def commit():
            session.sync_session.dispatch.before_commit(session.sync_session)
            raise OperationalError("COMMIT", {"key": made.key, "hash": password_links._digest(made.key)}, Exception("connection lost"))

        session.commit = commit
        return made

    monkeypatch.setattr(password_links, "make", then_lost)
    unknown = await _new_link(casey, toni)
    assert unknown.status_code == 500 and "code" not in unknown.text and keys
    monkeypatch.setattr(password_links, "make", original)
    keys.append((await _new_link(casey, toni)).json()["key"])
    kim = await _signed_in(page, "kim", "admin")
    await _new_link(casey, kim, own_password=OWN)
    said = [*everything_said, unknown.text, str(await page.installation.rows("account_acts"))]
    assert not [line for line in said for secret in (*keys, *map(password_links._digest, keys), OWN) if secret in line]
    assert UNKNOWN not in keys


# -- Names ----------------------------------------------------------------------


async def test_a_name_is_given_corrected_and_taken_away(page, casey):
    page.config.auth.local.allow_registration = False
    toni = await _signed_in(page)
    act_id = str(uuid4())
    named = await _rename(casey, toni, "  Zoë\tExample\x00 ", act_id)
    assert (named.status_code, named.json()["person"]["name"], named.json()["act"]["act"]) == (200, "Zoë Example", "renamed"), named.text
    assert [person["name"] for person in await directory.lookup_people(query="zoe", ids=None, limit=5)] == ["Zoë Example"]
    async with page.browser() as browser:
        await page.session_of(browser, toni)
        assert (await browser.get("/api/v1/auth/me")).json()["name"] == "Zoë Example"
        await _rename(casey, toni, "n" * 199 + " " + "n" * 50)
        assert (await browser.get("/api/v1/auth/me")).json()["name"] == "n" * 199, "and nobody was signed out"
    late = await _rename(casey, toni, "Zoë Example", act_id)
    assert (late.json()["act"], late.json()["person"]["name"]) == (named.json()["act"], "n" * 199), "answered again, not done again"
    for nothing in ("  ", None):
        assert (await _rename(casey, toni, nothing)).json()["person"]["name"] is None
    assert await directory.lookup_people(query="zoe", ids=None, limit=5) == []
    acts = [row for row in await page.installation.rows("account_acts") if row["act"] == "renamed"]
    assert sorted(bool(row["changed"]) for row in acts) == [False, True, True, True]
    assert "Zo" not in str(acts) and all(row["detail"] is None for row in acts)


async def test_half_a_letter_in_a_name_is_left_out(page, casey):
    toni = await _signed_in(page)
    body = json.dumps({"act_id": str(uuid4()), "name": "Toni \ud83d Example"})
    named = await casey.post(f"{LIST}/{toni}/name", content=body, headers={"X-CSRF-Token": casey.cookies["csrf_token"], "Content-Type": "application/json"})
    assert (named.status_code, named.json()["person"]["name"]) == (200, "Toni  Example"), named.text
    before = await _everything(page)
    for name in (1, ["Toni"], {}):
        assert _code(await _post(casey, f"{LIST}/{toni}/name", act_id=str(uuid4()), name=name)) == (422, "not_understood")
    assert _code(await _post(casey, f"{LIST}/{toni}/name", act_id=str(uuid4()))) == (422, "not_understood"), "forgetting it doesn't take the name away"
    assert await _everything(page) == before


# -- Who may --------------------------------------------------------------------


async def test_only_an_administrators_own_session_makes_links_and_names(page, casey, monkeypatch):
    toni, kim = await _signed_in(page), await _signed_in(page, "kim", "admin")
    before = await _everything(page)
    async with page.browser() as browser:
        await page.session_of(browser, toni)
        for refused in (await _add(browser), await _new_link(browser, kim), await _rename(browser, kim, "Kim")):
            assert _code(refused) == (403, "not_allowed")
    assert await _everything(page) == before
    for call in (_add, lambda browser: _new_link(browser, toni), lambda browser: _rename(browser, toni, "Toni")):
        await page.installation.write("UPDATE users SET system_role = 'admin' WHERE id = :id", id=casey.id)
        with monkeypatch.context() as patch:
            await _meanwhile(page, patch, "UPDATE users SET system_role = 'user' WHERE id = :id", id=casey.id)
            assert _code(await call(casey)) == (403, "not_allowed")
    assert (await _everything(page))[1:] == before[1:]
