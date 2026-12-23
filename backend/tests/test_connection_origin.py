"""Every reader of a connection asks with the app the connection was made with.

No release offers the provider's app yet, so the rows here are put in by hand.
A connection made with it must never send anything to the vendor, whoever reads
it, and one made with the company's own app goes on exactly as before.
"""

import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker
from support.provider_app import ADDRESS, NOW, SERVICE_ID, SERVICE_SECRET, SETTINGS, SHARED, WRAPPING, build, seed, write_pack

from app.connections import sign_in
from app.connections.accounts import cancellation_for
from app.connections.sign_in import callback
from deerflow.mcp import service_catalog, service_connections, service_credentials
from deerflow.mcp.service_connections import ConnectionNeedsReconnect, ServiceConnectionUnavailable
from deerflow.mcp.service_host_binding import client_hosts, connection_hosts
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow
from deerflow.persistence.user.access import DisabledIdentityRow, RoleLimitRow
from deerflow.persistence.user.model import UserRow

BACKEND = Path(__file__).resolve().parents[1]
# This one's entry has every address of its vendor's: authorize, token, cancel and resource.
SERVICE, KEY = "moss-crm", "moss"
CONNECTION = f"{SERVICE}-ana"
VENDOR = "moss.example.test"
TOKENS = {"access_token": "fresh-access", "token_type": "Bearer", "refresh_token": "fresh-renewal", "expires_in": 3600, "id_token": "e30.eyJvcmciOiAiZXhhbXBsZS50ZXN0In0."}  # {"org": "example.test"}


@pytest.fixture
def company(tmp_path, monkeypatch):
    """``company(...)`` gives the installation of the recorded answers, with ana's Moss made by the app named."""
    monkeypatch.setattr(service_catalog, "PROVIDER_APPS_READY", True)
    engines, sent = [], []
    previous = service_connections.get_connection_store()

    async def post(url, *, form=None, document=None, timeout=15, limit=None):
        sent.append((url, form or document))
        return sent.reply

    class Sent(list):
        reply = (200, TOKENS)

    sent = Sent()
    for module in (service_credentials, sign_in):
        monkeypatch.setattr(module, "post_service_json", post)

    def make(origin="provider", *, settings=SETTINGS, verification=False, **pack_options):
        pack = write_pack(tmp_path / "pack", **({"shared": SHARED, "address": ADDRESS} | pack_options))
        engine = sa.create_engine(f"sqlite:///{tmp_path / 'app.db'}")
        sa.event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA synchronous=OFF").close())
        engines.append(engine)
        for row in (ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow, UserRow, DisabledIdentityRow, RoleLimitRow):
            row.__table__.create(engine)
        sessions = sessionmaker(engine, expire_on_commit=False)
        service = build(pack, sessions, settings=settings, verification=verification)
        seed(sessions, service.catalog)
        with sessions.begin() as session:
            session.add_all(UserRow(id=person, email=f"{person}@example.test", system_role="admin" if person == "dora" else "user") for person in ("ana", "ben", "dora"))
            session.get(ConnectionClientRow, KEY).refused_at = None
            row = session.get(ServiceConnectionRow, CONNECTION)
            row.state, row.state_reason, row.client_origin = "connected", None, origin
            if origin == "provider":
                row.client_id = SERVICE_ID
                row.issued_hosts = ["moss-crm.example.test", "sign-in.example.test"]
        service_connections.set_connection_store(service.store)
        return SimpleNamespace(service=service, sessions=sessions, sent=sent, catalog=service.catalog)

    yield make
    service_connections.set_connection_store(previous)
    for engine in engines:
        engine.dispose()


def _hosts(sent):
    return {urlsplit(url).hostname for url, _ in sent}


def _view(company, person="ana"):
    return company.service.service_view(SERVICE, person, False)["personal"]


def _definition():
    return service_connections.stored_definitions(owner_user_id="ana", company=False)[f"my_{SERVICE}"]


def test_the_entry_for_the_providers_app_has_the_sign_in_services_addresses(company):
    catalog = company().catalog
    own, provider = catalog.entry(SERVICE), catalog.entry(SERVICE, "provider")
    assert own == catalog.entry(SERVICE, "own")
    assert (own.token_endpoint, own.revocation_endpoint, own.resource) == (f"https://{VENDOR}/token", f"https://{VENDOR}/revoke", "https://moss-crm.example.test/mcp")
    changed = {name: value for name, value in provider.model_dump().items() if value != own.model_dump()[name]}
    assert changed == {"authorization_endpoint": f"{ADDRESS}/{KEY}/authorize", "token_endpoint": f"{ADDRESS}/{KEY}/token", "issuer": ADDRESS, "revocation_endpoint": None, "resource": None}
    assert catalog.entry("fern-mail").authorize_params and catalog.entry("fern-mail", "provider").authorize_params == {}
    assert connection_hosts(provider) == ["moss-crm.example.test", "sign-in.example.test"]
    assert client_hosts(provider) == ["sign-in.example.test"]


@pytest.mark.parametrize(
    "changes",
    [{"address": None}, {"shared": None}, {"shared": {**SHARED, "verified": None}}],
    ids=["no address", "no app", "not tested"],
)
def test_there_is_no_entry_where_the_pack_does_not_offer_the_app(company, changes):
    catalog = company(**changes).catalog
    assert catalog.entry(SERVICE) is not None
    assert catalog.entry(SERVICE, "provider") is None


def test_an_app_not_tested_yet_is_there_in_verification_mode(company):
    assert company(verification=True, shared={**SHARED, "verified": None}).catalog.entry(SERVICE, "provider") is not None


def test_only_a_client_set_up_by_hand_can_be_the_providers(company):
    catalog = company().catalog
    for service in ("larch-notes", "hazel-pay", "birch-board"):
        assert catalog.entry(service, "provider") is None


def test_the_registration_comes_from_the_rows_or_from_the_settings(company):
    store = company().service.store
    with store.transaction(write=True) as session:
        own, provider = store.registration(session, KEY, "own"), store.registration(session, KEY, "provider")
        assert (own.client_id, own.secret, own.hosts) == ("moss-app", "moss-app-secret", (VENDOR,))
        assert (provider.client_id, provider.secret, provider.hosts, provider.redirect_uri) == (SERVICE_ID, SERVICE_SECRET, ("sign-in.example.test",), store.return_address)
        # The provider's app needs no row, and the company's own no setting.
        assert store.registration(session, "reed", "own") is None
        assert store.registration(session, "reed", "provider") == provider
    assert SERVICE_SECRET not in repr(provider) and "moss-app-secret" not in repr(own)


@pytest.mark.parametrize("missing", list(SETTINGS))
def test_without_both_settings_there_is_no_registration_of_the_provider(company, missing):
    store = company(settings={name: value for name, value in SETTINGS.items() if name != missing}).service.store
    with store.transaction() as session:
        assert store.registration(session, KEY, "provider") is None
        assert store.registration(session, KEY, "own") is not None


@pytest.mark.parametrize("origin", ["own", "provider"])
def test_a_working_connection_reads_as_working_with_either_app(company, origin):
    here = company(origin)
    view = _view(here)
    assert (view["state"], view["state_reason"], view["can_cancel_at_service"]) == ("connected", None, origin == "own")
    definition = _definition()
    assert (definition.enabled, definition.service_connection["unusable"]) == (True, None)
    assert [name for name, scope, _ in service_connections.needing_reconnect("ana") if (name, scope) == ("Moss CRM", "personal")] == []
    [moved] = [row for row in here.service.pack()["moved"] if row["service_id"] == SERVICE] or [None]
    assert moved is None


@pytest.mark.parametrize("origin", ["own", "provider"])
def test_disconnecting_cancels_with_the_companys_own_app_only(company, origin):
    here = company(origin)
    with here.service.store.transaction(write=True) as session:
        cancellation = cancellation_for(here.service, session.get(ServiceConnectionRow, CONNECTION), session)
    assert (cancellation is None) == (origin == "provider")


@pytest.mark.parametrize("origin", ["own", "provider"])
def test_a_renewal_goes_to_the_app_the_connection_was_made_with(company, origin):
    here = company(origin)
    # The own app of the company is of no concern to a connection of the provider's.
    if origin == "provider":
        with here.sessions.begin() as session:
            session.delete(session.get(ConnectionClientRow, KEY))
    with here.sessions.begin() as session:
        session.get(ServiceConnectionRow, CONNECTION).access_expires_at = 1.0

    async def operation(headers):
        return headers["Authorization"]

    assert asyncio.run(service_credentials.authorized_operation(_definition(), operation)) == "Bearer fresh-access"
    [(url, form)] = here.sent
    common = {"grant_type": "refresh_token", "refresh_token": "fictional-renewal"}
    if origin == "own":
        assert (url, form) == (f"https://{VENDOR}/token", {**common, "client_id": "moss-app", "client_secret": "moss-app-secret", "resource": "https://moss-crm.example.test/mcp"})
    else:
        assert (url, form) == (f"{ADDRESS}/{KEY}/token", {**common, "client_id": SERVICE_ID, "client_secret": SERVICE_SECRET})
    with here.sessions() as session:
        assert session.get(ServiceConnectionRow, CONNECTION).client_origin == origin


def test_a_renewal_without_the_settings_sends_nothing_and_keeps_the_connection(company):
    here = company(settings={})
    with here.sessions.begin() as session:
        session.get(ServiceConnectionRow, CONNECTION).access_expires_at = 1.0

    async def operation(headers):
        raise AssertionError("The call must not be made")

    with pytest.raises(ServiceConnectionUnavailable) as refused:
        asyncio.run(service_credentials.authorized_operation(_definition(), operation))
    # The company has its own app here, so a new sign-in would help.
    assert refused.value.reason == "needs-reconnect"
    assert here.sent == [] and _view(here)["state"] == "needs-reconnect"
    with here.sessions() as session:
        assert session.get(ServiceConnectionRow, CONNECTION).state == "connected"


def test_a_refused_installation_leaves_the_companys_own_app_unmarked(company):
    here = company()
    here.sent.reply = (401, {"error": "invalid_client"})
    with here.sessions.begin() as session:
        session.get(ServiceConnectionRow, CONNECTION).access_expires_at = 1.0
        # Even where both happen to have one ID.
        session.get(ConnectionClientRow, KEY).client_id = SERVICE_ID

    async def operation(headers):
        return None

    with pytest.raises(ServiceConnectionUnavailable):
        asyncio.run(service_credentials.authorized_operation(_definition(), operation))
    with here.sessions() as session:
        assert session.get(ConnectionClientRow, KEY).refused_at is None


def test_another_address_of_the_service_gets_nothing_that_was_made_at_the_old_one(company):
    here = company(address="https://moved.example.test")
    assert (_view(here)["state"], _view(here)["state_reason"]) == ("needs-reconnect", "service-moved")
    assert _definition().service_connection["unusable"] == "needs-reconnect"
    assert {"service_id": SERVICE, "connections": 1, "client": False} in here.service.pack()["moved"]

    async def operation(headers):
        raise AssertionError("The call must not be made")

    with pytest.raises(ConnectionNeedsReconnect):
        asyncio.run(service_credentials.authorized_operation(_definition(), operation))
    assert here.sent == []


@pytest.mark.parametrize("closed", ["gate", "app"])
def test_a_connection_of_an_app_that_is_not_there_is_kept_and_not_used(company, monkeypatch, closed):
    here = company(**({"shared": None} if closed == "app" else {}))
    if closed == "gate":
        monkeypatch.setattr(service_catalog, "PROVIDER_APPS_READY", False)
    # The company has its own app here, so a new sign-in would help.
    reason = {"gate": "no-longer-offered", "app": "needs-reconnect"}[closed]
    assert _view(here)["state"] == reason
    definition = _definition()
    assert (definition.enabled, definition.service_connection["unusable"]) == (False, reason)
    assert not [row for row in here.service.pack()["moved"] if row["service_id"] == SERVICE]

    async def operation(headers):
        raise AssertionError("The call must not be made")

    with pytest.raises(ServiceConnectionUnavailable) as refused:
        asyncio.run(service_credentials.authorized_operation(definition, operation))
    assert refused.value.reason == reason
    assert here.sent == []
    # The service itself, its switch and the connections of the own app stay as they are.
    assert here.service.service_view(SERVICE, "dora", True)["name"] == "Moss CRM"
    assert here.service.service_view("fern-mail", "ana", False)["personal"]["state"] == "connected"


def _pending(here, origin):
    state = "a-state"
    hashed = sign_in._hash(state)
    entry = here.catalog.entry(SERVICE, origin) or here.catalog.entry(SERVICE)
    with here.sessions.begin() as session:
        session.add(
            ServiceSignInRow(
                state_hash=hashed,
                user_id="ana",
                service_id=SERVICE,
                scope="personal",
                client_id=SERVICE_ID if origin == "provider" else "moss-app",
                client_origin=origin,
                code_verifier_enc=here.service.store.cipher.wrap(sign_in._verifier_variable(hashed, entry, origin), "a-verifier"),
                return_to="/workspace",
                created_at=NOW,
                expires_at=NOW.replace(year=9999),
            )
        )

    def finish(**parameters):
        assert asyncio.run(callback(here.service, user="ana", administrator=False, parameters={"state": state, "code": "a-code", **parameters})) == "/workspace?connection_return=1"
        with here.sessions() as session:
            return session.get(ServiceSignInRow, hashed).outcome, session.get(ServiceConnectionRow, CONNECTION)

    return finish


@pytest.mark.parametrize("origin", ["own", "provider"])
def test_a_sign_in_ends_with_the_app_it_began_with(company, origin):
    # The connection belongs to the other app until now, and keeps its ID.
    here = company("own" if origin == "provider" else "provider")
    outcome, row = _pending(here, origin)()
    assert outcome == "reconnected"
    [(url, form)] = here.sent
    assert (url, form["client_id"], form["client_secret"]) == ((f"{ADDRESS}/{KEY}/token", SERVICE_ID, SERVICE_SECRET) if origin == "provider" else (f"https://{VENDOR}/token", "moss-app", "moss-app-secret"))
    assert ("resource" in form) == (origin == "own")
    assert (row.client_origin, row.client_id, row.private_account) == (origin, form["client_id"], False if origin == "provider" else None)
    assert row.issued_hosts == (["moss-crm.example.test", "sign-in.example.test"] if origin == "provider" else ["moss-crm.example.test", VENDOR])


@pytest.mark.parametrize("gone", ["app", "settings"])
def test_a_sign_in_whose_app_is_gone_exchanges_nothing(company, gone):
    here = company("own", **({"shared": None} if gone == "app" else {"settings": {}}))
    outcome, row = _pending(here, "provider")()
    assert (outcome, row.client_origin, here.sent) == ("setup-needed", "own", [])


def test_a_refused_installation_at_signing_in_leaves_the_companys_own_app_unmarked(company):
    here = company()
    with here.sessions.begin() as session:
        session.get(ConnectionClientRow, KEY).client_id = SERVICE_ID
    here.sent.reply = (401, {"error": "invalid_client"})
    outcome, _ = _pending(here, "provider")()
    assert outcome == "sign-in-unreachable"
    with here.sessions() as session:
        assert session.get(ConnectionClientRow, KEY).refused_at is None


def test_a_new_sign_in_still_begins_with_the_companys_own_app(company):
    here = company()
    url = asyncio.run(sign_in.start(here.service, SERVICE, scope="personal", user="ben", administrator=False, return_to="/workspace", product="Test"))
    assert urlsplit(url).hostname == VENDOR
    with here.sessions() as session:
        assert session.scalars(sa.select(ServiceSignInRow.client_origin)).all() == ["own"]


def test_only_connections_of_the_own_app_count_when_that_app_is_removed(company):
    here = company()
    with here.sessions.begin() as session:
        session.get(ConnectionClientRow, KEY).client_id = SERVICE_ID
        session.get(ServiceConnectionRow, f"{SERVICE}-company").client_id = SERVICE_ID
    assert here.service.clear_client(KEY, operator=True)["connections"] == 1


def test_only_connections_of_the_own_app_are_bound_to_the_vendors_hosts(company):
    here = company()
    with here.sessions.begin() as session:
        for identifier in (CONNECTION, "fern-mail-ana"):
            session.get(ServiceConnectionRow, identifier).issued_hosts = None
    assert here.service.store.bind_legacy_credentials() == (1, 0)
    with here.sessions() as session:
        assert session.get(ServiceConnectionRow, CONNECTION).issued_hosts is None
        assert session.get(ServiceConnectionRow, "fern-mail-ana").issued_hosts == ["fennel.example.test", "fern-mail.example.test"]


def test_an_unreadable_secret_of_the_own_app_is_no_fault_of_the_providers(company):
    here = company()
    with here.sessions.begin() as session:
        client = session.get(ConnectionClientRow, KEY)
        # Even where both happen to have one ID.
        client.client_id, client.client_secret_enc = SERVICE_ID, "not readable"
    assert (_view(here)["state"], _view(here)["state_reason"]) == ("connected", None)
    definition = _definition()
    assert (definition.enabled, definition.service_connection["unusable"]) == (True, None)


def test_a_missing_own_app_does_not_send_a_person_of_the_providers_to_an_administrator(company):
    here = company()
    with here.sessions.begin() as session:
        session.delete(session.get(ConnectionClientRow, KEY))
        row = session.get(ServiceConnectionRow, CONNECTION)
        row.state, row.state_reason = "needs-reconnect", "renewal-refused"
    assert ("Moss CRM", "personal", False) in service_connections.needing_reconnect("ana")


def test_a_connection_of_the_provider_does_not_renew_the_registration_of_the_own_app(company):
    here = company()
    with here.sessions.begin() as session:
        row = session.get(ServiceConnectionRow, "larch-notes-ana")
        row.client_origin, row.issued_hosts = "provider", ["sign-in.example.test"]
    url = asyncio.run(sign_in.start(here.service, "larch-notes", scope="personal", user="ana", administrator=False, return_to="/workspace", product="Test"))
    assert "client_id=larch-app" in url and here.sent == []


def test_a_secret_read_for_use_is_rewrapped_and_one_only_looked_at_is_not(company):
    here = company(settings={"HARTMESH_PROVIDER_KEYS_SECRET": "y" * 40, "HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS": WRAPPING["HARTMESH_PROVIDER_KEYS_SECRET"]})
    store = here.service.store
    for for_use in (False, True):
        with store.transaction(write=True) as session:
            assert store.registration(session, KEY, "own", for_use=for_use).secret == "moss-app-secret"
        with here.sessions() as session:
            assert store.inspect_client(session.get(ConnectionClientRow, KEY)).under_previous is not for_use


# These read what an entry says about the service itself: its name, tools, texts and MCP address. They send nothing to a token address.
READS_THE_SERVICE_ONLY = {
    "app/connections/accounts.py:read_connections",
    "app/connections/personal_grants.py:_change",
    "app/connections/personal_grants.py:_list",
    "app/connections/probes.py:_enabled",
    "app/connections/sign_in.py:_entry",
    "packages/harness/deerflow/agent_instances/connections.py:list_connections",
    "packages/harness/deerflow/mcp/service_answers.py:_rules",
    "packages/harness/deerflow/mcp/service_connections.py:probe_service_key",
    "packages/harness/deerflow/mcp/tools.py:omitted",
}


def _entries_without_an_app():
    for package in ("app", "packages/harness/deerflow"):
        for path in sorted((BACKEND / package).rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            if ".entry(" not in text:
                continue
            functions = [node for node in ast.walk(ast.parse(text)) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
            for call in ast.walk(ast.parse(text)):
                if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "entry" and ast.unparse(call.func.value).rpartition(".")[2] in {"catalog", "catalogue"}):
                    continue
                if len(call.args) + len(call.keywords) > 1:
                    continue
                inside = [function for function in functions if function.lineno <= call.lineno <= function.end_lineno]
                name = max(inside, key=lambda function: function.lineno).name if inside else ""
                yield f"{path.relative_to(BACKEND).as_posix()}:{name}", ast.unparse(call.args[0])


def test_no_reader_of_a_connection_asks_for_an_entry_without_its_app():
    found = set(_entries_without_an_app())
    assert not {place for place, argument in found if argument.endswith(".service_id")}
    assert {place for place, _ in found} == READS_THE_SERVICE_ONLY, "Pass the connection's client_origin, or list the function if it reads no connection's addresses."
