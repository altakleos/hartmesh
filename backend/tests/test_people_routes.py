"""The page "People": what it reads, and turning an account off and on, on both databases through the Gateway's own routes."""

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from support.account_installation import ISSUER, PASSWORD, set_up, sign_in
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation

from app.gateway.auth import account_acts, create_access_token, people_list, people_page
from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.local_accounts import add_local_account
from app.gateway.auth.models import User
from app.gateway.auth.repositories import sqlite as repository
from deerflow.config.app_config import AppConfig
from deerflow.config.paths import Paths
from deerflow.persistence.personal_access_tokens import PersonalAccessTokenRepository
from deerflow.persistence.user.access import AccountActRow, DisabledIdentityRow
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio

LIST = "/api/v1/people"
ON = {
    "name": None,
    "you": False,
    "sign_in": "password",
    "state": "on",
    "not_signed_in_yet": False,
    "group": "on",
    "last_sign_in_at": None,
    "long_silent": False,
    "administrator": None,
    "last_change": None,
    "synths": None,
    "work": None,
    "link": None,
    "own_password": False,
    "may": ["turn_off", "new_link", "change_name"],
    "why_not": {},
    "delete_loses": None,
}
OPERATOR_SAID = {"kind": "provider", "name": None}
SINCE_THE_START = {"set_by": "start", "by": None, "at": "a time"}


def _config(*, passwords=True, providers=("sso",), agents=False, create=True):
    provider = {"display_name": "Example ID", "issuer": ISSUER, "client_id": "page", "auto_create_users": create}
    return AppConfig.model_validate(
        {
            "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
            "agents_api": {"enabled": agents},
            "auth": {"local": {"enabled": passwords}, "oidc": {"enabled": bool(providers), "providers": {name: provider for name in providers}}},
        }
    )


@pytest_asyncio.fixture
async def page(installation, monkeypatch, tmp_path):
    from app.gateway import deps
    from app.gateway.account_data import delete

    here = SimpleNamespace(config=_config())
    monkeypatch.setattr(delete, "get_paths", lambda: Paths(tmp_path))
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: here.config)
    installation.app.dependency_overrides[deps.get_config] = lambda: here.config
    monkeypatch.setattr(people_page, "PEOPLE_PAGE_READY", True)
    installation.app.state.pat_repo = PersonalAccessTokenRepository(installation.sf)

    async def ask(browser, path=LIST, **query):
        answer = await browser.get(path, params=query)
        assert (answer.status_code, answer.headers["cache-control"]) == (200, "no-store"), answer.text
        return answer.json()

    async def act(browser, account, what, act_id=None):
        return await browser.post(f"{LIST}/{account}/{what}", json={"act_id": act_id or str(uuid4())}, headers={"X-CSRF-Token": browser.cookies.get("csrf_token") or ""})

    async def person(browser, account):
        return people_list.person_in(await ask(browser), str(account))

    async def session_of(browser, account):
        stored = await installation.users.get_user_by_id(str(account))
        browser.cookies.set("access_token", create_access_token(str(account), token_version=stored.token_version))
        browser.cookies.set("csrf_token", "csrf")

    async def company(name, **values):
        given = {"email": f"{name}@example.com", "display_name": f"{name.title()} Example", "oauth_provider": "sso", "oauth_id": f"sub-{name}", "oauth_issuer": ISSUER, "last_sign_in_at": datetime.now(UTC), **values}
        return str((await installation.users.create_user(User(**given))).id)

    async def everything():
        """What an act could change, to compare before and after a refusal."""
        return [sorted(map(str, await installation.rows(table))) for table in ("users", "disabled_identities", "role_limits", "account_acts", "account_work", "identity_holds", "personal_access_tokens")]

    async def off(account, **options):
        return await installation.users.disable_identity(*(await _identity(installation, account)), actor=OPERATOR, **options)

    here.__dict__.update(ask=ask, act=act, person=person, session_of=session_of, company=company, everything=everything, off=off)
    here.browser, here.installation = installation.browser, installation
    return here


@pytest_asyncio.fixture
async def casey(page):
    """An administrator with a password, at the page."""
    async with page.browser() as browser:
        answer = await set_up(browser, "casey@example.com")
        browser.id = answer.json()["id"]
        yield browser


async def _identity(installation, account):
    user = await installation.users.get_user_by_id(str(account))
    return (user.oauth_issuer, user.oauth_id) if user.oauth_id else account_acts.local_identity(account)


async def _added(page, name="toni", by=OPERATOR):
    return str((await add_local_account(page.installation.provider, f"{name}@example.com", added_by=by)).user.id)


async def _signed_in(page, name="toni", role="user"):
    account = str((await page.installation.provider.create_user(f"{name}@example.com", PASSWORD, system_role=role)).id)
    await page.installation.write("UPDATE users SET last_sign_in_at = created_at WHERE id = :id", id=account)
    return account


def _is_time(value):
    return isinstance(value, str) and datetime.fromisoformat(value).utcoffset() == timedelta(0)


def _about_role(person):
    """Take out what is said of changing the role: the act that may be done, or why none may; nothing of oneself."""
    words = ("make_administrator", "no_longer_administrator")
    said = [word for word in words if word in person["may"]] + [person["why_not"][word] for word in words if word in person["why_not"]]
    person["may"] = [act for act in person["may"] if act not in words]
    person["why_not"] = {act: why for act, why in person["why_not"].items() if act not in words}
    assert type(person.pop("own_password_for_role")) is bool
    return said


def _compare(person, account, email, *, role="make_administrator", **said):
    """The whole person: every field, with the times checked for their form."""
    person = json.loads(json.dumps(person))
    assert _about_role(person) == ([role] if role else [])
    for path in ("last_sign_in_at", "last_change.at", "came.at", "administrator.at"):
        *inside, key = path.split(".")
        holder = person[inside[0]] if inside else person
        if holder is not None and holder[key] is not None:
            assert _is_time(holder[key]), (path, holder[key])
            holder[key] = "a time"
    assert person == {"id": account, "email": email, **ON, "came": {"how": "here", "by": None, "at": "a time"}, **said}


# -- What the page reads, one account for each state ---------------------------


async def test_oneself_and_somebody_who_is_on(page, casey):
    _compare(await page.person(casey, casey.id), casey.id, "casey@example.com", you=True, last_sign_in_at="a time", administrator=SINCE_THE_START, may=[], why_not={"turn_off": "self_only_administrator"}, role=None)
    toni = await _added(page, by=account_acts.administrator(casey.id))
    await page.installation.write("UPDATE users SET display_name = '  Toni Carter ', last_sign_in_at = created_at WHERE id = :id", id=toni)
    came = {"how": "added", "by": {"kind": "you", "name": None}, "at": "a time"}
    _compare(await page.person(casey, toni), toni, "toni@example.com", name="Toni Carter", last_sign_in_at="a time", came=came, role="not_signed_in_yet")
    kim = await _signed_in(page, "kim", "admin")
    _compare(await page.person(casey, casey.id), casey.id, "casey@example.com", you=True, last_sign_in_at="a time", administrator=SINCE_THE_START, may=[], why_not={"turn_off": "self"}, role=None)
    async with page.browser() as other:
        await page.session_of(other, kim)
        assert (await page.person(other, toni))["came"]["by"] == {"kind": "person", "name": "casey@example.com"}, "the address where there is no name"
        await page.installation.write("UPDATE users SET display_name = 'Casey Vale' WHERE id = :id", id=casey.id)
        assert (await page.person(other, toni))["came"]["by"] == {"kind": "person", "name": "Casey Vale"}


async def test_company_accounts_on_and_silent_for_long(page, casey):
    first = {"how": "first_sign_in", "by": None, "at": "a time"}
    ana = await page.company("ana", system_role="admin")
    bo = await page.company("bo", last_sign_in_at=datetime.now(UTC) - timedelta(days=31))
    cy = await page.company("cy", last_sign_in_at=datetime.now(UTC) - timedelta(days=29))
    page.config.auth.oidc.providers["sso"].admin_emails = ["ana@example.com"]
    by_the_list = {"set_by": "provider", "by": None, "at": "a time"}
    _compare(await page.person(casey, ana), ana, "ana@example.com", name="Ana Example", sign_in="company", last_sign_in_at="a time", administrator=by_the_list, came=first, may=["turn_off"], role="set_by_provider")
    _compare(await page.person(casey, bo), bo, "bo@example.com", name="Bo Example", sign_in="company", last_sign_in_at="a time", long_silent=True, came=first, may=["turn_off"])
    _compare(await page.person(casey, cy), cy, "cy@example.com", name="Cy Example", sign_in="company", last_sign_in_at="a time", came=first, may=["turn_off"])
    page.config = _config(providers=())
    assert [(await page.person(casey, account))["administrator"] for account in (ana, bo)] == [None, None], "nobody administers without a way to sign in"
    assert (await page.person(casey, ana))["may"] == ["turn_off"]


async def test_the_only_administrator_as_another_sees_them(page):
    """Whoever looks has the role but no way to sign in here again, so they are not the one who has to stay."""
    ana = await page.company("ana", system_role="admin")
    lou = await _signed_in(page, "lou", "admin")
    page.config = _config(providers=())
    async with page.browser() as browser:
        await page.session_of(browser, ana)
        _compare(await page.person(browser, lou), lou, "lou@example.com", last_sign_in_at="a time", administrator=SINCE_THE_START, may=["new_link", "change_name"], why_not={"turn_off": "last_administrator"}, role="last_administrator")
        before = await page.everything()
        refused = await page.act(browser, lou, "turn-off")
        assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "last_administrator")
        assert await page.everything() == before


async def test_not_signed_in_yet_only_where_it_is_certain(page, casey):
    toni, old = await _added(page), await _added(page, "old")
    await page.installation.write("UPDATE users SET sign_ins_recorded = false WHERE id = :id", id=old)
    came = {"how": "added", "by": OPERATOR_SAID, "at": "a time"}
    _compare(await page.person(casey, toni), toni, "toni@example.com", not_signed_in_yet=True, group="waiting", came=came, may=["turn_off", "delete", "new_link", "change_name"], delete_loses="nothing", role="not_signed_in_yet")
    _compare(await page.person(casey, old), old, "old@example.com", came=came, role="not_signed_in_yet")
    await page.off(toni)
    row = await page.person(casey, toni)
    assert (row["not_signed_in_yet"], row["state"], row["group"]) == (True, "off", "off")


WORK = [
    ("idle", None, None),
    ("stopping", {}, {"state": "stopping", "can_retry": False, "repeated": False}),
    ("unconfirmed", {"state": "unconfirmed"}, {"state": "unconfirmed", "can_retry": True, "repeated": False}),
    ("repeated", {"state": "unconfirmed", "tries": 2}, {"state": "unconfirmed", "can_retry": True, "repeated": True}),
    ("nothing to repeat", {"state": "unconfirmed", "can_retry": False}, {"state": "unconfirmed", "can_retry": False, "repeated": False}),
]


@pytest.mark.parametrize(("values", "work"), [row[1:] for row in WORK], ids=[row[0] for row in WORK])
async def test_somebody_who_is_off(page, casey, values, work):
    toni = await _signed_in(page)
    await page.off(toni)
    if values is None:
        await page.installation.write("DELETE FROM account_work")
    for column, value in (values or {}).items():
        await page.installation.write(f"UPDATE account_work SET {column} = :value", value=value)
    change = {"act": "turned_off", "by": OPERATOR_SAID, "at": "a time"}
    _compare(
        await page.person(casey, toni), toni, "toni@example.com", state="off", group="off", last_sign_in_at="a time", last_change=change, work=work, may=["turn_on", "delete", "change_name"], delete_loses="everything", role="turned_off"
    )


async def test_who_turned_it_off_and_what_is_not_on_record(page, casey):
    toni, kim = await _signed_in(page), await _signed_in(page, "kim", "admin")
    async with page.browser() as other:
        await page.session_of(other, kim)
        assert (await page.act(other, toni, "turn-off")).status_code == 200
        assert (await page.person(other, toni))["last_change"]["by"] == {"kind": "you", "name": None}
    assert (await page.person(casey, toni))["last_change"]["by"] == {"kind": "person", "name": "kim@example.com"}
    await page.installation.write("UPDATE users SET released_at = created_at WHERE id = :id", id=kim)
    assert (await page.person(casey, toni))["last_change"]["by"] == {"kind": "gone", "name": None}
    await page.installation.write("DELETE FROM account_acts")
    assert (await page.person(casey, toni))["last_change"] is None


async def test_who_cannot_sign_in_here(page):
    ana, toni = await page.company("ana", system_role="admin"), await _signed_in(page)
    page.config = _config(passwords=False)
    async with page.browser() as browser:
        await page.session_of(browser, ana)
        _compare(await page.person(browser, toni), toni, "toni@example.com", state="cannot_sign_in", last_sign_in_at="a time", may=["delete"], delete_loses="everything", role="cannot_sign_in")
        before = await page.everything()
        for what in ("turn-off", "turn-on"):
            refused = await page.act(browser, toni, what)
            assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "cannot_sign_in")
        assert await page.everything() == before
        await page.off(toni)
        off = await page.person(browser, toni)
        assert (off["state"], off["may"]) == ("off", ["delete"]), "turning on would be refused"
        await page.installation.write("UPDATE account_work SET state = 'unconfirmed', deadline_at = 0")
        assert (await page.person(browser, toni))["work"] == {"state": "unconfirmed", "can_retry": False, "repeated": False}
        assert (await page.act(browser, toni, "turn-off")).json()["detail"]["code"] == "cannot_sign_in", "and so would trying again"


async def test_synths_are_numbers_and_never_named(page, casey):
    toni = await _signed_in(page)
    secret = "Quarterly-Whisperer"
    assert (await page.person(casey, toni))["synths"] is None
    page.config = _config(agents=True)
    page.installation.app.state.storage_spaces_enabled = True
    ids = [await _synth(page.installation, toni, sharing, status, secret) for sharing, status in (("shared", "active"), ("shared", "suspended"), ("private", "active"), ("private", "deleted"), ("private", "provisioning"))]
    assert (await page.person(casey, toni))["synths"] == {"shared": 2, "private": 2, "need_owner": 0}
    await page.off(toni)
    assert (await page.person(casey, toni))["synths"] == {"shared": 0, "private": 2, "need_owner": 2}
    answer = (await casey.get(LIST)).text
    assert not [word for word in (secret, "Reads the mail", *ids) if word in answer]
    assert (await page.person(casey, casey.id))["synths"] == {"shared": 0, "private": 0, "need_owner": 0}


async def _synth(installation, owner, sharing, status, name):
    from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceRow
    from deerflow.persistence.spaces.model import SpaceRow

    own, revision = uuid4().hex, uuid4().hex * 2
    async with installation.sf() as session, session.begin():
        session.add(SpaceRow(id=own, backing_handle=own, name="Home", custody_kind="company", mode="native"))
        session.add(AgentDefinitionRevisionRow(revision=revision, owner_id=owner, config={"description": "Reads the mail"}, soul=""))
        await session.flush()
        session.add(
            AgentInstanceRow(
                id=own,
                principal_id=f"agent:{own}",
                name=name,
                owner_id=owner,
                creator_id=owner,
                creation_id=own,
                creation_request={},
                definition_revision=revision,
                home_id=own,
                generation=1,
                status=status,
                sharing=sharing,
                owner_set_how="created",
            )
        )
    return own


async def test_seats_and_ways_to_begin(page, casey):
    assert (await page.ask(casey))["seats"] is None
    await _signed_in(page)
    gone = await _signed_in(page, "gone")
    await page.installation.write("UPDATE users SET released_at = created_at WHERE id = :id", id=gone)
    for allowed, state in ((3, "free"), (2, "full"), (1, "over")):

        async def seats(_session, allowed=allowed):
            return allowed

        page.installation.users.seats_allowed = seats
        answer = await page.ask(casey)
        assert answer["seats"] == {"in_use": 2, "allowed": allowed, "state": state}
        assert len(answer["people"]) == 2 and gone not in {person["id"] for person in answer["people"]}
    assert (answer["deleted"], answer["act"]) == ([], None)
    assert answer["begin"] == {"password": True, "company": {"name": "Example ID"}}
    for config, company in ((_config(providers=("sso", "other")), {"name": None}), (_config(providers=()), None), (_config(create=False), None)):
        page.config = config
        assert (await page.ask(casey))["begin"] == {"password": True, "company": company}


async def test_seats_and_rows_are_from_one_moment(page, casey, monkeypatch):
    """Somebody who is added while the page reads is in both or in neither."""

    async def counted(session):
        await _signed_in(page, f"p{uuid4().hex}")
        return await page.installation.users.count_seated_users(session=session)

    page.installation.users.seats_allowed = counted
    monkeypatch.setattr(page.installation.users, "_insert_user", _without_seats(page.installation.users))
    for _ in range(3):
        answer = await page.ask(casey)
        assert answer["seats"]["in_use"] == answer["seats"]["allowed"] == len(answer["people"])


def _without_seats(users):
    insert = users._insert_user

    async def body(session, user, **options):
        counting, users.seats_allowed = users.seats_allowed, None
        try:
            return await insert(session, user, **options)
        finally:
            users.seats_allowed = counting

    return body


async def test_a_hundred_people_with_as_many_queries_as_one(page, casey):
    page.config = _config(agents=True)
    page.installation.app.state.storage_spaces_enabled = True
    said = []

    def count(_connection, _cursor, statement, *_rest):
        said.append(statement)

    event.listen(page.installation.engine.sync_engine, "before_cursor_execute", count)
    try:
        await page.ask(casey, act_id=str(uuid4()))
        few = list(said)
        now = datetime.now(UTC)
        async with page.installation.sf() as session, session.begin():
            for number in range(100):
                account, subject = str(uuid4()), f"sub-{number}"
                session.add(
                    UserRow(id=account, email=f"p{number}@example.com", display_name=f"Person {number}", system_role="admin" if number % 2 else "user", oauth_provider="sso", oauth_id=subject, oauth_issuer=ISSUER, sign_ins_recorded=True)
                )
                for days in range(5):
                    session.add(AccountActRow(id=str(uuid4()), act="turned_off" if days % 2 else "turned_on", actor_kind="administrator", actor_id=casey.id, account_id=account, issuer=ISSUER, subject=subject, at=now - timedelta(days=days)))
                if number % 3 == 0:
                    session.add(DisabledIdentityRow(issuer=ISSUER, subject=subject, disabled_at=now))
        said.clear()
        answer = await page.ask(casey, act_id=str(uuid4()))
    finally:
        event.remove(page.installation.engine.sync_engine, "before_cursor_execute", count)
    assert len(answer["people"]) == 101
    assert len(said) == len(few) <= 16, said
    took = []
    for _ in range(5):
        began = time.perf_counter()
        await page.ask(casey)
        took.append(time.perf_counter() - began)
    assert min(took) < 0.3, took


# -- The acts --------------------------------------------------------------------


async def test_turning_off_and_on_is_answered_with_the_person_and_brings_everything_back(page, casey):
    toni = await _signed_in(page)
    token = await page.installation.app.state.pat_repo.create(user_id=toni, name="mail", scopes=[], token_digest="d" * 64)
    woken = []
    page.installation.app.state.account_work = SimpleNamespace(wake=lambda: woken.append(1))
    async with page.browser() as leaver:
        await sign_in(leaver, "toni@example.com")
        off, first = await page.act(casey, toni, "turn-off", act_id := str(uuid4())), woken.copy()
        assert (off.status_code, off.headers["cache-control"], first) == (200, "no-store", [1]), off.text
        assert (await leaver.get("/api/v1/auth/me")).status_code == 401
        act = off.json()["act"]
        assert _is_time(act.pop("at")) and act == {"act_id": act_id, "act": "turned_off", "done": True}
        change = {"act": "turned_off", "by": {"kind": "you", "name": None}, "at": "a time"}
        stopping = {"state": "stopping", "can_retry": False, "repeated": False}
        _compare(off.json()["person"], toni, "toni@example.com", state="off", group="off", last_sign_in_at="a time", last_change=change, work=stopping, may=["turn_on", "delete", "change_name"], delete_loses="everything", role="turned_off")
        assert off.json()["person"] == await page.person(casey, toni)
        back = await page.act(casey, toni, "turn-on")
        assert back.status_code == 200, back.text
        _compare(back.json()["person"], toni, "toni@example.com", last_sign_in_at="a time", last_change={**change, "act": "turned_on"})
        assert (await sign_in(leaver, "toni@example.com")).status_code == 200
    assert (await page.installation.app.state.pat_repo.list_for_user(toni))[0]["revoked_at"] is not None, token
    assert len(woken) == 2


async def test_what_is_already_so_changes_nothing_and_is_remembered(page, casey):
    toni = await _signed_in(page)
    await page.off(toni)
    before = await page.everything()
    again = await page.act(casey, toni, "turn-off", act_id := str(uuid4()))
    assert again.status_code == 200 and again.json()["person"]["last_change"]["by"] == OPERATOR_SAID
    after = await page.everything()
    assert [index for index, rows in enumerate(before) if rows != after[index]] == [3], "only the press is recorded"
    assert (await page.ask(casey, act_id=act_id))["act"] == again.json()["act"] and again.json()["act"]["done"] is True
    await page.act(casey, toni, "turn-on")
    on = await page.act(casey, toni, "turn-on", act_id := str(uuid4()))
    assert (on.status_code, on.json()["person"]["state"], on.json()["act"]["act_id"]) == (200, "on", act_id)
    changed = [bool(row["changed"]) for row in sorted(await page.installation.rows("account_acts"), key=lambda row: row["at"])]
    assert changed == [True, False, True, False]


async def test_trying_again_is_the_same_act_with_a_new_limit(page, casey):
    toni = await _signed_in(page)
    assert (await page.act(casey, toni, "turn-off")).status_code == 200
    said = (await page.person(casey, toni))["last_change"]
    await page.installation.write("UPDATE account_work SET state = 'unconfirmed', deadline_at = 0")
    again = (await page.act(casey, toni, "turn-off")).json()["person"]
    assert (again["work"], again["last_change"]) == ({"state": "stopping", "can_retry": False, "repeated": False}, said)
    await page.installation.write("UPDATE account_work SET state = 'unconfirmed', deadline_at = 0")
    assert (await page.person(casey, toni))["work"] == {"state": "unconfirmed", "can_retry": True, "repeated": True}


async def test_a_press_sent_twice_is_answered_again_and_not_repeated(page, casey):
    toni, act_id = await _signed_in(page), str(uuid4())
    one, two = await asyncio.gather(*(page.act(casey, toni, "turn-off", act_id) for _ in range(2)))
    assert (one.status_code, two.status_code, one.json()["act"]) == (200, 200, two.json()["act"]), (one.text, two.text)
    assert len(await page.installation.rows("account_acts")) == 1
    await page.installation.users.enable_identity(*account_acts.local_identity(toni), actor=OPERATOR)
    before = await page.everything()
    late = (await page.act(casey, toni, "turn-off", act_id)).json()
    assert (late["act"], late["person"]["state"], late["person"]["last_change"]["by"]) == (one.json()["act"], "on", OPERATOR_SAID), "answered again, not done again"
    await page.installation.write("UPDATE users SET released_at = created_at WHERE id = :id", id=toni)
    gone = await page.act(casey, toni, "turn-off", act_id)
    assert (gone.status_code, gone.json()) == (200, {"act": one.json()["act"], "person": None})
    assert (await page.everything())[1:] == before[1:]


async def test_a_press_id_cannot_be_borrowed(page, casey):
    toni, kim = await _signed_in(page), await _signed_in(page, "kim", "admin")
    done = (await page.act(casey, toni, "turn-off", act_id := str(uuid4()))).json()["act"]
    before = await page.everything()
    async with page.browser() as other:
        await page.session_of(other, kim)
        for browser, account, what in ((other, toni, "turn-off"), (casey, kim, "turn-off"), (casey, toni, "turn-on")):
            refused = await page.act(browser, account, what, act_id)
            assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "act_id_used")
        assert await page.everything() == before
        unknown = {"act": None, "done": False, "at": None}
        assert (await page.ask(other, act_id=act_id))["act"] == {"act_id": act_id, **unknown}
        assert (await page.ask(casey, act_id=act_id))["act"] == done
        never = str(uuid4())
        assert (await page.ask(casey, act_id=never))["act"] == {"act_id": never, **unknown}


async def test_one_person_with_two_accounts_goes_as_one(page, casey):
    one = await page.company("ana")
    two = await page.company("ana", email="ana.two@example.com", oauth_provider="other")
    done = await page.act(casey, one, "turn-off", act_id := str(uuid4()))
    assert done.status_code == 200, done.text
    assert [(await page.person(casey, account))["state"] for account in (one, two)] == ["off", "off"]
    assert [row["account_id"] for row in await page.installation.rows("account_acts") if row["id"] == act_id] == [one]
    await page.installation.write("UPDATE users SET released_at = created_at WHERE id = :id", id=two)
    assert (await page.person(casey, one))["may"] == ["turn_on", "delete"], "the other one was deleted, this one was not"
    on = await page.act(casey, one, "turn-on")
    assert (on.status_code, on.json()["person"]["state"]) == (200, "on"), on.text
    refused = await page.act(casey, two, "turn-on")
    assert (refused.status_code, refused.json()["detail"]["code"]) == (404, "not_found")
    assert two in await page.installation.users.list_refused_user_ids()


async def test_an_account_from_before_its_issuer_was_recorded(page, casey):
    ana = await page.company("ana", oauth_issuer=None)
    off = await page.act(casey, ana, "turn-off")
    assert (off.status_code, off.json()["person"]["state"]) == (200, "off"), off.text
    assert await page.installation.users.is_identity_disabled(ISSUER, "sub-ana"), "its next sign-in finds the refusal"
    on = await page.act(casey, ana, "turn-on", act_id := str(uuid4()))
    assert on.json()["person"]["state"] == "on"
    page.config = _config(providers=())
    before = await page.everything()
    again = await page.act(casey, ana, "turn-on", act_id)
    assert (again.status_code, again.json().get("act")) == (200, on.json()["act"]), "what was done is said before anything is asked about the account"
    borrowed = await page.act(casey, ana, "turn-off", act_id)
    assert borrowed.json()["detail"]["code"] == "act_id_used"
    assert (await page.person(casey, ana))["may"] == []
    refused = await page.act(casey, ana, "turn-off")
    assert (refused.json()["detail"]["code"], await page.everything()) == ("cannot_sign_in", before)


async def test_refusals_change_nothing(page, casey):
    gone = await _signed_in(page, "gone")
    await page.installation.write("UPDATE users SET released_at = created_at WHERE id = :id", id=gone)
    before = await page.everything()
    for account, what, status, code in (
        (casey.id, "turn-off", 409, "self"),
        (gone, "turn-off", 404, "not_found"),
        (gone, "turn-on", 404, "not_found"),
        (str(uuid4()), "turn-off", 404, "not_found"),
        ("nobody", "turn-on", 404, "not_found"),
    ):
        refused = await page.act(casey, account, what)
        assert (refused.status_code, refused.json()["detail"]["code"], refused.headers["cache-control"]) == (status, code, "no-store")
        assert set(refused.json()["detail"]) == {"code", "message"}
    refused = await page.act(casey, "%00", "turn-on")
    assert (refused.status_code, refused.json(), refused.headers["cache-control"]) == (404, {"detail": "Not found"}, "no-store")
    for body in ({}, {"act_id": "1"}, {"act_id": str(uuid4()), "more": 1}):
        assert (await casey.post(f"{LIST}/{gone}/turn-off", json=body, headers={"X-CSRF-Token": casey.cookies["csrf_token"]})).status_code == 422
    assert await page.everything() == before


async def test_two_administrators_turn_each_other_off_at_the_same_moment(page, casey):
    ids = [casey.id, await _signed_in(page, "kim", "admin")]
    async with page.browser() as first, page.browser() as second:
        for _ in range(10):
            for browser, account in zip((first, second), ids, strict=True):
                await page.session_of(browser, account)
            answers = await asyncio.gather(page.act(first, ids[1], "turn-off"), page.act(second, ids[0], "turn-off"))
            assert sorted(answer.status_code for answer in answers) == [200, 401], [answer.text for answer in answers]
            off = [row["subject"] for row in await page.installation.rows("disabled_identities")]
            assert len(off) == 1
            await page.installation.users.enable_identity(*account_acts.local_identity(off[0]), actor=OPERATOR)


# -- Certain, or not known ---------------------------------------------------------


async def test_a_lock_that_cannot_be_had_is_said_and_changes_nothing(page, casey, monkeypatch):
    toni = await _signed_in(page)
    monkeypatch.setattr(repository, "ASKED_WAIT_MS", 200)
    before = await page.everything()
    async with page.installation.sf() as session:
        await page.installation.users.serialize_accounts(session)
        for what in ("turn-off", "turn-on"):
            busy = await page.act(casey, toni, what)
            assert (busy.status_code, busy.json()["detail"]["code"]) == (503, "busy")
    assert await page.everything() == before
    for statement in ("INSERT INTO account_acts", "INSERT INTO account_work"):
        with page.installation.failing(statement) as met:
            busy = await page.act(casey, toni, "turn-off")
        assert met and (busy.status_code, busy.json()["detail"]["code"]) == (503, "busy")
        assert await page.everything() == before


async def test_no_code_once_the_commit_began(page, casey, monkeypatch, caplog):
    toni = await _signed_in(page)
    engine = page.installation.engine.sync_engine

    def lost(_connection):
        raise OperationalError("COMMIT", {"name": "toni@example.com"}, Exception("connection lost"))

    commits = []
    original = repository.account_work.begin

    async def then_lost(*args, **values):
        commits.append(1)
        event.listen(engine, "commit", lost)
        return await original(*args, **values)

    monkeypatch.setattr(repository.account_work, "begin", then_lost)
    try:
        unknown = await page.act(casey, toni, "turn-off")
    finally:
        event.remove(engine, "commit", lost)
    assert commits and unknown.status_code == 500 and "code" not in unknown.text
    monkeypatch.setattr(repository.account_work, "begin", original)

    async def unreadable(*_args, **_values):
        raise OperationalError("SELECT", {"name": "toni@example.com"}, Exception("connection lost"))

    act_id = str(uuid4())
    with monkeypatch.context() as patch:
        patch.setattr(people_list, "read", unreadable)
        unknown = await page.act(casey, toni, "turn-off", act_id)
    assert unknown.status_code == 500 and "code" not in unknown.text
    assert (await page.ask(casey, act_id=act_id))["act"]["done"] is True
    assert "OperationalError" in caplog.text and "toni@example.com" not in caplog.text


async def test_no_name_and_no_address_in_the_log(page, casey, caplog):
    caplog.set_level("DEBUG", logger="app")
    ana = await page.company("ana")
    for what in ("turn-off", "turn-off", "turn-on"):
        assert (await page.act(casey, ana, what)).status_code == 200
    await page.act(casey, casey.id, "turn-off")
    await page.ask(casey)
    said = " ".join(record.getMessage() for record in caplog.records)
    assert not [word for word in ("ana@example.com", "Ana Example", "casey@example.com") if word in said]


# -- Who may ----------------------------------------------------------------------


async def _everywhere(page, browser, account):
    return [await browser.get(LIST)] + [await page.act(browser, account, what) for what in ("turn-off", "turn-on", "delete", "let-in")]


async def test_every_answer_is_kept_nowhere(page, casey):
    csrf, answers = {"X-CSRF-Token": casey.cookies["csrf_token"]}, []
    async with page.browser() as browser:
        answers += await _everywhere(page, browser, casey.id)
        browser.headers["Authorization"] = "Bearer unknown"
        answers.append(await browser.get(LIST))
    answers += [await casey.get(LIST, params={"act_id": "1"}), await casey.post(f"{LIST}/{casey.id}/turn-off", content=b"{", headers=csrf), await casey.put(LIST, headers=csrf)]
    await page.installation.users.end_sessions(casey.id)
    answers.append(await casey.get(LIST))
    assert [answer.status_code for answer in answers] == [401, 403, 403, 403, 403, 401, 422, 422, 405, 401]
    assert {answer.headers.get("cache-control") for answer in answers} == {"no-store"}


async def test_only_an_administrators_own_session(page, casey):
    from app.gateway.auth.pat import generate_pat_token, pat_token_digest

    toni, raw = await _signed_in(page), generate_pat_token()
    await page.installation.app.state.pat_repo.create(user_id=casey.id, name="mail", scopes=["threads:read"], token_digest=pat_token_digest(raw))
    before = await page.everything()
    async with page.browser() as browser:
        assert [answer.status_code for answer in await _everywhere(page, browser, toni)] == [401, 403, 403, 403, 403], "without a cookie the write is refused as everywhere"
        browser.headers["Authorization"] = f"Bearer {raw}"
        assert [answer.status_code for answer in await _everywhere(page, browser, toni)] == [403] * 5
        del browser.headers["Authorization"]
        await page.session_of(browser, toni)
        for answer in await _everywhere(page, browser, casey.id):
            assert (answer.status_code, answer.json()["detail"]["code"]) == (403, "not_allowed")
    after = await page.everything()
    assert after[:-1] == before[:-1]


@pytest.mark.parametrize(("change", "status"), [("limited", 403), ("signed out", 401)])
async def test_a_role_lost_meanwhile_finishes_nothing(page, casey, monkeypatch, change, status):
    toni, kim = await _signed_in(page), await _signed_in(page, "kim", "admin")
    serialize = repository.SQLiteUserRepository.serialize_accounts
    asked = []

    async def meanwhile(session):
        if not asked:
            asked.append(1)
            if change == "limited":
                await page.installation.write("UPDATE users SET system_role = 'user' WHERE id = :id", id=casey.id)
            else:
                await page.installation.users.end_sessions(casey.id)
        await serialize(session)

    monkeypatch.setattr(repository.SQLiteUserRepository, "serialize_accounts", staticmethod(meanwhile))
    refused = await page.act(casey, toni, "turn-off")
    assert asked and refused.status_code == status, refused.text
    assert status == 401 or refused.json()["detail"]["code"] == "not_allowed"
    assert not await page.installation.rows("account_acts") and not await page.installation.rows("disabled_identities"), kim


async def test_the_list_asks_again_who_reads_it(page, casey, monkeypatch):
    await _signed_in(page, "kim", "admin")
    read = people_list.read

    async def meanwhile(*args, **values):
        await page.installation.write("UPDATE users SET system_role = 'user' WHERE id = :id", id=casey.id)
        return await read(*args, **values)

    monkeypatch.setattr(people_list, "read", meanwhile)
    refused = await casey.get(LIST)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (403, "not_allowed")


async def test_while_the_page_is_closed_nothing_of_it_is_there(page, casey, monkeypatch):
    toni = await _signed_in(page)
    opened = await casey.get("/api/features")
    assert opened.status_code == 200 and opened.json()["people"] is True
    async with page.browser() as browser:
        await page.session_of(browser, toni)
        assert "people" not in (await browser.get("/api/features")).json()
    monkeypatch.setattr(people_page, "PEOPLE_PAGE_READY", False)
    closed = await casey.get("/api/features")
    fields = (b'"people":true,', b'"password_links":{"news":false},')
    without = opened.content
    for field in fields:
        assert without.count(field) == 1
        without = without.replace(field, b"")
    assert closed.content == without and not {"people", "password_links"} & closed.json().keys()
    before = await page.everything()
    unknown = await casey.get("/api/v1/no-such-thing")
    csrf = {"X-CSRF-Token": casey.cookies["csrf_token"]}
    answers = [*await _everywhere(page, casey, toni), await casey.post(f"{LIST}/{toni}/turn-off", content=b"{", headers=csrf), await casey.put(LIST, headers=csrf)]
    assert {(answer.status_code, answer.content) for answer in answers} == {(404, unknown.content)}
    assert {tuple(sorted(answer.headers)) for answer in answers[:1]} == {tuple(sorted(unknown.headers))}
    assert await page.everything() == before


async def test_the_page_is_open():
    from pathlib import Path

    assert "PEOPLE_PAGE_READY = True\n" in Path(people_page.__file__).read_text(encoding="utf-8")


async def test_the_directory_answers_as_released(page, casey):
    ana, toni = await page.company("ana"), await _signed_in(page)
    await page.off(toni)
    answer = await casey.get("/api/v1/auth/users", params={"ids": [ana]})
    assert answer.content == json.dumps({"users": [{"id": ana, "email": "ana@example.com", "name": "Ana Example", "active": True}]}, separators=(",", ":")).encode()
    answer = await casey.get("/api/v1/auth/users", params={"ids": [toni]})
    assert answer.content == json.dumps({"users": [{"id": toni, "email": "toni@example.com", "name": None, "active": False}]}, separators=(",", ":")).encode()
