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
from deerflow.config import synth_start
from deerflow.mcp import service_connections as runtime
from deerflow.mcp.service_catalog import GENERAL_CHOICES, ServiceActions, ServiceCatalog, load_service_pack
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow
from support.service_endpoint_stub import ServiceAuthority, ServiceEndpointStub, route_service_stubs
from support.service_examples import example_catalogue

ROOT = "/api/connections"
ORIGIN = "https://workspace.example"
SUGGESTION_PROFILE = "sample-mail"
PROOF_PROFILES = {"sign-in": "sample-mail", "key": "sample-pay"}


@contextmanager
def local_gateway(sessions, cipher, tmp_path, monkeypatch, *, actor_id="admin", example=None):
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

        def configure(*profiles):
            source = example or example_catalogue()
            entries = [source.entry(name) for name in profiles]
            authorities = {}
            providers = {
                entry.id: stack.enter_context(
                    ServiceEndpointStub(
                        entry.id,
                        authority=authorities.setdefault(entry.client_key, ServiceAuthority()),
                        entry=entry,
                    )
                )
                for entry in entries
            }
            route_service_stubs(monkeypatch, *providers.values())
            installed = []
            auth_by_client = {}
            for entry in sorted(entries, key=lambda item: item.id):
                auth_by_client.setdefault(entry.client_key, providers[entry.id])
            for entry in entries:
                provider = providers[entry.id]
                auth = auth_by_client[entry.client_key]
                updates = {"mcp_url": provider.endpoint("mcp"), "verified": None}
                for field, endpoint in (("authorization_endpoint", "authorize"), ("registration_endpoint", "register"), ("token_endpoint", "token"), ("revocation_endpoint", "revoke")):
                    if getattr(entry, field):
                        updates[field] = auth.endpoint(endpoint)
                if entry.issuer:
                    updates["issuer"] = auth.origin
                if entry.resource:
                    updates["resource"] = provider.endpoint("mcp")
                installed.append(entry.model_copy(update=updates))

            def mode(verification):
                catalogue = ServiceCatalog(installed, (), verification=verification)
                catalogue.categories = source.categories
                catalogue._clients = {entry.client_key: source.client_display(entry.client_key) for entry in installed}
                catalogue._pictures = {entry.id: picture for entry in installed if (picture := source.picture(entry.id)) is not None}
                catalogue.report = source.report
                store = ConnectionStore(sessions, cipher, catalogue)
                app.state.connection_service = ConnectionService(store, verification=verification, secret="set", return_address=ORIGIN + ROOT + "/callback", read_extensions=lambda: {})
                runtime.set_connection_store(store)

            mode(True)
            return SimpleNamespace(app=app, providers=providers, entries=installed, mode=mode, sessions=sessions, client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN))

        yield configure


def attach_browser_probe(env):
    """Observe a read-only ordinary tool in the disposable browser installation."""
    import asyncio
    import json

    from fastapi import HTTPException
    from sqlalchemy import select

    from deerflow.persistence.service_connections.model import ServiceConnectionRow
    from deerflow.tools.tools import get_available_tools

    allowed = {identifier: env.providers[identifier].tools[0] for identifier in PROOF_PROFILES.values() if identifier in env.providers}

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

    return allowed


def main():
    """Serve the dedicated browser acceptance configuration, binding only to loopback."""
    import os
    from pathlib import Path
    from tempfile import TemporaryDirectory

    import pytest
    import uvicorn
    from sqlalchemy import create_engine, select, text
    from sqlalchemy.orm import sessionmaker

    from app.connections.cipher import connections_cipher
    from deerflow.agent_instances.connections import catalogue_binding
    from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow
    from deerflow.persistence.service_questions.model import ServiceQuestionRow
    from support.service_suggestion_chat import saved_suggestion_chats

    with TemporaryDirectory() as temporary, pytest.MonkeyPatch.context() as patches:
        root = Path(temporary)
        engine = create_engine(f"sqlite:///{root / 'browser.db'}")
        try:
            # A saved choice ends the questions that wait.
            for model in (ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, ServiceQuestionRow, ServiceSignInRow):
                model.__table__.create(engine)
            sessions = sessionmaker(engine)
            cipher = connections_cipher({"HARTMESH_PROVIDER_KEYS_SECRET": "a" * 40})
            override = os.environ.get("CONNECTION_FIXTURE_EXAMPLE_PATH")
            example = load_service_pack(Path(override), verification=True) if override else example_catalogue()
            if example.report.state != "ready" or not example.entries():
                raise ValueError("A readable example service pack is required")
            with local_gateway(sessions, cipher, root, patches, example=example) as configure:
                env = configure(*(entry.id for entry in example.entries()))
                proof = PROOF_PROFILES
                suggestion = SUGGESTION_PROFILE
                probe_tools = attach_browser_probe(env)
                service = env.app.state.connection_service
                for entry in env.entries:
                    provider = env.providers[entry.id]
                    if entry.client == "provided":
                        service.set_client(entry.client_key, provider.client_id, provider.client_secret, "admin")
                    service.set_enabled(entry.id, True, "admin")

                @env.app.get("/fixture")
                async def browser_services():
                    return {provider.host: provider.port for provider in env.providers.values()}

                @env.app.post("/fixture/choices")
                async def with_choices(open: bool):
                    """Open what is not opened yet, and give every service a choice. Closed again, all is as it was."""
                    patches.setattr(synth_start, "SYNTH_START_READY", open)
                    for entry in env.entries:
                        actions = ServiceActions(critical=(env.providers[entry.id].tools[0],), ordinary=("count_leaves",), sorted="2026-12-02")
                        now = entry.model_copy(update={"actions": actions, "display": entry.display.model_copy(update={"choices": GENERAL_CHOICES})}) if open else entry
                        for kept in (service.catalog._valid, service.catalog._offered, service._valid, service._offered):
                            kept[entry.id] = now
                    return {"open": open}

                @env.app.post("/fixture/company/{identifier}")
                async def company_account(identifier: str, everything: int = 0, limited: int = 0, refused: bool = False):
                    """Switch the company's account on for shared synths, by what their owners allow, or have the service refuse it."""
                    choices = ["with"] * everything + ["without"] * limited
                    names = [f"synth-{number}" for number in range(len(choices))]
                    with sessions.begin() as db:
                        account = db.scalars(select(ServiceConnectionRow).where(ServiceConnectionRow.service_id == identifier, ServiceConnectionRow.scope == "company")).one()
                        if refused:
                            account.state, account.state_reason = "needs-reconnect", "token-refused"
                        # Only what the count reads.
                        db.execute(text("CREATE TABLE IF NOT EXISTS agent_instances (id TEXT PRIMARY KEY, status TEXT NOT NULL, sharing TEXT NOT NULL)"))
                        db.execute(text("DELETE FROM agent_instances"))
                        for name in names:
                            db.execute(text("INSERT INTO agent_instances VALUES (:name, 'active', 'shared')"), {"name": name})
                        binding = catalogue_binding(account.id)
                    grant = {"given_by": "admin", "given_at": "2026-01-01T00:00:00Z"}
                    agents = {name: {binding: {**grant, "choice": choice}} for name, choice in zip(names, choices, strict=True)}
                    patches.setattr(service, "read_extensions", lambda: {"agentConnections": {"agents": agents}})
                    return {"synths": len(names)}

                @env.app.get("/fixture/profiles")
                async def browser_profiles():
                    return {
                        "suggestion": suggestion,
                        "proof": proof,
                        "profiles": {
                            entry.id: {
                                "id": entry.id,
                                "name": entry.name,
                                "kind": entry.kinds.company if entry.kinds.company == "key" else entry.client,
                                "keys": [{"label": field.label.en, "value": env.providers[entry.id].key if field.secret else env.providers[entry.id].location} for field in entry.key_fields or ()],
                                "revokes": bool(entry.revocation_endpoint),
                                "tool": probe_tools.get(entry.id, (entry.tools.company or env.providers[entry.id].tools)[0]),
                            }
                            for entry in env.entries
                        },
                    }

                with saved_suggestion_chats(env, root / "chats.db", service_id=suggestion):
                    uvicorn.run(env.app, host="127.0.0.1", port=int(os.environ.get("CONNECTION_FIXTURE_PORT", "3913")), access_log=False)
        finally:
            engine.dispose()


if __name__ == "__main__":
    main()
