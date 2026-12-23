"""Serve one made-up company after another to the browser tests of the provider's app.

The routes, the connection service and its database are the product's. The
sign-in service, the vendor and the service whose tools are called are on
loopback. Who asks is told by the header ``X-Person``, since signing in to the
product itself is not what these tests are about. ``/fixture`` is where a test
builds the company, breaks the other side, and does what a chat would do.
"""

import asyncio
import hashlib
import json
import logging
import os
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
import uvicorn
from fastapi import FastAPI, Request

from app.connections import sign_in_routes
from app.gateway.refusals import refusal_handler
from app.gateway.routers import connections as setup_routes
from deerflow.agent_instances.contract import Refusal
from deerflow.agents.lead_agent.agent import _reconnect_prompt
from deerflow.mcp import service_connections
from deerflow.mcp.service_tools import get_service_connection_tools
from deerflow.persistence.service_connections.model import ConnectionServiceRow, ServiceConnectionRow
from deerflow.persistence.user.model import UserRow
from support.provider_app import ADDRESS, ADMINISTRATOR, SERVICE_SECRET, SETTINGS, SHARED
from support.provider_app_company import TABLES, as_person, company, open_database
from support.sign_in_service_stub import UNAVAILABLE, refusal

ADMINISTRATORS = (ADMINISTRATOR, "erin")  # Two of them, for what both do at once.
ANSWERS = {"503": UNAVAILABLE, "401": refusal(401, "invalid_client"), "invalid_grant": refusal(400, "invalid_grant")}


@contextmanager
def _installation():
    """A company of its own, with an empty database."""
    with TemporaryDirectory() as temporary, pytest.MonkeyPatch.context() as patches:
        root = Path(temporary)
        engine = open_database(f"sqlite:///{root / 'app.db'}")
        try:
            for row in TABLES:
                row.__table__.create(engine)
            # The fixture of the lower tests outside pytest, with its teardown.
            with contextmanager(company.__wrapped__)(engine, root, patches) as make:
                yield make
        finally:
            engine.dispose()


def _browser_app():
    """The product's own routes for connections, for whoever ``X-Person`` names."""
    app = FastAPI()
    app.add_exception_handler(Refusal, refusal_handler)
    app.include_router(setup_routes.router)
    app.include_router(sign_in_routes.router, prefix="/api/connections")

    @app.middleware("http")
    async def person(request: Request, call_next):
        name = request.headers.get("x-person", "nobody")
        request.state.user = SimpleNamespace(id=name, system_role="admin" if name in ADMINISTRATORS else "user")
        request.state.auth_source = "session"
        return await call_next(request)

    return app


def main():
    app = _browser_app()
    lines: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(logging.Formatter().format(record))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)

    with ExitStack() as process, pytest.MonkeyPatch.context() as patches:
        patches.setattr(sign_in_routes, "get_config", lambda: None)
        patches.setattr(sign_in_routes, "get_product", lambda _: SimpleNamespace(name="Test Workspace"))
        now = SimpleNamespace(here=None, make=None, stack=process.enter_context(ExitStack()))

        @app.get("/fixture")
        async def ready():
            return {}

        @app.post("/fixture/company")
        async def build(body: dict[str, Any]):
            """A new company, or with ``keep`` the next start of the one that is there."""
            keep, before = body.pop("keep", False), now.here
            if not keep:
                now.stack.close()
                lines.clear()
                now.make = now.stack.enter_context(_installation())
            off, missing, without = body.pop("off", False), body.pop("missing", ()), body.pop("without", ())
            settings = {name: value for name, value in SETTINGS.items() if name not in missing}
            shared = {**SHARED, "verified": None} if "verified" in without else {name: value for name, value in SHARED.items() if name not in without}
            pack = {"address": body.pop("address", ADDRESS), "shared": shared if body.pop("shared", True) else None}
            here = now.here = now.make(settings=settings, **pack, **body)
            if keep:
                # The vendor and the sign-in service did not start again.
                here.vendor.authority.access.update(before.vendor.authority.access)
                here.vendor.authority.refresh.update(before.vendor.authority.refresh)
                if here.signer.host == before.signer.host:
                    here.signer._sealed.update(before.signer._sealed)
            with here.sessions.begin() as session:
                session.merge(UserRow(id="erin", email="erin@example.test", system_role="admin"))
                if off:
                    session.execute(sa.delete(ConnectionServiceRow))
            app.state.connection_service = here.service
            here.service.startup()
            return {"hosts": {here.signer.host: here.signer.port, f"{here.key}.example.test": here.vendor.port}}

        @app.post("/fixture/sign-in-service")
        async def other_side(body: dict[str, Any]):
            """How the sign-in service, the maker behind it and the person there behave from now on."""
            signer = now.here.signer
            if (word := body.pop("word", None)) is not None:
                now.here.says(word)
            if (state := body.pop("state", None)) is not None:
                signer.apps[now.here.key].state = state  # The installation has not asked since.
            for name, value in body.items():
                signer_value = {"answer": lambda: {kind: ANSWERS[reply] for kind, reply in value.items()}, "lost": lambda: set(value)}.get(name, lambda: value)
                assert hasattr(signer, name), name
                setattr(signer, name, signer_value())

        @app.post("/fixture/end-access/{person}")
        async def end_access(person: str):
            now.here.end_access(None if person == "company" else person)

        @app.post("/fixture/chat/{person}")
        async def chat(person: str):
            """What a chat of this person does with the connection: the refusal, or null where the tool answers."""
            refused = await now.here.call(None if person == "company" else person)
            return {"refused": None if refused is None else str(refused)}

        @app.post("/fixture/new-chat/{person}")
        async def new_chat(person: str):
            """What a new chat of this person starts with when nothing is remembered: its tools, and what it is told of the rest."""

            def start():
                service_connections._cache.clear()
                with as_person(person):
                    tools, _ = get_service_connection_tools(person, set())
                    return {"tools": sorted(tool.name for tool in tools), "told": _reconnect_prompt(person)}

            return await asyncio.to_thread(start)

        @app.get("/fixture/state")
        async def state():
            here = now.here

            def holds(person):
                """Changes with every token that is saved, and says nothing of it."""
                return hashlib.sha256(repr(here.tokens(person)).encode()).hexdigest()[:12]

            with here.sessions() as session:
                rows = {row.owner_user_id or "company": {"id": row.id, "app": row.client_origin} for row in session.scalars(sa.select(ServiceConnectionRow))}
            return {
                "rows": rows,
                "holds": {holder: holds(None if holder == "company" else holder) for holder in rows},
                "requests": {"sign-in service": [path for _, path in here.signer.calls()], "vendor": [path for _, path in here.vendor.calls() if path != "/mcp"]},
                "grants": [form["grant_type"] for form in here.signer.requests_to(f"/{here.key}/token")],
                "secret_seen_at": sorted(here.signer.saw(SERVICE_SECRET)),
            }

        @app.get("/fixture/secrets")
        async def secrets():
            """What nobody may read, and everything the operator can."""
            here = now.here
            with here.sessions() as session:
                people = [row.owner_user_id for row in session.scalars(sa.select(ServiceConnectionRow))]
            given = {*here.signer.issued, *(token for person in people for token in here.tokens(person) if token)}
            operator = [here.service.status(), here.service.services(), here.service.pack()]
            return {
                "codes": sorted(value for value in given if value.startswith("code-")),
                "secrets": sorted({SERVICE_SECRET, *(value for value in given if not value.startswith("code-"))}),
                "log": "\n".join(lines),
                "operator": json.dumps(operator, default=str),
            }

        uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PROVIDER_APP_FIXTURE_PORT", "3915")), access_log=False, log_config=None)


if __name__ == "__main__":
    main()
