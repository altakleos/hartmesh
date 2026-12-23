"""Signing in, renewing and disconnecting with the provider's app, all the way there and back."""

import base64
import hashlib
import json
import logging

import pytest
import sqlalchemy as sa
from support.provider_app import ADDRESS, SERVICE_ID, SERVICE_SECRET, SETTINGS, SHARED
from support.provider_app_company import BOTH_DATABASES, RETURN
from support.provider_app_company import company as company
from support.provider_app_company import database as database

from app.connections.store import ConnectionRefusal
from deerflow.mcp import service_catalog, service_connections
from deerflow.persistence.service_connections.model import ConnectionClientRow, ServiceConnectionRow, ServiceSignInRow

pytestmark = pytest.mark.asyncio


@BOTH_DATABASES
@pytest.mark.parametrize("slug", ["fern-mail", "moss-crm"])
async def test_a_person_connects_uses_renews_signs_in_again_and_disconnects(company, slug, caplog, tmp_path):
    """Nobody set anything up, and nothing of it reaches the vendor's own sign-in addresses."""
    caplog.set_level(logging.DEBUG)
    here = company(slug)
    entry = here.service.catalog.entry(slug)
    assert (here.view("dora")["status"], here.view("dora")["setup"]["state"]) == ("on", "ready")
    assert {item.id for item in here.service.suggestible_entries("ana")} == {"fern-mail", "fern-calendar", "moss-crm"}

    url = await here.begin("ana")
    back = await here.browse(url)
    assert url.startswith(f"{ADDRESS}/{here.key}/authorize?")
    [asked] = here.signer.requests_to(f"/{here.key}/authorize")
    assert asked == {
        "response_type": "code",
        "client_id": SERVICE_ID,
        "redirect_uri": RETURN,
        "scope": " ".join(entry.scopes),
        "state": back["state"],
        "code_challenge": asked["code_challenge"],
        "code_challenge_method": "S256",
    }
    assert await here.come_back("ana", back) == "/workspace?connection_return=1"
    assert await here.outcome("ana") == {"service_id": slug, "scope": "personal", "outcome": "connected", "detail": None}
    [exchanged] = here.signer.requests_to(f"/{here.key}/token")
    verifier = exchanged.pop("code_verifier")
    assert exchanged == {"grant_type": "authorization_code", "code": back["code"], "redirect_uri": RETURN, "client_id": SERVICE_ID, "client_secret": SERVICE_SECRET}
    assert base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode() == asked["code_challenge"]

    first = here.row("ana")
    assert (first.client_origin, first.client_id, first.state, first.private_account) == ("provider", SERVICE_ID, "connected", False)
    assert first.account_label == ("ana@example.test" if entry.account_label else None)
    assert first.scopes_granted == list(entry.scopes) and first.access_expires_at is not None
    assert await here.call("ana") is None

    renewal = here.tokens("ana")[1]
    here.end_access("ana")
    assert await here.call("ana") is None
    assert here.signer.requests_to(f"/{here.key}/token")[1:] == [{"grant_type": "refresh_token", "refresh_token": renewal, "client_id": SERVICE_ID, "client_secret": SERVICE_SECRET}]
    assert here.tokens("ana")[1] == renewal, "The maker gave no new one, so the old one goes on."

    assert await here.connect("ana") == "reconnected"
    again = here.row("ana")
    assert (again.id, again.client_origin) == (first.id, "provider") and here.tokens("ana")[1] != renewal
    assert here.view("ana")["personal"]["can_cancel_at_service"] is False

    shown = json.dumps([here.view("ana"), here.view("dora"), here.service.services(), here.service.status(), here.service.pack()], default=str)
    before = here.signer.calls()
    assert await here.disconnect("ana") is None
    assert here.row("ana") is None and here.signer.calls() == before
    assert {path for _, path in here.vendor.calls()} == {"/mcp"}
    assert here.signer.saw(SERVICE_SECRET) == {f"/{here.key}/token", "/status"}

    # The code and the state travel through the browser. Nothing else does, and nothing at all is told or written.
    browser = "\n".join(here.pages)
    stored = b"\n".join(file.read_bytes() for file in tmp_path.rglob("app.db*"))
    codes = [value for value in here.signer.issued if value.startswith("code-")]
    for value in (SERVICE_SECRET, verifier, *here.signer.issued):
        assert value not in caplog.text and value not in shown and value.encode() not in stored
        assert value in codes or value not in browser


async def test_the_companys_connection_is_made_by_an_administrator(company):
    here = company("moss-crm")
    assert await here.connect("dora", scope="company") == "connected"
    assert (here.row().scope, here.row().client_origin) == ("company", "provider")
    assert await here.call() is None
    here.end_access()
    assert await here.call() is None
    with pytest.raises(ConnectionRefusal) as refused:
        await here.begin("ana", scope="company")
    assert refused.value.reason == "not-administrator"
    assert await here.disconnect("dora", scope="company") is None
    assert not any(path.endswith("revoke") for _, path in (*here.vendor.calls(), *here.signer.calls()))


@BOTH_DATABASES
async def test_the_companys_own_app_comes_first_and_without_it_the_same_connection_goes_over(company, database):
    here = company("moss-crm", own=True)
    url = await here.begin("ana")
    assert url.startswith("https://moss.example.test/authorize?") and "resource=" in url
    await here.come_back("ana", await here.browse(url))
    mine = here.row("ana")
    assert (mine.client_origin, mine.client_id) == ("own", "moss-app") and here.signer.calls() == []
    here.end_access("ana")
    assert await here.call("ana") is None and here.signer.calls() == []

    # The own app is gone. Its connection needs a new sign-in, which nobody has to set up again.
    here.service.clear_client(here.key)
    here.end_access("ana")
    refused = await here.call("ana")
    assert (refused.reason, refused.ask_admin) == ("needs-reconnect", False)
    assert here.row("ana").state_reason == "client-replaced"
    assert service_connections.needing_reconnect("ana") == [("Moss CRM", "personal", False)]
    assert here.service.feature("ana", False)["attention_services"] == ["Moss CRM"]
    assert here.signer.calls() == [], "What was made with the own app never reaches the sign-in service."

    assert await here.connect("ana") == "reconnected"
    row = here.row("ana")
    assert (row.id, row.client_origin, row.client_id, row.state) == (mine.id, "provider", SERVICE_ID, "connected")
    assert await here.call("ana") is None


@pytest.mark.parametrize("closed", ["gate", "app", "not tested", "address", "ID", "secret"])
async def test_without_the_providers_app_the_service_still_needs_its_setup(company, monkeypatch, closed):
    pack = {"app": {"shared": None}, "not tested": {"shared": {**SHARED, "verified": None}}, "address": {"address": None}}.get(closed, {})
    missing = {"ID": "HARTMESH_SIGN_IN_SERVICE_ID", "secret": "HARTMESH_SIGN_IN_SERVICE_SECRET"}.get(closed)
    here = company(settings={name: value for name, value in SETTINGS.items() if name != missing}, **pack)
    if closed == "gate":
        monkeypatch.setattr(service_catalog, "PROVIDER_APPS_READY", False)
    assert (here.view("dora")["status"], here.view("dora")["setup"]["state"]) == ("being-set-up", "needed")
    assert here.service.suggestible_entries("ana") == ()
    with pytest.raises(ConnectionRefusal) as refused:
        await here.begin("ana")
    assert refused.value.reason == "setup-needed"
    assert here.signer.calls() == []


async def test_an_own_app_that_does_not_work_is_not_replaced_behind_the_companys_back(company):
    here = company(own=True)
    with here.sessions.begin() as session:
        session.get(ConnectionClientRow, here.key).redirect_uri = "https://before.example.test/api/connections/callback"
    assert here.view("dora")["setup"]["state"] == "address-changed"
    with pytest.raises(ConnectionRefusal) as refused:
        await here.begin("ana")
    assert refused.value.reason == "setup-needed"


async def test_a_new_renewal_token_replaces_the_old_one(company):
    here = company()
    here.signer.rotates = True
    await here.connect("ana")
    seen = [here.tokens("ana")[1]]
    for _ in range(2):
        here.end_access("ana")
        assert await here.call("ana") is None
        seen.append(here.tokens("ana")[1])
    assert len(set(seen)) == 3
    assert [form["refresh_token"] for form in here.signer.requests_to("/fennel/token")[1:]] == seen[:2]


async def test_without_a_renewal_token_a_new_sign_in_is_needed_when_the_access_ends(company):
    here = company()
    here.signer.renews = False
    await here.connect("ana")
    assert here.tokens("ana")[1] is None
    here.end_access("ana")
    refused = await here.call("ana")
    assert (refused.reason, here.row("ana").state_reason) == ("needs-reconnect", "token-refused")
    assert refused.ask_admin is False


@BOTH_DATABASES
async def test_two_people_have_their_own_access_and_one_leaves_the_other_alone(company, database):
    here = company()
    assert await here.connect("ana") == "connected"
    here.signer.person = {"email": "ben@example.test", "org": "example.test"}
    assert await here.connect("ben") == "connected"
    assert (here.row("ana").account_label, here.row("ben").account_label) == ("ana@example.test", "ben@example.test")
    assert not set(here.tokens("ana")) & set(here.tokens("ben"))
    await here.disconnect("ana")
    here.end_access("ben")
    assert here.row("ana") is None and await here.call("ben") is None


async def test_nobody_can_come_back_with_the_sign_in_of_somebody_else(company):
    here = company()
    back = await here.browse(await here.begin("ana"))
    assert await here.come_back("ben", back) == "/workspace?connection_return=invalid"
    assert here.signer.requests_to("/fennel/token") == []
    await here.come_back("ana", back)
    assert (await here.outcome("ana"))["outcome"] == "connected"


@BOTH_DATABASES
async def test_nothing_made_at_the_old_address_is_sent_to_a_new_one(company, database):
    old = company()
    assert await old.connect("ana") == "connected"
    pending = await old.browse(await old.begin("ben"))
    old.end_access("ana")
    before = old.signer.calls()

    here = company(address="https://moved.example.test")
    refused = await here.call("ana")
    assert (refused.reason, refused.ask_admin) == ("needs-reconnect", False)
    assert here.view("ana")["personal"]["state_reason"] == "service-moved"
    assert here.signer.calls() == [] and old.signer.calls() == before
    # Signing in again is made at the new address, on the same connection.
    identifier = here.row("ana").id
    assert await here.connect("ana") == "reconnected"
    assert here.row("ana").id == identifier and here.row("ana").issued_hosts == ["fern-mail.example.test", "moved.example.test"]
    # Who was on the way at that moment has a code of the old one.
    await here.come_back("ben", pending)
    assert (await here.outcome("ben"))["outcome"] == "state-invalid" and here.row("ben") is None
    assert pending["code"] not in {form.get("code") for form in here.signer.requests_to("/fennel/token")}


async def test_the_pending_sign_in_remembers_the_app(company):
    here = company()
    await here.begin("ana")
    with here.sessions() as session:
        assert session.execute(sa.select(ServiceSignInRow.client_origin, ServiceSignInRow.client_id)).all() == [("provider", SERVICE_ID)]
        assert session.scalars(sa.select(ServiceConnectionRow)).all() == []
