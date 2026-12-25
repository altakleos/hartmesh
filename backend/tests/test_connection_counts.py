"""How many connections each service has, for administrators alone and without names."""

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker
from support.service_examples import example_catalogue

from app.connections import sign_in_routes
from app.connections.accounts import disconnect, read_connections
from app.connections.cipher import connections_cipher
from app.connections.service import build_service
from app.gateway.routers import connections
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow

NOW = datetime(2026, 12, 3, tzinfo=UTC)
SECRET = {"HARTMESH_PROVIDER_KEYS_SECRET": "x" * 40}
PEOPLE = ("worker-ana", "worker-ben", "worker-cleo", "worker-dee")


@pytest.fixture
def service(tmp_path):
    """The company and four people have connected one service; one of the people must reconnect."""
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'connections.db'}")
    for model in (ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow):
        model.__table__.create(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    cfg = SimpleNamespace(database=SimpleNamespace(backend="sqlite"), connection_sign_in=SimpleNamespace(public_base_url="https://app.example.org", verification=True))
    built = build_service(cfg, environ=SECRET, sessions=sessions, read_extensions=lambda: {"mcpServers": {}}, catalog=example_catalogue())
    for identifier in ("sample-mail", "sample-crm"):
        built.set_enabled(identifier, True, "admin")
    with sessions.begin() as session:
        for owner in (None, *PEOPLE):
            session.add(_connection("sample-mail", owner, refused=owner == "worker-ben"))
        session.add(_connection("sample-retired", "worker-cleo"))
    yield built
    engine.dispose()


def _connection(service_id, owner, *, refused=False):
    identifier = f"{service_id}-{owner or 'company'}"
    return ServiceConnectionRow(
        id=identifier,
        service_id=service_id,
        scope="personal" if owner else "company",
        owner_user_id=owner,
        method="sign-in",
        client_id="sample-suite-app",
        connected_by=owner or "creator",
        connected_at=NOW,
        account_label=f"{owner or 'office'}@example.test",
        scopes_granted=[],
        choice=None if owner else "with",
        state="needs-reconnect" if refused else "connected",
        state_reason="token-refused" if refused else None,
        state_since=NOW,
        access_token_enc=connections_cipher(SECRET).wrap(f"service-connection:{identifier}:access", "access"),
    )


def _counts(service, user="admin", administrator=True):
    return {row["service_id"]: row.get("connection_count") for row in read_connections(service, user, administrator)["services"]}


def test_an_administrator_reads_the_company_and_the_people_in_one_number(service):
    assert _counts(service)["sample-mail"] == 5
    asyncio.run(disconnect(service, "sample-mail", scope="personal", user="worker-dee", administrator=False))
    counts = _counts(service)
    assert counts["sample-mail"] == 4
    assert counts["sample-crm"] == 0


def test_the_number_stays_while_a_service_is_off_or_withdrawn(service):
    service.set_enabled("sample-mail", False, "admin")
    counts = _counts(service)
    assert counts["sample-mail"] == 5
    assert counts["sample-retired"] == 1


def test_the_number_comes_without_the_people_behind_it(service):
    answer = json.dumps(read_connections(service, "admin", True))
    assert '"connection_count": 5' in answer
    assert not any(person in answer for person in PEOPLE)


def test_the_route_gives_the_number_to_the_current_administrator_only(service, monkeypatch):
    """The role is read for each request, so a number never outlives it."""
    app = FastAPI()
    app.state.connection_service = service
    app.include_router(sign_in_routes.router, prefix="/api/connections")
    caller = {"administrator": True}

    async def current(_request):
        return SimpleNamespace(id="worker-ana")

    async def administrator(_request):
        return caller["administrator"]

    monkeypatch.setattr(connections, "get_current_user_from_request", current)
    monkeypatch.setattr(sign_in_routes, "is_admin_user", administrator)
    client = TestClient(app)

    def mail():
        return next(row for row in client.get("/api/connections").json()["services"] if row["service_id"] == "sample-mail")

    assert mail()["connection_count"] == 5
    caller["administrator"] = False
    # Also somebody who has a connection of their own to it.
    assert mail()["personal"] is not None
    assert "connection_count" not in client.get("/api/connections").text
