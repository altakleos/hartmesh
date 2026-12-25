"""One connected catalogue service against a loopback stub, on SQLite.

A smaller sibling of the ``installation`` fixture in
``test_service_connection_runtime.py``: it can connect a company or a personal
row, adds people with roles, and lets a test change the pack entry and client
before the store is built.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.connections.cipher import connections_cipher
from app.connections.store import ConnectionStore
from deerflow.mcp import service_connections as runtime
from deerflow.mcp.service_catalog import ServiceCatalog
from deerflow.mcp.service_host_binding import client_hosts, connection_hosts
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow
from deerflow.persistence.user.access import DisabledIdentityRow, RoleLimitRow
from deerflow.persistence.user.model import UserRow
from support.service_endpoint_stub import Grant, ServiceEndpointStub, route_service_stubs
from support.service_examples import example_catalogue


@pytest.fixture
def service_installation(tmp_path, monkeypatch):
    """``build(profile, scope=..., owner=..., entry_changes=..., client=...)``; people: ``admin`` and ``member``."""
    engine = create_engine(f"sqlite:///{tmp_path / 'answers.db'}")
    for row in (ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, UserRow, DisabledIdentityRow, RoleLimitRow):
        row.__table__.create(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as db:
        db.add_all([UserRow(id="admin", email="admin@example.test", system_role="admin"), UserRow(id="member", email="member@example.test", system_role="user")])
    cipher = connections_cipher({"HARTMESH_PROVIDER_KEYS_SECRET": "A" * 40})
    previous = runtime.get_connection_store()
    stubs = []

    def build(profile, *, scope="company", owner=None, entry_changes=None, client=None):
        stub = ServiceEndpointStub(profile, extra_tools=("search_messages", "send_message"))
        stub.__enter__()
        stubs.append(stub)
        route_service_stubs(monkeypatch, stub)
        catalogue = example_catalogue()
        entry = catalogue.entry(profile)
        changes = {"mcp_url": stub.endpoint("mcp"), **(entry_changes or {})}
        if entry.token_endpoint:
            changes["token_endpoint"] = stub.endpoint("token")
        entry = entry.model_copy(update=changes)
        store = ConnectionStore(sessions, cipher, ServiceCatalog([entry], (), verification=True))
        store.catalog._clients = {entry.client_key: client if client is not None else catalogue.client_display(entry.client_key)}
        runtime.set_connection_store(store)
        now = datetime.now(UTC)
        row_id = uuid4().hex
        method = getattr(entry.kinds, scope)
        credentials = {f.name: (stub.key if f.secret else stub.location) for f in entry.key_fields} if method == "key" else None
        if method == "sign-in":
            stub.authority.refresh["refresh-seed"] = Grant(stub.client_id, entry.resource)
            stub.authority.access["access-seed"] = Grant(stub.client_id, entry.resource)
        with sessions.begin() as db:
            db.add(ConnectionServiceRow(service_id=profile, enabled=True, enabled_by="admin", enabled_at=now))
            if entry.client == "provided":
                db.add(
                    ConnectionClientRow(
                        client_key=entry.client_key,
                        client_id=stub.client_id,
                        client_secret_enc=cipher.wrap(f"connection-client:{entry.client_key}:secret", stub.client_secret),
                        source="provided",
                        issued_hosts=client_hosts(entry),
                        redirect_uri="https://product.test/api/connections/callback",
                        set_by="admin",
                        set_at=now,
                    )
                )
            db.add(
                ServiceConnectionRow(
                    id=row_id,
                    service_id=profile,
                    issued_hosts=connection_hosts(entry),
                    scope=scope,
                    owner_user_id=owner,
                    method=method,
                    client_id=stub.client_id if method == "sign-in" else None,
                    connected_by=owner or "admin",
                    connected_at=now,
                    scopes_granted=[],
                    choice="with" if scope == "company" else None,
                    state="connected",
                    state_since=now,
                    access_token_enc=cipher.wrap(f"service-connection:{row_id}:" + ("access" if method == "sign-in" else "key"), "access-seed" if method == "sign-in" else json.dumps(credentials)),
                    refresh_token_enc=cipher.wrap(f"service-connection:{row_id}:refresh", "refresh-seed") if method == "sign-in" else None,
                )
            )
        return SimpleNamespace(stub=stub, entry=entry, store=store, id=row_id)

    yield build
    runtime.set_connection_store(previous)
    for stub in stubs:
        stub.__exit__(None, None, None)
    engine.dispose()
