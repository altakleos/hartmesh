"""A test Gateway and pinned loopback provider endpoints for integration and browser tests."""

from contextlib import ExitStack, contextmanager
from types import SimpleNamespace

import httpx
from fastapi import FastAPI, Request

from app.connections import sign_in_routes
from app.connections.service import ConnectionService
from app.connections.store import ConnectionStore
from app.gateway.refusals import refusal_handler
from app.gateway.routers import connections as setup_routes
from app.gateway.routers import product
from deerflow.agent_instances.contract import Refusal
from deerflow.mcp import service_connections as runtime
from deerflow.mcp.service_catalog import ServiceCatalog, load_service_catalog
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow
from support.service_endpoint_stub import ServiceAuthority, ServiceEndpointStub, route_service_stubs

ROOT = "/api/connections"
ORIGIN = "https://workspace.example"
PROFILES = ("gmail", "google-calendar", "hubspot", "notion", "atlassian", "linear", "canva", "stripe", "highlevel")


@contextmanager
def local_gateway(sessions, cipher, tmp_path, monkeypatch, *, actor_id="admin"):
    """Supply the browser fixture's actor, or resolve real session cookies when actor_id is None."""
    with sessions.begin() as db:
        for model in (UserRow, DisabledIdentityRow):
            model.__table__.create(db.connection(), checkfirst=True)
        if actor_id is not None and db.get(UserRow, actor_id) is None:
            db.add(UserRow(id=actor_id, email=f"{actor_id}@example.test", system_role="admin"))
    file = tmp_path / "extensions.json"
    file.write_text('{"mcpServers":{}}', encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    monkeypatch.setattr(sign_in_routes, "get_config", lambda: None)
    monkeypatch.setattr(sign_in_routes, "get_product", lambda _: SimpleNamespace(name="Test Workspace"))
    previous = runtime.get_connection_store()
    app = FastAPI()
    app.add_exception_handler(Refusal, refusal_handler)
    app.include_router(product.router)
    app.dependency_overrides[product.get_config] = lambda: None
    app.include_router(setup_routes.router)
    app.include_router(sign_in_routes.router, prefix=ROOT)

    @app.middleware("http")
    async def session(request: Request, call_next):
        if actor_id is not None:
            request.state.user = SimpleNamespace(id=actor_id, system_role="admin")
            request.state.auth_source = "session"
        return await call_next(request)

    with ExitStack() as stack:
        stack.callback(runtime.set_connection_store, previous)
        authority = ServiceAuthority()

        def configure(*profiles):
            providers = {p: stack.enter_context(ServiceEndpointStub(p, authority=authority if p in {"gmail", "google-calendar"} else None)) for p in profiles}
            route_service_stubs(monkeypatch, *providers.values())
            entries = []
            for name, provider in providers.items():
                entry = load_service_catalog(verification=True).entry(name)
                # The two Google services use one authorization server and client, with independent MCP endpoints.
                auth = providers.get("gmail", provider) if entry.client_key == "google" else provider
                updates = {"mcp_url": provider.endpoint("mcp"), "verified": None}
                for field, endpoint in (("authorization_endpoint", "authorize"), ("registration_endpoint", "register"), ("token_endpoint", "token"), ("revocation_endpoint", "revoke")):
                    if getattr(entry, field):
                        updates[field] = auth.endpoint(endpoint)
                if entry.issuer:
                    updates["issuer"] = auth.origin
                if entry.resource:
                    updates["resource"] = provider.endpoint("mcp")
                entries.append(entry.model_copy(update=updates))

            def mode(verification):
                store = ConnectionStore(sessions, cipher, ServiceCatalog(entries, (), verification=verification))
                app.state.connection_service = ConnectionService(store, verification=verification, secret="set", return_address=ORIGIN + ROOT + "/callback", read_extensions=lambda: {})
                runtime.set_connection_store(store)

            mode(True)
            return SimpleNamespace(app=app, providers=providers, entries=entries, mode=mode, sessions=sessions, client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN))

        yield configure


def attach_browser_probe(env):
    """Observe a read-only ordinary tool in the disposable browser installation."""
    import asyncio
    import json

    from fastapi import HTTPException
    from sqlalchemy import select

    from deerflow.persistence.service_connections.model import ServiceConnectionRow
    from deerflow.tools.tools import get_available_tools

    allowed = {"gmail": "get_message", "stripe": "get_stripe_account_info"}

    @env.app.post("/fixture/call/{profile}")
    async def call(profile: str):
        if profile not in allowed or profile not in env.providers:
            raise HTTPException(404)
        name = allowed[profile]
        provider = env.providers[profile]

        def discover():
            with env.sessions() as db:
                connection = db.scalar(select(ServiceConnectionRow.id).where(ServiceConnectionRow.service_id == profile, ServiceConnectionRow.scope == "company"))
            if connection is None:
                return None
            config = SimpleNamespace(tools=[], models=[], get_model_config=lambda _: None)
            tools = get_available_tools(app_config=config, mcp_plugins=[f"service-connection:{connection}"])
            return next((tool for tool in tools if tool.name == f"{profile}_{name}"), None)

        tool = await asyncio.to_thread(discover)
        if tool is None:
            raise HTTPException(409, "Tool unavailable")
        start = len(provider.bodies("/mcp"))
        try:
            result = await tool.ainvoke({})
        except Exception:
            raise HTTPException(409, "Tool call refused") from None
        messages = [json.loads(body) for body in provider.bodies("/mcp")[start:] if body]
        calls = [message["params"]["name"] for message in messages if message.get("method") == "tools/call"]
        if calls != [name] or f"{profile}: {name}" not in str(result):
            raise HTTPException(409, "Missing tool response")
        return {"service": profile, "scope": "company", "tool": name}


def main():
    """Serve the dedicated browser acceptance configuration, binding only to loopback."""
    import os
    from pathlib import Path
    from tempfile import TemporaryDirectory

    import pytest
    import uvicorn
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.connections.cipher import connections_cipher
    from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow
    from support.service_suggestion_chat import saved_suggestion_chats

    with TemporaryDirectory() as temporary, pytest.MonkeyPatch.context() as patches:
        root = Path(temporary)
        engine = create_engine(f"sqlite:///{root / 'browser.db'}")
        try:
            for model in (ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow):
                model.__table__.create(engine)
            sessions = sessionmaker(engine)
            cipher = connections_cipher({"HARTMESH_PROVIDER_KEYS_SECRET": "a" * 40})
            with local_gateway(sessions, cipher, root, patches) as configure:
                env = configure(*PROFILES)
                attach_browser_probe(env)
                service = env.app.state.connection_service
                for entry in env.entries:
                    provider = env.providers[entry.id]
                    if entry.client == "provided":
                        service.set_client(entry.client_key, provider.client_id, provider.client_secret, "admin")
                    service.set_enabled(entry.id, True, "admin")

                @env.app.get("/fixture")
                async def browser_services():
                    return {provider.host: provider.port for provider in env.providers.values()}

                with saved_suggestion_chats(env, root / "chats.db"):
                    uvicorn.run(env.app, host="127.0.0.1", port=int(os.environ.get("CONNECTION_FIXTURE_PORT", "3913")), access_log=False)
        finally:
            engine.dispose()


if __name__ == "__main__":
    main()
