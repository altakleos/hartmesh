"""The two doors a person with a link stands at, without an account's session: what a browser gets."""

import logging
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
import sqlalchemy as sa
from support.account_installation import PASSWORD, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_login_throttle import _FakeRedis

from app.gateway.auth import account_acts, people_page
from app.gateway.auth import password_links as links
from app.gateway.auth.login_throttle import MemoryLoginThrottleStore, RedisLoginThrottleStore, set_login_throttle_store
from app.gateway.routers import password_links as routes
from deerflow.persistence.user.password_link import PasswordLinkRow

CHECK, CHOOSE = "/api/v1/auth/links/check", "/api/v1/auth/links/choose"
OWN = "My-0wn-Choice!"
UNKNOWN = "0" * 22


@pytest.fixture(params=["memory", "redis"])
def store(request, monkeypatch):
    chosen = MemoryLoginThrottleStore() if request.param == "memory" else RedisLoginThrottleStore("redis://unused", key_prefix="t:links", client=_FakeRedis())
    monkeypatch.setattr("app.gateway.routers.auth._throttle_store", lambda _request: chosen)
    yield chosen
    set_login_throttle_store(None)


@pytest.fixture
def open_door(monkeypatch):
    monkeypatch.setattr(people_page, "PEOPLE_PAGE_READY", True)


@pytest.fixture
def everything_said(installation, monkeypatch):
    """What any logger says, also one that hands nothing on or was switched off; our own down to the last detail."""
    said, formatter = [], logging.Formatter()

    class Listener(logging.Handler):
        def emit(self, record):
            said.extend((formatter.format(record), repr(record.__dict__)))

    listener = Listener(logging.DEBUG)
    loggers = [logging.getLogger(), *(one for one in logging.Logger.manager.loggerDict.values() if isinstance(one, logging.Logger))]
    for one in loggers:
        monkeypatch.setattr(one, "disabled", False)
        if one.name.split(".")[0] in {"app", "deerflow"}:
            monkeypatch.setattr(one, "level", logging.DEBUG)
        one.addHandler(listener)
    logging.Logger.manager._clear_cache()
    yield said
    for one in loggers:
        one.removeHandler(listener)


@pytest_asyncio.fixture
async def ana(installation, open_door):
    return str((await installation.provider.create_user("ana@example.com", PASSWORD)).id)


async def _key(installation, account_id, *, kind="new"):
    async with installation.sf() as session, session.begin():
        made = await links.make(session, account_id, kind=kind, actor=account_acts.OPERATOR, today=datetime.now(UTC).date())
    return made.key


async def _choose(browser, key, password=OWN, **values):
    return await browser.post(CHOOSE, json={"key": key, "password": password, **values})


async def _raw(browser, path, text):
    return await browser.post(path, content=text, headers={"Content-Type": "application/json"})


async def _contents(installation):
    return {table: sorted(map(repr, await installation.rows(table))) for table in ("users", "password_links", "account_acts")}


def _whole(answer):
    """Everything a browser can tell two answers apart by."""
    return answer.status_code, answer.content, {name: value for name, value in answer.headers.items() if name.lower() not in {"date", "x-trace-id"}}


@pytest.mark.asyncio
async def test_while_the_page_is_closed_nothing_is_there(installation, store):
    bo = str((await installation.provider.create_user("bo@example.com", PASSWORD)).id)
    key = await _key(installation, bo)
    before = await _contents(installation)
    async with installation.browser() as browser:
        nowhere = await browser.get("/health/nowhere")
        for answer in (await browser.post(CHECK, json={"key": key}), await _choose(browser, key), await browser.get(CHECK)):
            assert (answer.status_code, answer.content) == (404, nowhere.content)
            assert "set-cookie" not in answer.headers
    assert await _contents(installation) == before
    assert not any(route.include_in_schema for route in routes.router.routes)


@pytest.mark.asyncio
async def test_a_newcomer_looks_chooses_and_is_signed_in(installation, ana, store):
    key = await _key(installation, ana, kind="first")
    async with installation.browser() as browser:
        looked = await browser.post(CHECK, json={"key": key})
        assert looked.status_code == 200
        assert looked.json() == {"kind": "first", "address": "ana@example.com", "signed_in": None}
        assert "set-cookie" not in looked.headers and "no-store" in looked.headers["cache-control"]
        chosen = await _choose(browser, key, remember_me=False)
        assert chosen.status_code == 200 and "no-store" in chosen.headers["cache-control"]
        assert {"access_token", "csrf_token"} <= set(browser.cookies)
        assert browser.cookies["deerflow_session_persistent"] == "0"
        assert (await browser.get("/api/v1/auth/me")).json()["email"] == "ana@example.com"
    async with installation.browser() as elsewhere:
        assert (await sign_in(elsewhere, "ana@example.com", OWN)).status_code == 200
        assert (await sign_in(elsewhere, "ana@example.com", PASSWORD)).status_code == 401


@pytest.mark.asyncio
async def test_every_dead_key_gets_the_same_answer_from_both_doors(installation, ana, store):
    people = {how: str((await installation.provider.create_user(f"{how}@example.com", PASSWORD)).id) for how in ("used", "ended", "expired", "off", "released", "company")}
    keys = {"unknown": UNKNOWN, "no key at all": "not a key", **{how: await _key(installation, account) for how, account in people.items()}}
    assert await links.choose(installation.users, keys["used"], OWN)
    async with installation.sf() as session, session.begin():
        await links.end(session, people["ended"], actor=account_acts.OPERATOR)
    await installation.users.disable_identity(*account_acts.local_identity(people["off"]), actor=account_acts.OPERATOR)
    async with installation.sf() as session, session.begin():
        await session.execute(sa.update(PasswordLinkRow).where(PasswordLinkRow.account_id == people["expired"]).values(ends_at=datetime.now(UTC) - timedelta(seconds=1)))
    await installation.write("UPDATE users SET released_at = created_at WHERE id = :id", id=people["released"])
    await installation.write("UPDATE users SET oauth_provider = 'sso', oauth_id = 'sub' WHERE id = :id", id=people["company"])
    before = await _contents(installation)
    async with installation.browser() as browser:
        answers = {how: (_whole(await browser.post(CHECK, json={"key": key})), _whole(await _choose(browser, key))) for how, key in keys.items()}
        half = '{"key": "\\ud800"'
        answers["half a letter"] = (_whole(await _raw(browser, CHECK, half + "}")), _whole(await _raw(browser, CHOOSE, f'{half}, "password": "{OWN}"}}')))
    first = answers["unknown"][0]
    assert first[0] == 410 and b'"link_dead"' in first[1]
    assert "set-cookie" not in first[2] and "no-store" in first[2]["cache-control"]
    assert all(answer == (first, first) for answer in answers.values()), answers
    assert await _contents(installation) == before


@pytest.mark.asyncio
async def test_a_request_that_is_not_understood_never_comes_back(installation, ana, store):
    key = await _key(installation, ana)
    before = await _contents(installation)
    async with installation.browser() as browser:
        refused = {
            "too short": await _choose(browser, key, "S3cret!"),
            "common": await _choose(browser, key, "password123"),
            "not text": await _choose(browser, key, ["S3cret-In-A-List"]),
            "more": await _choose(browser, key, more="S3cret-Extra"),
            "no key": await browser.post(CHOOSE, json={"password": OWN}),
            "no json": await _raw(browser, CHOOSE, f'{{"key": "{key}", "password": "{OWN}'),
            "said to be something else": await browser.post(CHOOSE, content=f'{{"key": "{key}", "password": "{OWN}"}}', headers={"Content-Type": "text/plain"}),
            "half a letter": await _raw(browser, CHOOSE, f'{{"key": "{key}", "password": "{OWN}\\ud800"}}'),
            "check, not text": await browser.post(CHECK, json={"key": [key]}),
            "check, more": await browser.post(CHECK, json={"key": key, "password": OWN}),
        }
    codes = {name: answer.json()["detail"]["code"] for name, answer in refused.items()}
    assert codes == {**dict.fromkeys(refused, "not_understood"), "too short": "password_too_short", "common": "password_too_common"}
    for name, answer in refused.items():
        assert answer.status_code == 422, name
        assert "set-cookie" not in answer.headers and "no-store" in answer.headers["cache-control"], name
        assert not any(secret in answer.text for secret in (key, OWN, "S3cret", "password123")), name
    assert await _contents(installation) == before


@pytest.mark.asyncio
async def test_somebody_who_is_signed_in_is_named_and_keeps_their_session(installation, ana, store):
    bo = await installation.provider.create_user("bo@example.com", PASSWORD)
    await installation.write("UPDATE users SET display_name = 'Bo Berg' WHERE id = :id", id=str(bo.id))
    key = await _key(installation, ana)
    before = await _contents(installation)
    async with installation.browser() as browser:
        await sign_in(browser, "bo@example.com")
        after_sign_in, cookies = await _contents(installation), dict(browser.cookies)
        assert after_sign_in["password_links"] == before["password_links"]
        looked = await browser.post(CHECK, json={"key": key})
        assert looked.json() == {"kind": "new", "address": "ana@example.com", "signed_in": {"name": "Bo Berg", "address": "bo@example.com"}}
        refused = await _choose(browser, key)
        assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "signed_in_as_other")
        assert "set-cookie" not in looked.headers and "set-cookie" not in refused.headers
        assert dict(browser.cookies) == cookies
        assert await _contents(installation) == after_sign_in
        # Also while their own set-up waits, which allows them nearly nothing else.
        await installation.write("UPDATE users SET needs_setup = :yes WHERE id = :id", yes=True, id=str(bo.id))
        assert (await _choose(browser, key)).status_code == 409
        assert (await browser.post("/api/v1/auth/logout")).status_code == 200
        assert (await _choose(browser, key)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("stale", ["rubbish", "ended session", "turned off"])
async def test_a_cookie_that_is_no_longer_good_is_nobody(installation, ana, store, stale):
    bo = str((await installation.provider.create_user("bo@example.com", PASSWORD)).id)
    async with installation.browser() as browser:
        if stale == "rubbish":
            browser.cookies.set("access_token", "rubbish")
        else:
            await sign_in(browser, "ana@example.com" if stale == "ended session" else "bo@example.com")
        if stale == "turned off":
            await installation.users.disable_identity(*account_acts.local_identity(bo), actor=account_acts.OPERATOR)
        key = await _key(installation, ana)
        assert (await browser.post(CHECK, json={"key": key})).json()["signed_in"] is None
        assert (await _choose(browser, key)).status_code == 200


@pytest.mark.asyncio
async def test_a_page_from_elsewhere_can_do_neither(installation, ana, store):
    key = await _key(installation, ana)
    before = await _contents(installation)
    async with installation.browser() as browser:
        browser.headers["origin"] = "https://elsewhere.example"
        assert (await browser.post(CHECK, json={"key": key})).status_code == 403
        assert (await _choose(browser, key)).status_code == 403
        browser.headers["origin"] = "http://installation.test"
        assert (await browser.post(CHECK, json={"key": key})).status_code == 200
    assert await _contents(installation) == before


@pytest.mark.asyncio
async def test_a_whole_office_starts_behind_one_address(installation, ana, store):
    async with installation.browser() as browser:
        for _ in range(60):
            key = await _key(installation, ana)
            for _ in range(8):
                assert (await browser.post(CHECK, json={"key": key})).status_code == 200
            assert (await _choose(browser, key, "S3cret!")).status_code == 422
        assert (await _choose(browser, key)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["looking", "choosing", "choosing too late"])
async def test_a_guesser_is_stopped_at_either_door(installation, ana, store, monkeypatch, where):
    key = await _key(installation, ana)

    async def gone(*_args):
        return None

    async with installation.browser() as browser:
        with monkeypatch.context() as patched:
            if where == "choosing too late":
                # Every time the link is there at first and gone when the password was to be stored.
                patched.setattr(links, "choose", gone)
            answers = []
            while len(answers) < 700 and 429 not in answers:
                guess = key if where == "choosing too late" else f"{len(answers):022d}"
                answers.append((await (browser.post(CHECK, json={"key": guess}) if where == "looking" else _choose(browser, guess))).status_code)
        assert set(answers[:-1]) == {410} and answers[-1] == 429
        assert len(answers) > 50, "it is the number of tries that counts, not how many keys"
        for answer in (await browser.post(CHECK, json={"key": key}), await _choose(browser, key)):
            assert (answer.status_code, answer.json()["detail"]["code"]) == (429, "too_many_tries")
            assert "set-cookie" not in answer.headers


@pytest.mark.asyncio
async def test_an_address_that_was_locked_is_free_once_its_password_is_chosen(installation, ana, store):
    key = await _key(installation, ana)
    async with installation.browser() as browser:
        for _ in range(20):
            await sign_in(browser, "ana@example.com", "wrong")
        assert (await _choose(browser, key)).status_code == 200
        browser.cookies.clear()
        assert (await sign_in(browser, "ana@example.com", OWN)).status_code == 200


@pytest.mark.asyncio
async def test_no_log_line_holds_a_key_or_a_password_also_when_the_database_fails(installation, ana, store, monkeypatch, everything_said):
    key, hashes, hash_password = await _key(installation, ana), [], links.hash_password_async

    async def hashed(password):
        hashes.append(await hash_password(password))
        return hashes[-1]

    monkeypatch.setattr(links, "hash_password_async", hashed)
    async with installation.browser() as browser:
        for part in ("FROM users", "UPDATE users", "INSERT INTO account_acts"):
            with installation.failing(part) as met:
                answers = [await _choose(browser, key)] + ([await browser.post(CHECK, json={"key": key})] if part == "FROM users" else [])
            for answer in answers:
                assert met and (answer.status_code, answer.json()["detail"]["code"]) == (503, "busy"), part
                assert "set-cookie" not in answer.headers
        for request in (browser.post(CHECK, json={"key": key}), _choose(browser, key, "S3cret!"), browser.post(CHECK, json={"key": [key]}), _choose(browser, key), _choose(browser, key)):
            await request
    said = "\n".join(everything_said)
    assert said.count("could not be looked at") >= 4, "the failures were to be heard"
    stored = next(row["password_hash"] for row in await installation.rows("users") if row["id"] == ana)
    assert stored in hashes and len(hashes) == 3
    assert not [name for name, secret in {"key": key, "password": OWN, "weak password": "S3cret!", "hash of the key": links._digest(key), **{f"hash {n}": h for n, h in enumerate(hashes)}}.items() if secret in said]


@pytest.mark.asyncio
async def test_where_only_the_company_account_signs_in_links_open_nothing(installation, ana, store, monkeypatch):
    key = await _key(installation, ana)
    before = await _contents(installation)
    monkeypatch.setattr(routes, "sign_on_only", lambda: True)
    async with installation.browser() as browser:
        for answer in (await browser.post(CHECK, json={"key": key}), await _choose(browser, key)):
            assert (answer.status_code, answer.json()["detail"]["code"]) == (403, "sign_on_required")
    assert await _contents(installation) == before
