"""An administrator's sign-in or key may enable a service, and it ends up enabled only together with a stored connection.

Every service here is one of the repository's invented examples.
"""

import importlib
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.orm import sessionmaker
from support.provider_app_company import company as company
from support.provider_app_company import database as database
from support.service_endpoint_stub import Reply, ServiceEndpointStub, route_service_stubs
from support.service_examples import EXAMPLE_PACK
from test_service_sign_in import RETURN, approve

from app.connections import probes, sign_in
from app.connections import sign_in_routes as routes
from app.connections.cipher import connections_cipher
from app.connections.service import ConnectionService
from app.connections.store import ConnectionRefusal, ConnectionStore, Switching
from app.gateway import first_page
from app.gateway.routers import connections as setup_routes
from deerflow.mcp import service_connections
from deerflow.mcp.service_catalog import load_service_pack
from deerflow.mcp.service_host_binding import client_hosts
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def gate_open(monkeypatch):
    monkeypatch.setattr(first_page, "FIRST_PAGE_READY", True)


def pytest_generate_tests(metafunc):
    # A lock or a write that SQLite lets through, PostgreSQL may refuse.
    if "database" in metafunc.fixturenames:
        metafunc.parametrize("database", ["sqlite", "postgres"], indirect=True)


def _install(slug, tmp_path, monkeypatch, provider, engine):
    route_service_stubs(monkeypatch, provider)
    entry = json.loads((EXAMPLE_PACK / "connections" / "services" / f"{slug}.json").read_text(encoding="utf-8"))
    for field, endpoint in dict(mcp_url="mcp", authorization_endpoint="authorize", token_endpoint="token", registration_endpoint="register", revocation_endpoint="revoke", resource="mcp").items():
        if entry.get(field) is not None:
            entry[field] = provider.endpoint(endpoint)
    if entry.get("issuer") is not None:
        entry["issuer"] = provider.origin
    pack = tmp_path / "product"
    (pack / "connections" / "services").mkdir(parents=True)
    for name in ("pack.json", "connections/connections.json"):
        (pack / name).write_bytes((EXAMPLE_PACK / name).read_bytes())
    (pack / "connections" / "services" / f"{slug}.json").write_text(json.dumps(entry), encoding="utf-8")
    sessions = sessionmaker(engine)
    cipher = connections_cipher({"HARTMESH_PROVIDER_KEYS_SECRET": "A" * 40})
    names = {}
    service = ConnectionService(ConnectionStore(sessions, cipher, load_service_pack(pack, verification=True)), verification=True, return_address=RETURN, secret="set", read_extensions=lambda: {"mcpServers": names})
    with sessions.begin() as db:
        db.add(UserRow(id="manager", email="manager@example.test", system_role="admin"))
        db.add(UserRow(id="other", email="other@example.test", system_role="admin"))
        if entry.get("client") == "provided":
            secret = cipher.wrap(f"connection-client:{entry['client_key']}:secret", provider.client_secret)
            db.add(
                ConnectionClientRow(
                    client_key=entry["client_key"],
                    client_id=provider.client_id,
                    client_secret_enc=secret,
                    source="provided",
                    issued_hosts=client_hosts(service.catalog.entry(slug)),
                    redirect_uri=RETURN,
                    set_by="manager",
                    set_at=datetime.now(UTC),
                )
            )
    return SimpleNamespace(provider=provider, service=service, sessions=sessions, engine=engine, slug=slug, names=names)


@pytest.fixture(params=["sample-notes", "sample-mail"])
def here(request, tmp_path, monkeypatch, database):
    with ServiceEndpointStub(request.param) as provider:
        yield _install(request.param, tmp_path, monkeypatch, provider, database)


@pytest.fixture
def keyed(tmp_path, monkeypatch, database):
    with ServiceEndpointStub("sample-pay") as provider:
        made = _install("sample-pay", tmp_path, monkeypatch, provider, database)
        previous = service_connections.set_connection_store(made.service.store)
        yield made
        service_connections.set_connection_store(previous)


def switch(here):
    with here.sessions() as db:
        row = db.get(ConnectionServiceRow, here.slug)
        return None if row is None else (row.enabled, row.enabled_by)


def connections(here):
    with here.sessions() as db:
        return db.scalars(sa.select(ServiceConnectionRow.scope)).all()


def nothing_happened(here):
    assert connections(here) == []
    assert switch(here) is None or switch(here)[0] is False


def move(here, *states):
    for enabled in states:
        here.service.set_enabled(here.slug, enabled, actor="other")


async def begin(here, *, user="manager", admin=True, scope="company", switch_on=True):
    return await sign_in.start(here.service, here.slug, scope=scope, user=user, administrator=admin, return_to="/workspace", product="Company Assistant", switch_on=switch_on)


async def come_back(here, parameters):
    await sign_in.callback(here.service, user="manager", administrator=True, parameters=parameters)
    with here.sessions() as db:
        return db.scalar(sa.select(ServiceSignInRow.outcome).order_by(ServiceSignInRow.created_at.desc()).limit(1))


def meanwhile(monkeypatch, then):
    """Do *then* while the code is being exchanged: after the return was checked, before anything is stored."""
    real = sign_in.post_service

    async def post(entry, url, **options):
        if url == entry.token_endpoint:
            then()
        return await real(entry, url, **options)

    monkeypatch.setattr(sign_in, "post_service", post)


async def test_a_stored_connection_enables_the_service_under_the_administrators_name(here):
    url = await begin(here)
    assert switch(here) is None, "leaving for the service changes nothing"

    assert await come_back(here, await approve(url)) == "connected"

    assert switch(here) == (True, "manager") and connections(here) == ["company"]


async def test_a_service_that_was_switched_off_earlier_is_switched_on_the_same_way(here):
    move(here, True, False)

    assert await come_back(here, await approve(await begin(here))) == "connected"

    assert switch(here) == (True, "manager") and connections(here) == ["company"]


@pytest.mark.parametrize("ending", ["cancelled", "refused", "window closed", "answer lost"])
async def test_an_attempt_that_does_not_end_in_a_connection_switches_nothing_on(here, ending, monkeypatch):
    parameters = await approve(await begin(here))
    if ending == "cancelled":
        parameters |= {"error": "access_denied"}
    elif ending == "refused":
        here.provider.exchange_reply = Reply(400, {"error": "invalid_grant"})
    elif ending == "answer lost":

        async def gone(*args, **kwargs):
            raise ConnectionRefusal("unreachable", "gone", status=502)

        monkeypatch.setattr(sign_in, "post_service", gone)
    if ending != "window closed":
        assert await come_back(here, parameters) != "connected"

    nothing_happened(here)


async def test_a_taken_name_refuses_the_start_and_keeps_no_state(here):
    here.names[here.slug] = {}

    with pytest.raises(ConnectionRefusal) as refused:
        await begin(here)

    assert refused.value.reason == "name-taken"
    with here.sessions() as db:
        assert db.scalars(sa.select(ServiceSignInRow.state_hash)).all() == []
    nothing_happened(here)


async def test_a_name_taken_while_they_were_away_stops_it(here):
    parameters = await approve(await begin(here))
    here.names["my_" + here.slug] = {}

    assert await come_back(here, parameters) == "name-taken"

    nothing_happened(here)


@pytest.mark.parametrize("when", ["before the return", "during the exchange"])
async def test_somebody_who_switched_it_on_meanwhile_keeps_their_record(here, when, monkeypatch):
    parameters = await approve(await begin(here))
    if when == "before the return":
        move(here, True)
    else:
        meanwhile(monkeypatch, lambda: move(here, True))

    assert await come_back(here, parameters) == "connected"

    assert switch(here) == (True, "other") and connections(here) == ["company"]


@pytest.mark.parametrize("when", ["before the return", "during the exchange"])
async def test_a_switch_moved_to_and_fro_ends_the_attempt(here, when, monkeypatch):
    parameters = await approve(await begin(here))
    if when == "before the return":
        move(here, True, False)
    else:
        meanwhile(monkeypatch, lambda: move(here, True, False))

    assert await come_back(here, parameters) == "service-off"

    nothing_happened(here)
    assert switch(here) == (False, "other")
    if when == "before the return":
        assert not here.provider.bodies("/token"), "the code is not even redeemed"


async def test_the_write_itself_does_not_undo_a_switch_moved_off(here):
    """Where no row existed as the attempt began there was nothing to lock, so the check before cannot be enough."""
    move(here, True, False)
    with pytest.raises(ConnectionRefusal) as refused, here.service.store.transaction(write=True) as db:
        here.service.switch_on_with_connection(db, here.slug, "manager", Switching(None))

    assert refused.value.reason == "service-off"
    assert switch(here) == (False, "other")


@pytest.mark.parametrize(
    "attempt",
    [{"user": "ana", "admin": False}, {"scope": "personal"}, {"switch_on": False}],
    ids=["a colleague", "an account of one's own", "without the wish"],
)
async def test_other_attempts_get_the_old_refusal(here, attempt):
    with pytest.raises(ConnectionRefusal) as refused:
        await begin(here, **attempt)

    assert refused.value.reason == "service-off"
    nothing_happened(here)


async def test_a_closed_gate_ignores_the_wish(here, monkeypatch):
    monkeypatch.setattr(first_page, "FIRST_PAGE_READY", False)

    with pytest.raises(ConnectionRefusal) as refused:
        await begin(here)

    assert refused.value.reason == "service-off"


async def test_an_enabled_service_keeps_its_record(here):
    move(here, True)
    parameters = await approve(await begin(here))
    with here.sessions() as db:
        assert db.scalar(sa.select(ServiceSignInRow.switches_on)) is False

    assert await come_back(here, parameters) == "connected"

    assert switch(here) == (True, "other")


async def test_a_service_that_was_on_and_was_switched_off_meanwhile_stays_off(here):
    move(here, True)
    parameters = await approve(await begin(here))
    move(here, False)

    assert await come_back(here, parameters) == "service-off"

    nothing_happened(here)


@pytest.mark.parametrize("before", ["never switched on", "switched off earlier"])
async def test_the_providers_app_follows_the_same_rule(company, database, before):
    there = company("fern-mail")
    with there.sessions.begin() as db:
        if before == "never switched on":
            db.execute(sa.delete(ConnectionServiceRow).where(ConnectionServiceRow.service_id == "fern-mail"))
        else:
            db.execute(sa.update(ConnectionServiceRow).where(ConnectionServiceRow.service_id == "fern-mail").values(enabled=False))
    begun = there.service, "fern-mail"
    wish = dict(scope="company", user="dora", administrator=True, return_to="/workspace", product="Company Assistant", switch_on=True)

    url = await sign_in.start(*begun, **wish)
    await there.come_back("dora", await there.browse(url))

    row = there.row()
    assert (row.scope, row.client_origin) == ("company", "provider")
    with there.sessions.begin() as db:
        kept = db.get(ConnectionServiceRow, "fern-mail")
        assert (kept.enabled, kept.enabled_by) == (True, "dora")


def key_of(keyed):
    return {field.name: keyed.provider.key for field in keyed.provider.key_fields}


async def put_key(keyed, values=None, **options):
    return await probes.put_key(keyed.service, keyed.slug, "manager", values or key_of(keyed), **{"switch_on": True} | options)


async def test_a_checked_key_enables_the_service(keyed):
    view = await put_key(keyed)

    assert view["state"] == "connected"
    assert switch(keyed) == (True, "manager") and connections(keyed) == ["company"]


@pytest.mark.parametrize("ending", ["refused", "answer lost"])
async def test_a_key_that_is_not_taken_switches_nothing_on(keyed, ending, monkeypatch):
    if ending == "answer lost":

        async def gone(*args, **kwargs):
            raise service_connections.ServiceConnectionUnavailable("unreachable")

        monkeypatch.setattr(probes, "probe_service_key", gone)

    with pytest.raises(ConnectionRefusal):
        await put_key(keyed, {field.name: "wrong" for field in keyed.provider.key_fields} if ending == "refused" else None)

    nothing_happened(keyed)


def during_the_check(monkeypatch, then):
    real = probes.probe_service_key

    async def probe(*args, **kwargs):
        await real(*args, **kwargs)
        then()

    monkeypatch.setattr(probes, "probe_service_key", probe)


@pytest.mark.parametrize("when", ["before", "during"])
async def test_a_taken_name_stops_a_key(keyed, when, monkeypatch):
    def take():
        keyed.names[keyed.slug] = {}

    take() if when == "before" else during_the_check(monkeypatch, take)

    with pytest.raises(ConnectionRefusal) as refused:
        await put_key(keyed)

    assert refused.value.reason == "name-taken"
    nothing_happened(keyed)


@pytest.mark.parametrize(("moves", "kept"), [((True,), True), ((True, False), False)], ids=["on", "on and off"])
async def test_a_switch_moved_while_the_key_was_checked(keyed, moves, kept, monkeypatch):
    during_the_check(monkeypatch, lambda: move(keyed, *moves))

    if kept:
        await put_key(keyed)
        assert connections(keyed) == ["company"]
    else:
        with pytest.raises(ConnectionRefusal) as refused:
            await put_key(keyed)
        assert refused.value.reason == "service-off"
        nothing_happened(keyed)
    assert switch(keyed) == (kept, "other")


@pytest.mark.parametrize("closed", [False, True], ids=["not asked", "gate closed"])
async def test_a_key_without_the_wish_gets_the_old_refusal(keyed, closed, monkeypatch):
    monkeypatch.setattr(first_page, "FIRST_PAGE_READY", not closed)

    with pytest.raises(ConnectionRefusal) as refused:
        await put_key(keyed, switch_on=closed)

    assert refused.value.reason == "service-off"
    assert keyed.provider.calls() == []
    nothing_happened(keyed)


async def test_the_two_routes_carry_the_wish(monkeypatch):
    seen = []

    async def started(service, service_id, **options):
        seen.append(options["switch_on"])
        return "https://service.example.test/authorize"

    async def saved(service, service_id, actor, values, **options):
        seen.append(options["switch_on"])
        return {}

    async def caller(request):
        return "manager", True

    async def administrator(request, **options):
        return object(), "manager"

    # The body is chosen as the routes are made, so they are made again with the gate open.
    importlib.reload(routes)
    try:
        monkeypatch.setattr(routes, "start", started)
        monkeypatch.setattr(routes, "_caller", caller)
        monkeypatch.setattr(routes, "get_config", lambda: None)
        monkeypatch.setattr(routes, "get_product", lambda config: SimpleNamespace(name="Example"))
        monkeypatch.setattr(probes, "put_key", saved)
        monkeypatch.setattr(setup_routes, "_administrator", administrator)
        app = FastAPI()
        app.state.connection_service = SimpleNamespace(reason=None)
        app.include_router(routes.router, prefix="/api/connections")
        app.include_router(setup_routes.router)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for body in ({"scope": "company"}, {"scope": "company", "switch_on": True}):
                assert (await client.post("/api/connections/sample-mail/sign-in", json=body)).status_code == 200
            for query in ("", "?switch_on=true"):
                assert (await client.put("/api/connections/sample-pay/key" + query, json={"api_key": "synthetic"})).status_code == 200
        assert seen == [False, True, False, True]
    finally:
        monkeypatch.setattr(first_page, "FIRST_PAGE_READY", False)
        importlib.reload(routes)


# What the release before this one answered to the same requests, recorded from it byte for byte.
RELEASED_SIGN_INS = [
    (
        {"scope": "company", "switch_on": True},
        422,
        '{"detail":[{"type":"extra_forbidden","loc":["body","switch_on"],"msg":"Extra inputs are not permitted","input":true}]}',
    ),
    (
        {"scope": "company", "switch_on": None},
        422,
        '{"detail":[{"type":"extra_forbidden","loc":["body","switch_on"],"msg":"Extra inputs are not permitted","input":null}]}',
    ),
    (
        {"switch_on": "junk"},
        422,
        '{"detail":[{"type":"missing","loc":["body","scope"],"msg":"Field required","input":{"switch_on":"junk"}},{"type":"extra_forbidden","loc":["body","switch_on"],"msg":"Extra inputs are not permitted","input":"junk"}]}',
    ),
    (
        {"scope": "company", "other": 1, "switch_on": True},
        422,
        '{"detail":[{"type":"extra_forbidden","loc":["body","other"],"msg":"Extra inputs are not permitted","input":1},{"type":"extra_forbidden","loc":["body","switch_on"],"msg":"Extra inputs are not permitted","input":true}]}',
    ),
    ({"scope": "company"}, 200, '{"authorize_url":"https://service.example.test/authorize"}'),
]


async def test_closed_the_two_routes_answer_as_the_release_did(monkeypatch):
    monkeypatch.setattr(first_page, "FIRST_PAGE_READY", False)
    importlib.reload(routes)

    async def started(service, service_id, **options):
        return "https://service.example.test/authorize"

    async def saved(service, service_id, actor, values, **options):
        return {"saved": True}

    async def caller(request):
        return "manager", True

    async def administrator(request, **options):
        return object(), "manager"

    monkeypatch.setattr(routes, "start", started)
    monkeypatch.setattr(routes, "_caller", caller)
    monkeypatch.setattr(routes, "get_config", lambda: None)
    monkeypatch.setattr(routes, "get_product", lambda config: SimpleNamespace(name="Example"))
    monkeypatch.setattr(probes, "put_key", saved)
    monkeypatch.setattr(setup_routes, "_administrator", administrator)
    app = FastAPI()
    app.state.connection_service = SimpleNamespace(reason=None)
    app.include_router(routes.router, prefix="/api/connections")
    app.include_router(setup_routes.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for body, status, answer in RELEASED_SIGN_INS:
            reply = await client.post("/api/connections/sample-mail/sign-in", json=body)
            assert (reply.status_code, reply.text) == (status, answer)
        for query in ("?switch_on=junk", "?switch_on=true", ""):
            reply = await client.put("/api/connections/sample-pay/key" + query, json={"api_key": "synthetic"})
            assert (reply.status_code, reply.text) == (200, '{"saved":true}')


def test_the_described_api_does_not_show_the_wish_while_the_gate_is_closed():
    from app.gateway.app import create_app

    described = json.dumps(create_app().openapi())
    assert "switch_on" not in described
