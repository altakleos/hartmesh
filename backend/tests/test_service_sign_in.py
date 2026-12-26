"""Drive browser sign-in and return against an offline provider and real database."""

import asyncio
import base64
import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker
from support.service_endpoint_stub import Reply, ServiceEndpointStub, route_service_stubs
from support.service_examples import EXAMPLE_PACK

from app.connections.accounts import disconnect, read_connections
from app.connections.cipher import connections_cipher
from app.connections.service import ConnectionService
from app.connections.sign_in import callback, start
from app.connections.store import ConnectionRefusal, ConnectionStore
from deerflow.agent_instances.connections import catalogue_binding
from deerflow.mcp.personal_network import personal_httpx_client_factory
from deerflow.mcp.service_catalog import load_service_pack
from deerflow.mcp.service_host_binding import client_hosts
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow

RETURN = "https://workspace.example/api/connections/callback"


@pytest.fixture(params=["sample-notes", "sample-mail"])
def install(request, tmp_path, monkeypatch):
    with ServiceEndpointStub(request.param) as provider:
        route_service_stubs(monkeypatch, provider)
        entry = json.loads((EXAMPLE_PACK / "connections" / "services" / f"{request.param}.json").read_text(encoding="utf-8"))
        for field, endpoint in dict(mcp_url="mcp", authorization_endpoint="authorize", token_endpoint="token", registration_endpoint="register", revocation_endpoint="revoke", resource="mcp").items():
            if entry.get(field) is not None:
                entry[field] = provider.endpoint(endpoint)
        entry["issuer"] = provider.origin
        entry["account_label"] = {"from": "id-token", "claim": "email"}
        entry.setdefault("scopes", []).append("openid")
        pack = tmp_path / "product"
        (pack / "connections" / "services").mkdir(parents=True)
        (pack / "pack.json").write_bytes((EXAMPLE_PACK / "pack.json").read_bytes())
        (pack / "connections/connections.json").write_bytes((EXAMPLE_PACK / "connections/connections.json").read_bytes())
        (pack / "connections" / "services" / f"{request.param}.json").write_text(json.dumps(entry), encoding="utf-8")
        engine = sa.create_engine(f"sqlite:///{tmp_path / 'app.db'}", connect_args={"timeout": 30})
        for row in [UserRow, DisabledIdentityRow, ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow]:
            row.__table__.create(engine)
        try:
            sessions = sessionmaker(engine)
            cipher = connections_cipher({"HARTMESH_PROVIDER_KEYS_SECRET": "A" * 40})
            service = ConnectionService(ConnectionStore(sessions, cipher, load_service_pack(pack, verification=True)), verification=True, return_address=RETURN, secret="set", read_extensions=lambda: {})
            with sessions.begin() as db:
                db.add(UserRow(id="manager", email="manager@example.com", system_role="admin"))
                db.add(ConnectionServiceRow(service_id=provider.profile, enabled=True, enabled_by="admin", enabled_at=datetime.now(UTC)))
                if entry["client"] == "provided":
                    db.add(
                        ConnectionClientRow(
                            client_key=entry["client_key"],
                            client_id=provider.client_id,
                            client_secret_enc=cipher.wrap(f"connection-client:{entry['client_key']}:secret", provider.client_secret),
                            source="provided",
                            issued_hosts=client_hosts(service.catalog.entry(provider.profile)),
                            redirect_uri=RETURN,
                            set_by="admin",
                            set_at=datetime.now(UTC),
                        )
                    )
            yield SimpleNamespace(provider=provider, service=service, sessions=sessions, slug=provider.profile)
        finally:
            engine.dispose()


async def begin(install, *, user="ana", admin=False, scope="personal", path="/workspace/thread?tab=files"):
    return await start(install.service, install.slug, scope=scope, user=user, administrator=admin, return_to=path, product="Company Assistant")


async def approve(url):
    async with personal_httpx_client_factory() as client:
        result = await client.get(url)
    assert result.status_code == 302
    return {k: v[0] for k, v in parse_qs(urlsplit(result.headers["location"]).query).items()}


@pytest.mark.asyncio
async def test_sign_in_reconnect_and_disconnect_keep_the_proof_and_credentials_at_the_gateway(install, caplog, tmp_path):
    """The server uses single-use proof, ignores registration secrets, and cancels only after disconnect."""
    caplog.set_level(logging.DEBUG)
    collected = []
    provider, service = install.provider, install.service
    provider.registration_extra = {"client_secret": "unwanted", "registration_client_uri": provider.lure}
    provider.account_email = "Ana@example.test"
    provider.expires_in = None
    current_id = None
    for outcome in ("connected", "reconnected"):
        url = await begin(install)
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert query["scope"].split() == list(service.catalog.entry(install.slug).scopes)
        returned = await approve(url)
        with install.sessions() as db:
            state = db.get(ServiceSignInRow, hashlib.sha256(query["state"].encode()).hexdigest())
            verifier = service.store.cipher.unwrap(f"service-sign-in:{state.state_hash}:verifier", state.code_verifier_enc).key
            assert query["code_challenge"] == base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        assert await callback(service, user="ana", administrator=False, parameters=returned) == "/workspace/thread?tab=files&connection_return=1"
        # A replay cannot exchange the same code again or overwrite the outcome.
        calls = provider.calls()
        assert await callback(service, user="ana", administrator=False, parameters=returned) == "/workspace/thread?tab=files&connection_return=1"
        assert provider.calls() == calls
        with install.sessions() as db:
            row = db.scalars(sa.select(ServiceConnectionRow)).one()
            assert row.id == (current_id or row.id)
            current_id = row.id
            assert row.access_expires_at is None and row.account_label == provider.account_email
            assert row.connected_by == row.owner_user_id == "ana"
            refresh = service.store.open(f"service-connection:{row.id}:refresh", row.refresh_token_enc).key
            access = service.store.open(f"service-connection:{row.id}:access", row.access_token_enc).key
            collected.extend((access, refresh, verifier))
            assert refresh not in row.refresh_token_enc
        assert read_connections(service, "ana", False, returned=True)["returned"]["outcome"] == outcome
        assert read_connections(service, "ana", False, returned=True)["returned"] is None
    cancelled = await disconnect(service, install.slug, scope="personal", user="ana", administrator=False)
    requests = provider.bodies(urlsplit(provider.endpoint("revoke")).path)
    if install.slug == "sample-mail":
        assert cancelled is None and not requests
    else:
        assert cancelled is True
        assert parse_qs(requests[-1].decode())["token"] == [refresh]
    # Exercise the actual database file as well as the public settings view.
    public_outputs = [repr(read_connections(service, "ana", True)), caplog.text, url]
    files = [file.read_bytes() for file in tmp_path.rglob("*") if file.is_file()]
    for secret in (*collected, provider.client_secret):
        assert all(secret not in output for output in public_outputs)
        assert all(secret.encode() not in contents for contents in files)
    with install.sessions() as db:
        assert db.scalars(sa.select(ServiceConnectionRow)).all() == []
        if provider.profile == "sample-notes":
            assert db.get(ConnectionClientRow, "sample-notes").client_secret_enc is None
            assert len(provider.bodies("/register")) == 1


@pytest.mark.asyncio
async def test_wrong_user_expiry_role_loss_and_denial_do_not_exchange(install):
    """Only the original, still authorized session can redeem an unexpired state."""
    service = install.service
    with pytest.raises(ConnectionRefusal, match="administrator"):
        await begin(install, scope="company")
    url = await begin(install, scope="company", admin=True, path="/workspace#fragment")
    params = await approve(url)
    assert await callback(service, user="other", administrator=True, parameters=params) == "/workspace?connection_return=invalid"
    assert await callback(service, user="ana", administrator=False, parameters=params) == "/workspace?connection_return=1"
    assert read_connections(service, "ana", False, returned=True)["returned"]["outcome"] == "not-administrator"
    for expected in ("state-expired", "declined", "service-refused"):
        params = await approve(await begin(install))
        if expected == "state-expired":
            with install.sessions.begin() as db:
                row = db.get(ServiceSignInRow, hashlib.sha256(params["state"].encode()).hexdigest())
                row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        elif expected == "declined":
            params.update(error="access_denied", error_description="details")
        else:
            params["iss"] = "https://other.test"
        await callback(service, user="ana", administrator=False, parameters=params)
        result = read_connections(service, "ana", False, returned=True)["returned"]
        assert (result["outcome"], result["detail"]) == (expected, None)
    assert not install.provider.bodies("/token")


@pytest.mark.asyncio
async def test_refused_registration_or_replaced_client_never_creates_partial_access(install):
    """Only the administrator sees service details. A rejected client is tagged and its replacement starts with fresh registration."""
    provider, service = install.provider, install.service
    if install.slug == "sample-notes":
        for administrator, reply in (
            (False, Reply(401, {"error": "bad_registration", "error_description": "some details"})),
            (True, Reply(400, {"error": "bad_registration", "error_description": "some details"})),
            (True, Reply(200, {})),
            (False, Reply(201, {"client_id": "n" * 256})),
        ):
            provider.registration_reply = reply
            with pytest.raises(ConnectionRefusal) as denied:
                await begin(install, admin=administrator)
            assert (denied.value.status, denied.value.reason) == (502, "registration-refused")
            assert ("service_message" in denied.value.extra) == (administrator and "error" in reply.body)
        with install.sessions() as db:
            assert not db.scalars(sa.select(ConnectionClientRow)).all()
            assert not db.scalars(sa.select(ServiceSignInRow)).all()
        provider.registration_reply = None

    params = await approve(await begin(install))
    provider.exchange_reply = Reply(401, {"error": "invalid_client", "error_description": "bad\nregistration " + "x" * 240})
    await callback(service, user="ana", administrator=True, parameters=params)
    result = read_connections(service, "ana", True, returned=True)["returned"]
    assert result["outcome"] == "exchange-failed" and result["detail"].startswith("invalid_client: badregistration")
    assert len(result["detail"]) == 200
    with install.sessions() as db:
        registration = db.scalars(sa.select(ConnectionClientRow)).one()
        old = registration.client_id
        assert registration.refused_at
        assert db.scalars(sa.select(ServiceConnectionRow)).all() == []
    provider.exchange_reply = None
    if install.slug == "sample-mail":
        with pytest.raises(ConnectionRefusal) as refused:
            await begin(install)
        assert refused.value.reason == "setup-needed"
        service.set_client("sample-suite", provider.client_id, provider.client_secret, "admin")
        assert await begin(install)
    else:
        assert await begin(install)
        with install.sessions() as db:
            registration = db.scalars(sa.select(ConnectionClientRow)).one()
            assert registration.client_id != old and registration.refused_at is None


@pytest.mark.asyncio
async def test_concurrent_starts_bound_pending_states_and_only_one_callback_can_exchange(install):
    """Parallel starts share registrations, cap verifier storage per person, and replays never initiate a second exchange."""
    others = await begin(install, user="ben")
    urls = await asyncio.gather(*(begin(install) for _ in range(12)))
    with install.sessions() as db:
        rows = db.scalars(sa.select(ServiceSignInRow).where(ServiceSignInRow.user_id == "ana")).all()
        assert len(rows) == 10
        retained = {row.state_hash for row in rows}
    params = await approve(next(url for url in urls if hashlib.sha256(parse_qs(urlsplit(url).query)["state"][0].encode()).hexdigest() in retained))
    results = await asyncio.gather(*(callback(install.service, user="ana", administrator=False, parameters=params) for _ in range(3)))
    assert len(set(results)) == 1 and results[0].endswith("connection_return=1")
    assert len(install.provider.bodies("/token")) == 1
    assert await callback(install.service, user="ben", administrator=False, parameters=await approve(others)) == results[0]


@pytest.mark.asyncio
async def test_endpoint_redirects_and_transport_refusal_leave_existing_credentials_untouched(install):
    """A failed reconnect preserves the working account and no credential is sent to a different origin."""
    provider, service = install.provider, install.service
    params = await approve(await begin(install))
    await callback(service, user="ana", administrator=False, parameters=params)
    with install.sessions() as db:
        old = db.scalars(sa.select(ServiceConnectionRow)).one().access_token_enc
    params = await approve(await begin(install))
    provider.redirects["/token"] = provider.lure
    await callback(service, user="ana", administrator=False, parameters=params)
    assert read_connections(service, "ana", False, returned=True)["returned"]["outcome"] == "exchange-failed"
    with install.sessions() as db:
        assert db.scalars(sa.select(ServiceConnectionRow)).one().access_token_enc == old
    assert not any("well-known" in path for _, path in provider.calls())
    provider.redirects.clear()
    provider.revocation_status = 500
    assert await disconnect(service, install.slug, scope="personal", user="ana", administrator=False) is (None if install.slug == "sample-mail" else False)
    with install.sessions() as db:
        assert db.scalars(sa.select(ServiceConnectionRow)).all() == []


@pytest.mark.asyncio
async def test_switched_off_or_changed_service_refuses_pending_sign_in_and_missing_secrets_still_allow_removal(install):
    """Recheck eligibility after the user comes back, and remove unreadable local credentials without a remote request."""
    service = install.service
    params = await approve(await begin(install))
    with install.sessions.begin() as db:
        db.get(ConnectionServiceRow, install.slug).enabled = False
    await callback(service, user="ana", administrator=False, parameters=params)
    assert read_connections(service, "ana", False, returned=True)["returned"]["outcome"] == "service-off"
    assert not install.provider.bodies("/token")
    with install.sessions.begin() as db:
        db.get(ConnectionServiceRow, install.slug).enabled = True
    await callback(service, user="ana", administrator=False, parameters=await approve(await begin(install)))
    with install.sessions.begin() as db:
        row = db.scalars(sa.select(ServiceConnectionRow)).one()
        row.refresh_token_enc = "unreadable"
    before = install.provider.calls()
    assert await disconnect(service, install.slug, scope="personal", user="ana", administrator=False) is None
    assert install.provider.calls() == before


@pytest.mark.asyncio
async def test_settings_and_direct_removal_only_reveal_the_callers_personal_connections(install, monkeypatch, tmp_path):
    """Company status is read-only for staff; even an administrator cannot inspect or delete a colleague's personal account."""
    svc = install.service
    path = tmp_path / "extensions.json"
    path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr("deerflow.config.extensions_config.ExtensionsConfig.resolve_config_path", lambda: path)
    for who, scope in [("ana", "personal"), ("manager", "company")]:
        await callback(svc, user=who, administrator=who == "manager", parameters=await approve(await begin(install, user=who, scope=scope, admin=who == "manager")))
    reader = read_connections(svc, "ana", False)["services"][0]
    assert reader["company"] == {"state": "connected", "choice": "with"} and reader["personal"]["state"] == "connected"
    admin = read_connections(svc, "manager", True)["services"][0]
    assert admin["personal"] is None and admin["company"]["connected_by"] == "manager"
    with pytest.raises(ConnectionRefusal) as absent:
        await disconnect(svc, install.slug, scope="personal", user="manager", administrator=True)
    assert absent.value.reason == "not-connected"
    with pytest.raises(ConnectionRefusal) as refused:
        await disconnect(svc, install.slug, scope="company", user="ana", administrator=False)
    assert refused.value.reason == "not-administrator"
    with install.sessions() as db:
        company = db.scalars(sa.select(ServiceConnectionRow).where(ServiceConnectionRow.scope == "company")).one()
        key = catalogue_binding(company.id)
    grant = {"given_by": "admin", "given_at": "2026-01-01T00:00:00Z"}
    unrelated = catalogue_binding("another-row")
    raw = {"agentConnections": {"agents": {"first": {key: grant, unrelated: grant}, "second": {key: grant}, "elsewhere": {unrelated: grant}, "missing": {key: grant}}}}
    with install.sessions.begin() as db:
        db.execute(sa.text("CREATE TABLE agent_instances (id TEXT PRIMARY KEY, status TEXT NOT NULL, sharing TEXT NOT NULL)"))
        db.execute(sa.text("INSERT INTO agent_instances VALUES ('first','suspended','shared'),('second','deleted','shared'),('elsewhere','active','shared')"))
    path.write_text(json.dumps(raw), encoding="utf-8")
    svc.read_extensions = lambda: json.loads(path.read_text(encoding="utf-8"))
    assert read_connections(svc, "manager", True)["services"][0]["company"]["agent_count"] == 1
    assert await disconnect(svc, install.slug, scope="company", user="manager", administrator=True) is (None if install.slug == "sample-mail" else True)
    remaining = path.read_text(encoding="utf-8")
    assert key not in remaining and unrelated in remaining
    assert read_connections(svc, "ana", False)["services"][0]["personal"]["state"] == "connected"


@pytest.mark.asyncio
async def test_gateway_callback_always_redirects_and_only_exposes_server_recorded_outcome(install, monkeypatch):
    """The browser receives a safe return marker, anti-caching headers, and one notice for the original caller."""
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from app.connections import sign_in_routes as routes
    from app.gateway.auth_middleware import _is_public
    from app.gateway.refusals import refusal_handler
    from deerflow.agent_instances.contract import Refusal

    app = FastAPI()
    app.state.connection_service = install.service
    app.include_router(routes.router, prefix="/api/connections")
    app.add_exception_handler(Refusal, refusal_handler)

    async def optional(request):
        return SimpleNamespace(id=request.headers["test-user"]) if "test-user" in request.headers else None

    async def role(request):
        return request.headers.get("test-user") == "manager"

    async def caller(request):
        return request.headers["test-user"], await role(request)

    monkeypatch.setattr(routes, "get_optional_user_from_request", optional)
    monkeypatch.setattr(routes, "is_admin_user", role)
    monkeypatch.setattr(routes, "_caller", caller)
    monkeypatch.setattr(routes, "get_config", lambda: None)
    monkeypatch.setattr(routes, "get_product", lambda cfg: SimpleNamespace(name="Example"))
    assert _is_public("/api/connections/callback")
    assert not _is_public("/api/connections")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://workspace.example") as browser:
        path = "/api/connections"
        start_reply = await browser.post(f"{path}/{install.slug}/sign-in", headers={"test-user": "ana"}, json={"scope": "personal", "return_to": "/workspace/chat?tab=files&connection_return=invalid"})
        assert start_reply.status_code == 200
        params = await approve(start_reply.json()["authorize_url"])
        for headers, destination in [
            ({}, "/login?next=%2Fworkspace%3Fconnection_return%3Dinvalid"),
            ({"authorization": "Bearer invalid", "test-user": "ana"}, "/login?next=%2Fworkspace%3Fconnection_return%3Dinvalid"),
            ({"test-user": "manager"}, "/workspace?connection_return=invalid"),
            ({"test-user": "ana"}, "/workspace/chat?tab=files&connection_return=1"),
        ]:
            reply = await browser.get(f"{path}/callback", params=params, headers=headers)
            assert reply.status_code == 303
            assert reply.headers["location"] == destination
            assert reply.headers["referrer-policy"] == "no-referrer" and reply.headers["cache-control"] == "no-store"
        assert (await browser.get(path, headers={"test-user": "ana"}, params={"connection_error": "forged"})).json()["returned"] is None
        notice = await browser.get(path, headers={"test-user": "ana"}, params={"returned": "1"})
        assert notice.json()["returned"] == {"outcome": "connected", "service_id": install.slug, "scope": "personal", "detail": None}
        assert (await browser.get(path, headers={"test-user": "ana"}, params={"returned": "1"})).json()["returned"] is None
        removed = await browser.delete(f"{path}/{install.slug}", params={"scope": "personal"}, headers={"test-user": "ana"})
        assert removed.json() == {"revoked": None if install.slug == "sample-mail" else True}


@pytest.mark.asyncio
@pytest.mark.parametrize("install", ["sample-mail", "sample-calendar", "sample-crm", "sample-notes", "sample-desk", "sample-board"], indirect=True)
async def test_catalogued_sign_in_methods_exchange_and_only_use_their_own_configured_endpoints(install):
    """Each provided or automatically registered profile exchanges with its configured authentication, resource, scopes and cancellation policy."""
    svc, provider = install.service, install.provider
    entry = svc.catalog.entry(install.slug)
    url = await begin(install)
    query = parse_qs(urlsplit(url).query)
    assert query.get("scope", [""])[0].split() == list(entry.scopes)
    params = await approve(url)
    params.pop("iss", None)
    await callback(svc, user="ana", administrator=False, parameters=params)
    body = parse_qs(provider.bodies("/token")[0].decode())
    assert body.get("resource") == ([entry.resource] if entry.resource else None)
    assert body.get("client_secret") == ([provider.client_secret] if entry.client == "provided" else None)
    assert read_connections(svc, "ana", False, returned=True)["returned"]["outcome"] == "connected"
    assert await disconnect(svc, install.slug, user="ana", scope="personal", administrator=False) is (True if entry.revocation_endpoint else None)


@pytest.mark.asyncio
async def test_transport_failure_is_recorded_at_return_and_unreadable_setup_is_refused_at_start(install):
    """Private DNS answers send no token request. An unreadable provided client retains its existing registration."""
    provider, service = install.provider, install.service
    params = await approve(await begin(install))
    provider_count = len(provider.bodies("/token"))
    import ipaddress
    from unittest.mock import patch

    from deerflow.mcp import personal_network

    with patch.object(personal_network, "resolve_host_addresses", return_value=[ipaddress.ip_address("127.0.0.1")]):
        await callback(service, user="ana", administrator=False, parameters=params)
    assert read_connections(service, "ana", False, returned=True)["returned"]["outcome"] == "unreachable"
    assert len(provider.bodies("/token")) == provider_count
    if install.slug == "sample-mail":
        with install.sessions.begin() as db:
            db.get(ConnectionClientRow, "sample-suite").client_secret_enc = "unreadable"
        with pytest.raises(ConnectionRefusal) as refused:
            await begin(install)
        assert refused.value.reason == "setup-needed" and refused.value.extra["cause"] == "secret-unreadable"


@pytest.mark.asyncio
@pytest.mark.parametrize("install", ["sample-mail"], indirect=True)
async def test_missing_installation_secret_limits_the_service_list_and_removes_only_local_access(install):
    """Losing the installation secret hides other accounts and makes disconnect local-only."""
    svc, provider = install.service, install.provider
    await callback(svc, user="ana", administrator=False, parameters=await approve(await begin(install)))
    svc.reason = "no-secret"
    svc.store.cipher = None
    before = provider.calls()
    assert read_connections(svc, "colleague", False)["services"] == []
    assert read_connections(svc, "manager", True)["services"] == []
    own = read_connections(svc, "ana", False)
    assert not own["sign_in"] and own["services"][0]["personal"] is not None
    with pytest.raises(ConnectionRefusal) as blocked:
        await begin(install)
    assert blocked.value.extra["cause"] == "no-secret"
    assert await disconnect(svc, install.slug, user="ana", scope="personal", administrator=False) is None
    assert read_connections(svc, "ana", False)["services"] == []
    assert provider.calls() == before
