"""The page "People": deleting an account, and opening the sign-in of a deleted company account again."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from support.account_installation import ISSUER
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_people_routes import _added, _compare, _config, _is_time, _signed_in
from test_people_routes import casey as casey
from test_people_routes import page as page

from app.gateway.account_data import delete
from app.gateway.auth import people_list
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.spaces.service import SpaceFiles

pytestmark = pytest.mark.asyncio
YOU = {"kind": "you", "name": None}
OTHER = "https://id.example/realms/two"


async def _chat(page, account):
    async with page.installation.sf.begin() as session:
        session.add(ThreadMetaRow(thread_id=f"chat-{account}", user_id=account))


async def _waiting(page, name, **values):
    """A company account that nobody came in to."""
    return await page.company(name, last_sign_in_at=None, **values)


async def _refused(page, browser, account, what, status, code):
    before = await page.everything()
    refused = await page.act(browser, account, what)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (status, code), refused.text
    assert await page.everything() == before


def _seats(page, allowed):
    async def seats(_session):
        return allowed

    page.installation.users.seats_allowed = seats


# -- What the list offers --------------------------------------------------------


async def test_the_list_offers_to_delete_exactly_who_would_be_deleted(page, casey):
    waiting, waiting_off, used, used_off, wrote = await _added(page, "w"), await _added(page, "wo"), await _signed_in(page, "u"), await _signed_in(page, "uo"), await _added(page, "wr")
    old = await _added(page, "old")
    await page.installation.write("UPDATE users SET sign_ins_recorded = false WHERE id = :id", id=old)
    one, two = await _waiting(page, "mia"), await page.company("mia", email="mia.two@example.com", oauth_provider="other")
    issuerless = await _waiting(page, "kim", oauth_issuer=None)
    for account in (waiting_off, used_off):
        await page.off(account)
    await _chat(page, wrote)
    answer = {person["id"]: (("delete" in person["may"]), person["delete_loses"]) for person in (await page.ask(casey))["people"]}
    assert answer == {
        casey.id: (False, None),
        waiting: (True, "nothing"),
        waiting_off: (True, "nothing"),
        used: (False, None),
        used_off: (True, "everything"),
        wrote: (False, None),
        old: (False, None),
        one: (False, None),
        two: (False, None),
        issuerless: (True, "nothing"),
    }
    refusals = {casey.id: "self", used: "not_off", wrote: "has_data", old: "not_off", one: "not_off", two: "not_off"}
    for account, (offered, _loses) in answer.items():
        if offered:
            done = await page.act(casey, account, "delete")
            assert done.status_code == 200, done.text
        else:
            await _refused(page, casey, account, "delete", 409, refusals[account])


async def test_the_last_administrator_is_not_offered_and_not_deleted(page):
    """Whoever looks has the role and no way to sign in here again, so somebody else has to stay."""
    ana, lou = await page.company("ana", system_role="admin"), await _added(page, "lou")
    await page.installation.write("UPDATE users SET system_role = 'admin' WHERE id = :id", id=lou)
    page.config = _config(providers=())
    async with page.browser() as browser:
        await page.session_of(browser, ana)
        assert (await page.person(browser, lou))["delete_loses"] is None
        await _refused(page, browser, lou, "delete", 409, "last_administrator")
        await page.off(lou, allow_no_administrator=True)
        row = await page.person(browser, lou)
        assert ("turn_on" in row["may"], "delete" in row["may"], row["delete_loses"]) == (True, False, None), "it could be turned on again, and nobody else could"
        await _refused(page, browser, lou, "delete", 409, "last_administrator")


async def test_who_cannot_sign_in_here_is_deleted_in_one_step(page):
    ana, toni = await page.company("ana", system_role="admin"), await _signed_in(page)
    page.config = _config(passwords=False)
    async with page.browser() as browser:
        await page.session_of(browser, ana)
        _compare(await page.person(browser, toni), toni, "toni@example.com", state="cannot_sign_in", last_sign_in_at="a time", may=["delete"], delete_loses="everything", role="cannot_sign_in")
        assert (await page.act(browser, toni, "delete")).json()["person"] is None
        answer = await page.ask(browser)
        assert ([person["id"] for person in answer["people"]], answer["deleted"]) == ([ana], [])


# -- Deleting ----------------------------------------------------------------------


async def test_a_deleted_password_account_is_gone_from_the_page(page, casey):
    toni, woken = await _signed_in(page), []
    await page.off(toni)
    _seats(page, 2)
    page.installation.app.state.account_work = SimpleNamespace(wake=lambda: woken.append(1))
    done = await page.act(casey, toni, "delete", act_id := str(uuid4()))
    assert done.status_code == 200 and set(done.json()) == {"act", "person"} and done.json()["person"] is None and woken == [1]
    act = done.json()["act"]
    assert _is_time(act["at"]) and {**act, "at": None} == {"act_id": act_id, "act": "deleted", "done": True, "at": None}
    answer = await page.ask(casey, act_id=act_id)
    assert (answer["act"], answer["deleted"], answer["seats"]) == (act, [], {"in_use": 1, "allowed": 2, "state": "free"})
    before = await page.everything()
    again = await page.act(casey, toni, "delete", act_id)
    assert (again.status_code, again.json(), await page.everything()) == (200, done.json(), before)
    await _refused(page, casey, toni, "delete", 404, "not_found")
    for what in ("turn-off", "let-in"):
        used = await page.act(casey, toni, what, act_id)
        assert (used.status_code, used.json()["detail"]["code"]) == (409, "act_id_used")


async def test_the_same_press_twice_at_once_deletes_once(page, casey):
    toni, act_id = await _added(page), str(uuid4())
    one, two = await asyncio.gather(*(page.act(casey, toni, "delete", act_id) for _ in range(2)))
    assert (one.status_code, two.status_code, one.json()) == (200, 200, two.json())
    assert len([row for row in await page.installation.rows("account_acts") if row["act"] == "deleted"]) == 1


async def test_nobody_waits_for_a_service_to_forget_the_access(page, casey, monkeypatch):
    toni, asked, over = await _added(page), asyncio.Event(), asyncio.Event()

    async def cancel(_deletion):
        asked.set()
        await over.wait()

    monkeypatch.setattr(delete.Deletion, "cancel_connections", cancel)

    async def unreadable(*_args, **_values):
        raise OperationalError("SELECT", {}, Exception("the disk is gone"))

    monkeypatch.setattr(people_list, "read", unreadable)
    answer = await asyncio.wait_for(page.act(casey, toni, "delete"), 20)
    assert answer.status_code == 500 and "code" not in answer.json(), "deleted, and the page has to look"
    await asyncio.wait_for(asked.wait(), 5)
    over.set()


# -- Who was deleted, and letting them in -----------------------------------------


async def test_somebody_deleted_is_listed_and_let_in_with_a_new_account(page, casey):
    ana = await page.company("ana")
    await page.off(ana)
    assert (await page.act(casey, ana, "delete")).status_code == 200
    (listed,) = (await page.ask(casey))["deleted"]
    assert _is_time(listed.pop("deleted_at"))
    assert listed == {"id": ana, "name": "Ana Example", "email": "ana@example.com", "may": ["let_in"], "why_not": {}}

    done = await page.act(casey, ana, "let-in", act_id := str(uuid4()))
    assert done.status_code == 200, done.text
    new = done.json()["person"]
    assert new["id"] != ana and {**done.json()["act"], "at": None} == {"act_id": act_id, "act": "let_in", "done": True, "at": None}
    said = {"name": "Ana Example", "sign_in": "company", "not_signed_in_yet": True, "group": "waiting", "may": ["turn_off", "delete"], "delete_loses": "nothing", "role": "not_signed_in_yet"}
    _compare(new, new["id"], "ana@example.com", came={"how": "let_in", "by": YOU, "at": "a time"}, **said)
    answer = await page.ask(casey, act_id=act_id)
    assert (answer["act"], answer["deleted"], people_list.person_in(answer, new["id"])) == (done.json()["act"], [], new)

    before = await page.everything()
    again = await page.act(casey, ana, "let-in", act_id)
    assert (again.status_code, again.json(), await page.everything()) == (200, done.json(), before)
    await _refused(page, casey, ana, "let-in", 404, "not_found")
    # Deleted before they ever came: listed once, as the account they had last.
    assert (await page.act(casey, new["id"], "delete")).json()["person"] is None
    assert [(row["id"], row["name"], row["may"]) for row in (await page.ask(casey))["deleted"]] == [(new["id"], "Ana Example", ["let_in"])]
    late = await page.act(casey, ana, "let-in", act_id)
    assert (late.status_code, late.json()) == (200, {"act": done.json()["act"], "person": None})


async def test_letting_in_is_offered_only_where_it_would_succeed(page, casey):
    ana = await _waiting(page, "ana")
    assert (await page.act(casey, ana, "delete")).status_code == 200

    async def offered():
        (row,) = (await page.ask(casey))["deleted"]
        return row["may"], row["why_not"]

    _seats(page, 1)
    assert await offered() == ([], {"let_in": "no_seat"})
    await _refused(page, casey, ana, "let-in", 409, "no_seat")
    _seats(page, 3)
    assert await offered() == (["let_in"], {})
    await _added(page, "ana")
    for allowed in (2, 3):
        _seats(page, allowed)
        assert await offered() == ([], {"let_in": "address_taken"})
        await _refused(page, casey, ana, "let-in", 409, "address_taken")


async def test_where_it_is_not_sure_who_was_deleted_nothing_is_offered(page, casey):
    ana = await _waiting(page, "ana")
    assert (await page.act(casey, ana, "delete")).status_code == 200
    await page.installation.write("UPDATE users SET oauth_issuer = NULL WHERE id = :id", id=ana)
    assert [row["may"] for row in (await page.ask(casey))["deleted"]] == [["let_in"]]
    await page.installation.users.disable_identity(OTHER, "sub-ana", actor=people_list.account_acts.OPERATOR)
    assert [(row["id"], row["may"], row["why_not"]) for row in (await page.ask(casey))["deleted"]] == [(ana, [], {})]
    await _refused(page, casey, ana, "let-in", 404, "not_found")


async def test_one_person_with_two_accounts_is_listed_once_and_let_in_when_both_are_deleted(page, casey):
    one, two = await page.company("ana"), await page.company("ana", email="ana.two@example.com", oauth_provider="other")
    await page.off(one)
    assert (await page.act(casey, one, "delete")).status_code == 200
    assert [(row["id"], row["may"], row["why_not"]) for row in (await page.ask(casey))["deleted"]] == [(one, [], {})]
    await _refused(page, casey, one, "let-in", 404, "not_found")
    assert (await page.act(casey, two, "delete")).status_code == 200
    assert [(row["id"], row["email"], row["may"]) for row in (await page.ask(casey))["deleted"]] == [(two, "ana.two@example.com", ["let_in"])]
    assert (await page.act(casey, two, "let-in")).json()["person"]["email"] == "ana.two@example.com"
    assert (await page.ask(casey))["deleted"] == []


async def test_who_was_deleted_by_an_earlier_release(page, casey):
    """It took the name away and kept the address; and where only passwords are left, the list is empty."""
    ana, gone = await _waiting(page, "ana"), await _added(page, "gone")
    for account in (ana, gone):
        assert (await page.act(casey, account, "delete")).status_code == 200
    await page.installation.write("UPDATE users SET released_name = NULL")
    assert [(row["id"], row["name"], row["email"]) for row in (await page.ask(casey))["deleted"]] == [(ana, None, "ana@example.com")]
    page.config = _config(providers=())
    assert (await page.ask(casey))["deleted"] == []


# -- Certain, or not known -----------------------------------------------------------


@pytest.mark.parametrize("what", ["delete", "let-in"])
async def test_what_failed_before_the_commit_changed_nothing_and_says_so(page, casey, monkeypatch, what):
    ana = await _waiting(page, "ana")
    if what == "let-in":
        assert (await page.act(casey, ana, "delete")).status_code == 200
    before = await page.everything()
    with page.installation.failing("INSERT INTO account_acts") as met:
        busy = await page.act(casey, ana, what)
    assert met and (busy.status_code, busy.json()["detail"]["code"]) == (503, "busy")
    assert await page.everything() == before

    engine, stored = page.installation.engine.sync_engine, []

    def recorded(_connection, _cursor, statement, *_rest):
        if "INSERT INTO account_acts" in statement:
            stored.append(1)

    def lost(_connection):
        if stored:
            raise OperationalError("COMMIT", {}, Exception("the connection is gone"))

    event.listen(engine, "before_cursor_execute", recorded)
    event.listen(engine, "commit", lost)
    try:
        unknown = await page.act(casey, ana, what)
    finally:
        event.remove(engine, "commit", lost)
        event.remove(engine, "before_cursor_execute", recorded)
    assert stored and unknown.status_code == 500 and "code" not in unknown.json()


@pytest.mark.parametrize("lock", ["the accounts", "the places of the Spaces"])
async def test_nobody_waits_for_a_lock_without_an_end(page, casey, monkeypatch, lock):
    toni = await _added(page)
    monkeypatch.setattr("app.gateway.auth.repositories.sqlite.ASKED_WAIT_MS", 200)
    before = await page.everything()
    async with page.installation.sf() as holds:
        if lock == "the accounts":
            await page.installation.users.serialize_accounts(holds)
        elif holds.get_bind().dialect.name == "postgresql":
            await SpaceFiles._serialize_allocation(holds)
        else:
            pytest.skip("SQLite has one lock for everything")
        busy = await asyncio.wait_for(page.act(casey, toni, "delete"), 5)
        assert (busy.status_code, busy.json()["detail"]["code"]) == (503, "busy")
    assert await page.everything() == before, "nor is it done later, when the lock is free"
    assert (await page.act(casey, toni, "delete")).status_code == 200


async def test_somebody_who_is_no_administrator_any_more_deletes_nobody(page, casey, monkeypatch):
    toni, ana = await _added(page), await _waiting(page, "ana")
    assert (await page.act(casey, ana, "delete")).status_code == 200
    from app.gateway.auth.repositories import sqlite as repository

    serialize, asked = repository.SQLiteUserRepository.serialize_accounts, []

    async def meanwhile(session):
        if not asked:
            asked.append(1)
            await page.installation.write("UPDATE users SET system_role = 'user' WHERE id = :id", id=casey.id)
        await serialize(session)

    monkeypatch.setattr(repository.SQLiteUserRepository, "serialize_accounts", staticmethod(meanwhile))
    for account, what in ((toni, "delete"), (ana, "let-in")):
        asked.clear()
        await page.installation.write("UPDATE users SET system_role = 'admin' WHERE id = :id", id=casey.id)
        refused = await page.act(casey, account, what)
        assert asked and (refused.status_code, refused.json()["detail"]["code"]) == (403, "not_allowed")
    assert {row["id"] for row in await page.installation.rows("users") if row["released_at"]} == {ana}


async def test_the_moment_of_the_deletion(page, casey):
    ana, before = await _waiting(page, "ana"), datetime.now(UTC)
    done = await page.act(casey, ana, "delete")
    (row,) = (await page.ask(casey))["deleted"]
    assert before <= datetime.fromisoformat(row["deleted_at"]) <= datetime.now(UTC) and row["deleted_at"] == done.json()["act"]["at"]
    assert {(out["issuer"], out["subject"]) for out in await page.installation.rows("disabled_identities")} == {(ISSUER, "sub-ana")}
