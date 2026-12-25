"""An administrator chooses between the provider's app and the company's own one, and removes the old one.

Whatever is chosen, a connection goes on with the app it was made with until
its person signs in again. dora administers; ana and ben do not.
"""

import asyncio
import time
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from support.provider_app import SHARED
from support.provider_app_company import BOTH_DATABASES
from support.provider_app_company import company as company
from support.provider_app_company import database as database
from support.sign_in_service_stub import UNAVAILABLE, until
from test_provider_app_ended import synth as synth

from app.connections import cli, service_status
from app.connections.accounts import read_connections
from app.connections.app_choice import use_app
from app.connections.probes import check
from app.connections.store import ConnectionRefusal
from app.gateway.refusals import refusal_handler
from app.gateway.routers import connections
from deerflow.agent_instances.contract import Refusal
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, SynthConnectionGrantRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio
HOUR = 3600


def _switch(here, use="provider", actor="dora"):
    return use_app(here.service, here.key, use, actor)


def _save(here, client_id="fennel-app", secret="fennel-app-secret", **options):
    return asyncio.to_thread(here.service.set_client, here.key, client_id, secret, "dora", **options)


def _remove(here, *, kept=True, **options):
    return asyncio.to_thread(here.service.clear_client, here.key, kept=kept, **options)


async def _reason(action):
    """Why it was refused, or None where it was done."""
    try:
        await action
    except ConnectionRefusal as refused:
        return refused.reason
    return None


def _app(here):
    """What is said about the choice; ``test_private_accounts`` has the rest."""
    return {name: value for name, value in here.view("dora")["setup"]["app"].items() if name != "private_accounts"}


def _choice(here):
    with here.sessions() as session:
        row = session.get(ProviderAppRow, here.key)
        return row and (row.in_use, row.in_use_by)


def _own_app(here):
    with here.sessions() as session:
        return session.get(ConnectionClientRow, here.key)


def _shown(here, person, scope="personal"):
    view = here.view(person)[scope]
    return view["state"], view["state_reason"], view.get("other_app", False)


@BOTH_DATABASES
async def test_a_company_with_its_own_app_stays_with_it_until_it_switches_and_nobody_is_cut_off(company, database, synth):
    before = company(own=True, shared=None)
    for person in ("ana", "ben"):
        await before.connect(person)
    await before.connect("dora", scope="company")
    rows = {person: before.row(person) for person in ("ana", "ben", None)}

    # The update brings the provider's app.
    here = company()
    here.vendor.authority.access.update(before.vendor.authority.access)
    here.vendor.authority.refresh.update(before.vendor.authority.refresh)
    here_synth = synth(here)
    tools, _ = await here_synth.issue()
    assert _app(here) == {"in_use": "own", "state": "open", "tested": True, "trouble": SHARED["trouble"], "own_app": True, "own_connections": 3}
    assert here.view("dora")["setup"]["state"] == "ready" and "sign_in_state" not in here.view("ana")
    assert _shown(here, "ana") == _shown(here, "dora", "company") == ("connected", None, False)
    assert "app" not in (here.view("ana").get("setup") or {})
    assert await here.connect("ben") == "reconnected" and here.row("ben").client_origin == "own"

    assert (await _switch(here))["app"]["in_use"] == "provider"
    assert _app(here) == {"in_use": "provider", "state": "open", "tested": True, "trouble": SHARED["trouble"], "own_app": True, "own_connections": 3}
    assert (here.view("dora")["status"], here.view("dora")["setup"]["state"], here.view("dora")["sign_in_state"]) == ("on", "ready", "open")
    assert _choice(here) == ("provider", "dora") and _own_app(here).client_id == "fennel-app"
    assert _shown(here, "ana") == _shown(here, "dora", "company") == ("connected", None, True)
    assert here.view("ana")["company"] == {"state": "connected"}
    assert {person: (here.row(person).id, here.row(person).client_origin) for person in rows} == {person: (row.id, "own") for person, row in rows.items()}
    for person in rows:
        here.end_access(person)
        assert await here.call(person) is None, "It renews with the old app."
    assert here.signer.requests_to("/fennel/token") == []

    # One person signs in again: the same connection, with the switch at the synth.
    assert await here.connect("ana") == "reconnected"
    assert (here.row("ana").id, here.row("ana").client_origin) == (rows["ana"].id, "provider")
    here.end_access("ana")
    for tool in tools:
        assert (await here_synth.call(tool))[0] is None
    assert [form["grant_type"] for form in here.signer.requests_to("/fennel/token")] == ["authorization_code", "refresh_token"]
    with here.sessions() as session:
        assert session.scalar(sa.select(SynthConnectionGrantRow.connection_id)) == rows["ana"].id
    assert _shown(here, "ana") == ("connected", None, False) and _app(here)["own_connections"] == 2


@pytest.mark.parametrize(
    ("what", "reason", "status"),
    [("silent", "sign-in-unreachable", 502), ("fails", "sign-in-unreachable", 502), ("stopped", "sign-in-stopped", 409), ("ended", "sign-in-stopped", 409)],
)
async def test_a_switch_is_refused_and_changes_nothing_when_nobody_could_sign_in(company, what, reason, status):
    here = company(own=True)
    if what == "silent":
        here.signer.lost = {"status"}
    elif what == "fails":
        here.signer.answer["status"] = UNAVAILABLE
    else:
        here.signer.apps["fennel"].state = what  # The installation has not asked since.
    with pytest.raises(ConnectionRefusal) as refused:
        await _switch(here)
    assert (refused.value.reason, refused.value.status) == (reason, status)
    assert str(refused.value).startswith("Signing in to Fennel ") and "nothing was changed" in str(refused.value) and "your provider" in str(refused.value)
    assert (_choice(here) or (None, None)) == (None, None) and _app(here)["in_use"] == "own"
    asked = here.signer.requests_to("/fennel/authorize")
    assert await here.connect("ana") == "connected" and here.signer.requests_to("/fennel/authorize") == asked
    # The same press works once the service is there again.
    here.signer.lost.clear()
    here.signer.answer.clear()
    here.signer.apps["fennel"].state = "open"
    assert await _reason(_switch(here)) is None and _app(here)["in_use"] == "provider"


async def test_a_switch_whose_answer_was_lost_may_be_pressed_again(company):
    here = company(own=True)
    await _switch(here)
    here.signer.lost = {"status"}
    assert (await _switch(here))["app"]["in_use"] == "provider"
    for _ in range(2):
        assert (await _switch(here, "own"))["app"]["in_use"] == "own"
    await _save(here)
    assert _choice(here) == ("own", "dora")


@BOTH_DATABASES
async def test_nothing_is_held_while_the_sign_in_service_is_asked(company, database, monkeypatch):
    monkeypatch.setattr(service_status, "ASK_SECONDS", 60)
    here = company(own=True)
    with here.signer.holding("status") as question:
        switching = asyncio.create_task(_switch(here))
        await until(question.reached.is_set)
        await asyncio.wait_for(_save(here, secret="another-secret"), 10)
        assert not switching.done()
    await switching
    assert _app(here)["in_use"] == "provider", "The later one holds."


async def test_who_is_no_administrator_any_more_when_the_service_answers_changes_nothing(company):
    here = company(own=True)
    with here.signer.holding("status") as question:
        switching = asyncio.create_task(_switch(here))
        await until(question.reached.is_set)
        with here.sessions.begin() as session:
            session.execute(sa.update(UserRow).where(UserRow.id == "dora").values(system_role="user"))
    assert await _reason(switching) == "not-administrator"
    assert _choice(here) in (None, (None, None))


@pytest.mark.parametrize("word", ["ended", "silent"])
async def test_the_old_app_is_back_in_use_with_one_press_whatever_the_service_says(company, word):
    here = company(own=True)
    await here.connect("ana")
    await _switch(here)
    await here.connect("ben")
    if word == "ended":
        here.says("ended")
        assert _app(here)["state"] == "ended" and here.service.feature("dora", True)["attention_services"] == ["Fern Calendar", "Fern Mail"]
    here.signer.lost = {"status"}
    asked = here.signer.calls()
    assert (await _switch(here, "own"))["app"]["in_use"] == "own"
    assert here.signer.calls() == asked and "sign_in_state" not in here.view("ana")
    assert _shown(here, "ana") == ("connected", None, False)
    assert here.service.feature("dora", True)["attention"] == 0
    assert _shown(here, "ben") == (("needs-reconnect", "client-replaced", True) if word == "ended" else ("connected", None, True))
    # Whoever had the provider's app signs in again with the company's own, on the same connection.
    before = here.row("ben").id
    assert await here.connect("ben") == "reconnected"
    assert (here.row("ben").id, here.row("ben").client_origin) == (before, "own") and await here.call("ben") is None


async def test_saving_an_own_app_puts_it_in_use_and_until_then_nothing_changes(company):
    here = company()
    await here.connect("ana")
    assert _app(here) == {"in_use": "provider", "state": "open", "tested": True, "trouble": SHARED["trouble"], "own_app": False, "own_connections": 0}
    assert await _reason(_switch(here, "own")) == "setup-needed" and _app(here)["in_use"] == "provider"
    # Somebody opened the steps and left them.
    assert await _reason(_save(here, secret=None)) == "setup-needed" and _app(here)["in_use"] == "provider"
    await _save(here)
    assert (_app(here)["in_use"], _app(here)["own_app"]) == ("own", True)
    assert _shown(here, "ana") == ("connected", None, True)
    assert await here.connect("ben") == "connected" and here.row("ben").client_origin == "own"
    here.end_access("ana")
    assert await here.call("ana") is None and here.row("ana").client_origin == "provider"
    # The same after a switch and back by saving once more.
    await _switch(here)
    await _save(here)
    assert _app(here)["in_use"] == "own" and _choice(here) == ("own", "dora")


async def test_the_choice_holds_for_every_service_of_the_client_and_for_no_other(company):
    here = company(own=True)
    await _switch(here)
    shown = {slug: here.service.service_view(slug, "dora", True)["setup"]["app"]["in_use"] for slug in ("fern-mail", "fern-calendar", "moss-crm")}
    assert shown == dict.fromkeys(shown, "provider")
    here.service.set_client("moss", "moss-app", "moss-app-secret", "dora")
    await _switch(here, "own")
    await _switch(here)
    assert here.service.service_view("moss-crm", "dora", True)["setup"]["app"]["in_use"] == "own"


async def test_a_provider_app_that_is_gone_leaves_the_company_with_its_own_and_comes_back_as_chosen(company):
    here = company(own=True)
    await _switch(here)
    gone = company(shared=None)
    view = gone.view("dora")
    assert view["setup"]["state"] == "ready" and "app" not in view["setup"] and "sign_in_state" not in view
    assert await _reason(_switch(gone)) == "app-not-offered"
    assert await _reason(_remove(gone)) == "app-in-use"
    assert await gone.connect("ana") == "connected" and gone.row("ana").client_origin == "own"
    assert "other_app" not in gone.view("ana")["personal"]
    back = company()
    assert _app(back)["in_use"] == "provider"
    # What an administrator says meanwhile holds when the app is back.
    gone = company(shared=None)
    await _save(gone)
    assert _app(company())["in_use"] == "own"


async def test_a_stopped_app_counts_as_none_for_a_company_with_none_of_the_services_on(company):
    here = company(own=True)
    await _switch(here)
    with here.sessions.begin() as session:
        for service_id in ("fern-mail", "fern-calendar"):
            session.get(ConnectionServiceRow, service_id).enabled = False
    assert _app(here)["in_use"] == "provider"
    here.says("stopped")
    view = here.view("dora")
    assert view["setup"]["state"] == "ready" and "app" not in view["setup"] and "sign_in_state" not in view


async def test_an_old_app_that_does_not_work_any_more_troubles_nobody(company):
    here = company(own=True)
    await _switch(here)
    with here.sessions.begin() as session:
        session.get(ConnectionClientRow, here.key).refused_at = sa.func.now()
    assert (here.view("dora")["status"], here.view("dora")["setup"]["state"]) == ("on", "ready")
    assert here.service.feature("dora", True)["attention"] == 0 and await here.connect("ana") == "connected"
    # Back in use, the page says what is wrong with it.
    await _switch(here, "own")
    assert here.view("dora")["setup"]["state"] == "refused"


# Removing the old app


@BOTH_DATABASES
async def test_removing_the_old_app_ends_its_connections_within_the_hour_and_no_other(company, database):
    here = company(own=True)
    here.vendor.expires_in = 8 * HOUR
    for person in ("ana", "ben"):
        await here.connect(person)
    await here.connect("dora", scope="company")
    here.change("ben", access_expires_at=time.time() + 600)
    here.change(None, refresh_token_enc=None)
    await _switch(here)
    await here.connect("dora")
    others = here.row("dora")
    assert _app(here)["own_connections"] == 3

    assert await _remove(here) is None
    now = time.time()
    assert _own_app(here) is None and _app(here) == {"in_use": "provider", "state": "open", "tested": True, "trouble": SHARED["trouble"], "own_app": False, "own_connections": 0}
    assert now + HOUR - 60 < here.row("ana").access_expires_at <= now + HOUR
    assert here.row("ben").access_expires_at < now + 601, "What ends sooner still does."
    # Without a renewal nothing would ever end it.
    assert _shown(here, "dora", "company") == ("needs-reconnect", "client-replaced", True)
    assert here.row("dora").version == others.version and here.row("dora").access_expires_at == others.access_expires_at
    assert [await here.call(person) for person in ("ana", "ben", "dora")] == [None] * 3

    for person in ("ana", "ben"):
        here.end_access(person)
        refused = await here.call(person)
        assert (refused.reason, refused.ask_admin) == ("needs-reconnect", False)
        assert _shown(here, person) == ("needs-reconnect", "client-replaced", True)
        assert await here.connect(person) == "reconnected" and here.row(person).client_origin == "provider"
    here.end_access("dora")
    assert await here.call("dora") is None

    # The answer was lost and it is pressed again.
    assert await _remove(here) is None
    assert await _reason(_switch(here, "own")) == "setup-needed"


@BOTH_DATABASES
@pytest.mark.parametrize("before", ["connected", "token-refused"])
async def test_a_check_does_not_bring_back_what_ended_with_the_old_app(company, database, before):
    """The service still accepts such access and no renewal asks for the app, so nothing would ever end it."""
    here = company(own=True)
    await here.connect("ana")
    here.change("ana", refresh_token_enc=None, access_expires_at=None)
    if before != "connected":
        here.change("ana", state="needs-reconnect", state_reason=before)
    await _switch(here)
    await _remove(here)
    for _ in range(2):
        assert await check(here.service, here.slug, "personal", "ana") == {"state": "needs-reconnect", "tool_count": None, "problem": None}
        assert (here.row("ana").state, here.row("ana").state_reason) == ("needs-reconnect", "client-replaced")
        assert (await here.call("ana")).reason == "needs-reconnect"
    assert await here.connect("ana") == "reconnected" and await here.call("ana") is None


def _stops(here, person, scope="personal"):
    """The state, and whether it is said that the connection stops by itself."""
    view = here.view(person)[scope]
    assert view.get("app_removed", True) is True and ("other_app" in view or "app_removed" not in view)
    return view["state"], view["state_reason"], "app_removed" in view


@BOTH_DATABASES
async def test_only_a_connection_whose_old_app_is_gone_is_said_to_stop(company, database):
    """While the old app is kept the connection works on; without it there is an hour, and then it has stopped."""
    here = company(own=True)
    for person, scope in (("ana", "personal"), ("ben", "personal"), ("dora", "company")):
        await here.connect(person, scope=scope)
    works, stops, stopped = ("connected", None, False), ("connected", None, True), ("needs-reconnect", "client-replaced", True)
    assert _stops(here, "ana") == works
    await _switch(here)
    assert await here.connect("ben") == "reconnected"
    assert _stops(here, "ana") == _stops(here, "dora", "company") == works
    assert here.service.feature("dora", True)["attention"] == here.service.feature("ana", False)["attention"] == 0
    here.end_access("ana")
    assert _stops(here, "ana") == works, "It is renewed with the old app."
    assert await here.call("ana") is None

    await _remove(here)
    assert _stops(here, "ana") == _stops(here, "dora", "company") == stops
    assert _stops(here, "ben") == works
    assert here.view("ana")["company"] == {"state": "connected"}

    # Whoever can sign in again is marked in time, as for a connection that has stopped.
    def marked():
        return [person for person in ("ana", "ben", "dora") if here.service.feature(person, person == "dora")["attention_services"] == ["Fern Mail"]]

    assert marked() == ["ana", "dora"]
    assert [await here.call(person) for person in ("ana", "ben", None)] == [None] * 3
    here.says("stopped")
    assert _stops(here, "ana") == _stops(here, "dora", "company") == stops
    assert marked() == ["dora"], "Ana can do nothing now."
    here.says("open")

    # The hour is over, and nobody has used either since.
    for person in ("ana", None):
        here.end_access(person)
    assert _stops(here, "ana") == _stops(here, "dora", "company") == stopped
    assert here.service.feature("ana", False)["attention_services"] == ["Fern Mail"]
    assert (await here.call("ana")).reason == (await here.call()).reason == "needs-reconnect"
    assert await here.connect("ana") == await here.connect("dora", scope="company") == "reconnected"
    assert _stops(here, "ana") == _stops(here, "dora", "company") == works


async def test_an_old_app_that_is_there_again_keeps_its_connections(company):
    here = company(own=True)
    await here.connect("ana")
    await _switch(here)
    await _remove(here)
    assert _stops(here, "ana") == ("connected", None, True)
    await _save(here)
    await _switch(here)
    assert _stops(here, "ana") == ("connected", None, False)
    # Another app of the company does not renew what was made with the first one.
    with here.sessions.begin() as session:
        session.get(ConnectionClientRow, here.key).client_id = "another-app"
    assert _stops(here, "ana") == ("connected", None, True)


@pytest.mark.parametrize("ends_in", [8 * HOUR, None])
async def test_an_app_that_the_operator_removed_ends_nothing_sooner_so_nobody_is_told_of_an_hour(company, ends_in):
    here = company(own=True)
    await here.connect("ana")
    await _switch(here)
    here.change("ana", access_expires_at=ends_in and time.time() + ends_in)
    assert (await _remove(here, kept=False, operator=True))["verdict"] == "cleared"
    assert _stops(here, "ana") == ("connected", None, False) and here.view("ana")["personal"]["other_app"]
    # Its last hour, by a database whose clock is ahead of this process.
    here.change("ana", access_expires_at=time.time() + HOUR + 30)
    assert _stops(here, "ana") == ("connected", None, True)


@BOTH_DATABASES
@pytest.mark.parametrize("then", ["another own app", "the provider's app is gone", "both"])
async def test_a_connection_is_compared_with_the_app_it_was_made_with(company, database, then):
    here = company(own=True)
    here.vendor.expires_in = 8 * HOUR
    for person, scope in (("ana", "personal"), ("dora", "company")):
        await here.connect(person, scope=scope)
    await _switch(here)
    await _remove(here)
    if then != "another own app":
        here = company(shared=None)
    if then != "the provider's app is gone":
        await _save(here, "another-app", "another-secret")
    assert _stops(here, "ana") == _stops(here, "dora", "company") == ("connected", None, True)
    assert here.service.feature("dora", True)["attention"] == 1
    for person in ("ana", None):
        here.change(person, access_expires_at=time.time() - 1)
    assert _stops(here, "ana") == _stops(here, "dora", "company") == ("needs-reconnect", "client-replaced", True)
    assert (await here.call("ana")).reason == "needs-reconnect"
    assert _stops(here, "ana")[:2] == ("needs-reconnect", "client-replaced")


def _beside(here, person, service_id, **values):
    """The same connection at another service."""
    row = here.row(person)
    copy = {column.key: getattr(row, column.key) for column in ServiceConnectionRow.__table__.columns}
    with here.sessions.begin() as session:
        session.add(ServiceConnectionRow(**(copy | {"id": f"{service_id}-{person}", "service_id": service_id} | values)))


@pytest.mark.parametrize("word", ["open", "stopped", "ended"])
async def test_the_old_app_is_counted_and_ends_at_every_service_that_shares_it_whatever_the_provider_says(company, word):
    here = company(own=True)
    here.vendor.expires_in = 8 * HOUR
    await here.connect("ana")
    # Another client's app, and the provider's, may have the same ID.
    _beside(here, "ana", "fern-calendar")
    _beside(here, "ana", "moss-crm")
    _beside(here, "ana", "fern-mail", id="providers", owner_user_id="ben", client_origin="provider")
    await _switch(here)
    here.says(word)
    assert _app(here)["own_connections"] == 2
    await _remove(here)
    with here.sessions() as session:
        ends = dict(session.execute(sa.select(ServiceConnectionRow.id, ServiceConnectionRow.access_expires_at)).tuples().all())
    ended = {row_id for row_id, end in ends.items() if end <= time.time() + HOUR}
    assert len(ends) == 4 and ended == {here.row("ana").id, "fern-calendar-ana"}


async def test_a_member_reads_nothing_of_the_choice(company, monkeypatch):
    before = company(own=True, shared=None)
    await before.connect("ana")
    without = before.view("ana")
    here = company()
    counted, count = [], here.service._affected
    monkeypatch.setattr(here.service, "_affected", lambda *args: counted.append(args) or count(*args))

    def listed(person):
        [view] = [view for view in read_connections(here.service, person, person == "dora")["services"] if view["service_id"] == here.slug]
        return view

    assert here.view("ana") == listed("ana") == without
    await _switch(here)
    counted.clear()
    # Only whether signing in is possible, and that it would move this connection.
    assert here.view("ana") == listed("ana") == without | {"sign_in_state": "open", "personal": without["personal"] | {"other_app": True}}
    assert here.service.feature("ana", False)["attention"] == 0 and here.service.suggestible_entries("ben")
    assert counted == [], "Only an administrator is shown how many still use the old app."
    switched = here.service.set_enabled(here.slug, True, "dora")
    assert [view["setup"]["app"]["own_connections"] for view in (here.view("dora"), listed("dora"), switched)] == [1, 1, 1]


async def test_removing_the_old_app_when_nobody_uses_it(company):
    here = company(own=True)
    await _switch(here)
    await here.connect("ana")
    before = here.row("ana").version
    assert _app(here)["own_connections"] == 0
    await _remove(here)
    assert _own_app(here) is None and here.row("ana").version == before and await here.call("ana") is None


async def test_only_connections_that_still_use_the_old_app_are_counted(company):
    here = company(own=True)
    for person in ("ana", "ben"):
        await here.connect(person)
    await _switch(here)
    here.change("ben", state="needs-reconnect", state_reason="renewal-refused")
    assert _app(here)["own_connections"] == 1
    # Neither the provider's connection nor one of an earlier app of the company, whatever their IDs are.
    here.change("ana", client_origin="provider", client_id="fennel-app")
    assert _app(here)["own_connections"] == 0
    here.change("ana", client_origin="own", client_id="earlier-app")
    assert _app(here)["own_connections"] == 0


@BOTH_DATABASES
async def test_a_renewal_under_way_does_not_outlive_the_old_app(company, database):
    here = company(own=True)
    here.vendor.expires_in = 8 * HOUR
    await here.connect("ana")
    await _switch(here)
    row = here.row("ana")
    with here.sessions.begin() as session:
        assert ServiceConnectionRepository(session).claim_refresh(row.id, version=row.version, lease_owner="under way")
    await _remove(here)
    with here.sessions.begin() as session:
        late = dict(access_token_enc=row.access_token_enc, refresh_token_enc=row.refresh_token_enc, access_expires_at=time.time() + 8 * HOUR)
        assert not ServiceConnectionRepository(session).finish_refresh(row.id, "under way", **late)
    assert here.row("ana").access_expires_at <= time.time() + HOUR


async def test_an_app_that_came_back_into_use_is_not_removed_as_an_old_one(company):
    here = company(own=True)
    await here.connect("ana")
    await _switch(here)
    await _switch(here, "own")
    before = here.row("ana")
    with pytest.raises(ConnectionRefusal) as refused:
        await _remove(here)
    assert (refused.value.reason, refused.value.status) == ("app-in-use", 409)
    assert _own_app(here) is not None and here.row("ana").access_expires_at == before.access_expires_at


async def test_removing_the_app_in_use_lets_the_providers_take_over(company):
    here = company(own=True)
    here.vendor.expires_in = 8 * HOUR
    await here.connect("ana")
    await _remove(here, kept=False)
    assert (_app(here)["in_use"], here.view("dora")["setup"]["state"]) == ("provider", "ready")
    assert here.row("ana").access_expires_at <= time.time() + HOUR and _shown(here, "ana")[2] is True
    assert await here.connect("ana") == "reconnected" and here.row("ana").client_origin == "provider"


async def test_without_the_providers_app_removing_the_setup_is_as_before(company):
    here = company(own=True, shared=None)
    here.vendor.expires_in = 8 * HOUR
    await here.connect("ana")
    here.change("ana", refresh_token_enc=None)
    before = here.row("ana")
    await _remove(here, kept=False)
    after = here.row("ana")
    assert (after.access_expires_at, after.state, after.version) == (before.access_expires_at, "connected", before.version)
    assert here.view("dora")["setup"]["state"] == "needed"


# The operator


async def test_the_operators_commands_mean_what_they_did_and_the_status_names_the_app_in_use(company, monkeypatch, capsys):
    here = company(own=True)
    here.vendor.expires_in = 8 * HOUR
    await here.connect("ana")
    monkeypatch.setattr(cli, "_load_service", lambda: here.service)

    def command(line, secret=""):
        monkeypatch.setattr("sys.stdin", StringIO(secret))
        return cli._execute(here.service, cli._parser().parse_args(line.split()), secret or None)

    def in_use():
        report = command("status")["sign_in_service"]
        [app] = [app for app in report["apps"] if app["client_key"] == "fennel"]
        [line] = [line for line in report["lines"] if line.startswith("fennel:")]
        return app["in_use"], line.rpartition("; ")[2]

    assert in_use() == ("own", "new sign-ins use the company's own app")
    await _switch(here)
    assert in_use() == ("provider", "new sign-ins use it")
    # Setting the same client again is, as the page's form is, the way to use it.
    result = command("set-client fennel --client-id fennel-app", "fennel-app-secret")
    says = {"verdict": "unchanged", "connections": 0, "in_use": "own", "note": "unchanged; new sign-ins now use the company's own app"}
    assert {name: result[name] for name in says} == says
    assert in_use()[0] == "own" and _choice(here) == ("own", "host:operator")
    result = command("set-client fennel --client-id fennel-app", "fennel-app-secret")
    assert result["note"] == "unchanged" and "in_use" not in result
    before = here.row("ana")
    result = command("clear-client fennel")
    assert {name: result[name] for name in ("verdict", "connections")} == {"verdict": "cleared", "connections": 1}
    assert (here.row("ana").access_expires_at, here.row("ana").version) == (before.access_expires_at, before.version)
    assert in_use()[0] == "provider"
    result = command("set-client fennel --client-id fennel-app", "fennel-app-secret")
    assert (result["verdict"], result["note"]) == ("set", "set; new sign-ins now use the company's own app")


# The routes


@pytest.fixture
def browser(monkeypatch):
    """``browser(here, administrator)`` presses what the pages offer."""

    def make(here, administrator=True):
        app = FastAPI()
        app.include_router(connections.router)
        app.add_exception_handler(Refusal, refusal_handler)
        app.state.connection_service = here.service
        monkeypatch.setattr(connections, "get_current_user_from_request", AsyncMock(return_value=SimpleNamespace(id="dora")))
        monkeypatch.setattr(connections, "is_admin_user", AsyncMock(return_value=administrator))
        return TestClient(app)

    return make


CLIENT = "/api/connections/clients/fennel"


async def test_the_routes_switch_go_back_and_remove(company, browser):
    here = company(own=True)
    client = browser(here)

    def ask(method, path, **options):
        return asyncio.to_thread(getattr(client, method), path, **options)

    switched = await ask("put", CLIENT + "/app", json={"use": "provider"})
    assert switched.status_code == 200 and switched.json()["client_key"] == "fennel" and switched.json()["app"]["in_use"] == "provider"
    assert switched.headers["cache-control"] == "private, no-store"
    assert (await ask("put", CLIENT + "/app", json={"use": "own"})).json()["app"]["in_use"] == "own"
    refused = await ask("delete", CLIENT + "?kept=true")
    assert (refused.status_code, refused.json()["reason"]) == (409, "app-in-use")
    here.signer.lost = {"status"}
    refused = await ask("put", CLIENT + "/app", json={"use": "provider"})
    assert (refused.status_code, refused.json()["reason"]) == (502, "sign-in-unreachable")
    here.signer.lost.clear()
    await ask("put", CLIENT + "/app", json={"use": "provider"})
    assert [(await ask("delete", CLIENT + "?kept=true")).status_code for _ in range(2)] == [204, 204]
    assert _own_app(here) is None
    for body in ({"use": "another"}, {}, {"use": "own", "more": 1}):
        assert (await ask("put", CLIENT + "/app", json=body)).status_code == 422
    unknown = await ask("put", "/api/connections/clients/unknown/app", json={"use": "provider"})
    assert (unknown.status_code, unknown.json()["reason"]) == (404, "service-unknown")


async def test_the_routes_are_an_administrators_and_need_the_providers_app(company, browser):
    here = company(own=True, shared=None)
    refused = await asyncio.to_thread(browser(here, administrator=False).put, CLIENT + "/app", json={"use": "provider"})
    assert (refused.status_code, refused.json()["reason"]) == (403, "not-administrator")
    absent = await asyncio.to_thread(browser(here).put, CLIENT + "/app", json={"use": "provider"})
    assert (absent.status_code, absent.json()["reason"]) == (409, "app-not-offered")
    assert here.signer.calls() == [] and _choice(here) is None
    kept = await asyncio.to_thread(browser(here).delete, CLIENT + "?kept=true")
    assert (kept.status_code, kept.json()["reason"]) == (409, "app-in-use") and _own_app(here) is not None
    assert (await asyncio.to_thread(browser(here).delete, CLIENT)).status_code == 204 and _own_app(here) is None


# Two administrators at once


@BOTH_DATABASES
@pytest.mark.parametrize("what", ["switch", "back", "save", "remove"])
async def test_every_decision_about_the_client_waits_for_the_one_before(company, database, what):
    here = company(own=True)
    if what in ("back", "remove"):
        await _switch(here)
    actions = {"switch": lambda: _switch(here), "back": lambda: _switch(here, "own"), "save": lambda: _save(here, secret="another-secret"), "remove": lambda: _remove(here)}
    before = (_choice(here), _own_app(here).client_secret_enc)
    with here.sessions.begin() as session:
        if database.dialect.name == "sqlite":
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        ServiceConnectionRepository(session).hold_client(here.key)
        acting = asyncio.create_task(actions[what]())
        finished, _ = await asyncio.wait((acting,), timeout=1)
        assert not finished and (_choice(here), _own_app(here).client_secret_enc) == before
    await acting


@BOTH_DATABASES
async def test_a_switch_and_a_save_at_once_leave_one_of_them_and_every_connection_its_app(company, database):
    here = company(own=True)
    await here.connect("ana")
    for _ in range(8):
        assert await asyncio.gather(_reason(_switch(here)), _reason(_save(here))) == [None, None]
        assert _app(here)["in_use"] == (_choice(here) or ("own",))[0]
        assert _own_app(here).client_id == here.row("ana").client_id
        here.end_access("ana")
        assert await here.call("ana") is None


@BOTH_DATABASES
async def test_removing_the_old_app_while_it_comes_back_into_use_does_one_of_the_two(company, database):
    here = company(own=True)
    for turn in range(12):
        await _save(here)
        await here.connect("ana")
        await _switch(here)
        actions = [_reason(_remove(here)), _reason(_switch(here, "own"))]
        results = await asyncio.gather(*(actions if turn % 2 else reversed(actions)))
        removed, back = results if turn % 2 else reversed(results)
        if removed is None:
            assert back == "setup-needed" and _own_app(here) is None and _app(here)["in_use"] == "provider"
        else:
            assert (removed, back) == ("app-in-use", None) and _own_app(here) is not None and _app(here)["in_use"] == "own"
            assert here.row("ana").access_expires_at is not None and here.row("ana").state == "connected"


@BOTH_DATABASES
async def test_two_switches_at_once_both_succeed_and_one_holds(company, database):
    here = company(own=True)
    with here.sessions.begin() as session:
        session.execute(sa.update(UserRow).where(UserRow.id == "ben").values(system_role="admin"))
    assert await asyncio.gather(_reason(_switch(here)), _reason(_switch(here, actor="ben"))) == [None, None]
    assert _choice(here)[0] == "provider" and _choice(here)[1] in ("dora", "ben")
    for _ in range(6):
        assert await asyncio.gather(_reason(_switch(here)), _reason(_switch(here, "own", actor="ben"))) == [None, None]
        assert _choice(here) in (("provider", "dora"), ("own", "ben")) and _app(here)["in_use"] == _choice(here)[0]


@BOTH_DATABASES
async def test_decisions_sign_ins_and_renewals_at_once_all_finish(company, database):
    """The person, then the client, then the connection: nobody waits for somebody who waits."""
    here = company(own=True)
    for person in ("ana", "ben"):
        await here.connect(person)

    async def decide():
        for _ in range(4):
            assert await _reason(_switch(here)) is None
            assert await _reason(_remove(here)) in (None, "app-in-use")
            await _save(here)

    async def sign_in(person):
        for _ in range(4):
            assert await here.connect(person) in ("connected", "reconnected", "setup-needed")
            here.change(person, access_expires_at=1.0)
            refused = await here.call(person)
            assert refused is None or refused.reason in ("needs-reconnect", "busy", "removed")

    await asyncio.wait_for(asyncio.gather(decide(), sign_in("ana"), sign_in("ben")), 60)
    assert _app(here)["in_use"] == "own" and _own_app(here) is not None
