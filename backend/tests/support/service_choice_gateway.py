"""The product's own routes for a synth's connections, served for a browser with ``synth_start`` open.

pytest runs it, because the installation behind the routes is made of the fixtures
of the backend tests. It collects this file only when it is named::

    python -m pytest -q -p no:cacheprovider tests/support/service_choice_gateway.py

``GET /health`` says which synth there is. The service on it is invented. The owner's
own account and the company's are connected and not switched on, and the company's
may be used for everything.
"""

import os
from datetime import UTC, datetime

import pytest
import uvicorn
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_synth_account_commands import world as world
from test_synth_personal_connection_routes import browser
from test_synth_service_choice import opened as opened
from test_synth_service_choice import switched

from app.connections.store import ConnectionStore
from deerflow.mcp import service_catalog, service_connections
from deerflow.mcp.service_host_binding import connection_hosts
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository


def _company(db, service):
    ServiceConnectionRepository(db).save_connection(
        service_id="sample-mail",
        issued_hosts=connection_hosts(service.catalog.entry("sample-mail")),
        scope="company",
        owner_user_id=None,
        method="sign-in",
        client_id="client",
        connected_by="admin",
        connected_at=datetime.now(UTC),
        account_label="office@example.com",
        scopes_granted=[],
        access_expires_at=None,
        first_choice="with",
        wrap_for_id=lambda row_id: (service.store.cipher.wrap(f"service-connection:{row_id}:access", "test-token"), None),
    )


@pytest.mark.asyncio
async def test_serve(world, monkeypatch, opened, tmp_path):
    service, agent, _path = await switched(world, monkeypatch)
    async with world.sf.begin() as db:
        await db.run_sync(_company, service)
    file = tmp_path / "extensions.json"
    file.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    monkeypatch.setattr(service_catalog, "_current", service.catalog)
    previous = service_connections.get_connection_store()
    # The company's are read in a worker thread, which cannot borrow the request's own connection.
    engine = create_engine(world.sf.kw["bind"].url.set(drivername="sqlite"))
    service_connections.set_connection_store(ConnectionStore(sessionmaker(engine), service.store.cipher, service.catalog))
    async with browser(world, monkeypatch, world.owner, service) as http:
        app = http._transport.app

    @app.get("/health")
    async def fixture():
        return {"synth": agent.id, "service": "sample-mail"}

    try:
        await uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=int(os.environ.get("SERVICE_CHOICE_FIXTURE_PORT", "3916")), access_log=False)).serve()
    finally:
        service_connections.set_connection_store(previous)
        engine.dispose()
