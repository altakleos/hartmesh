"""An administrator's browser adds the provider's Slack app: the real routes and database, the sign-in service on loopback.

``adding`` stands on ``company``: dora and dan administer, ana does not. At its
end no token, secret or verifier may be readable anywhere: in a table, a log
line, an answer, or an address a browser was sent to.
"""

import asyncio
import threading
from collections import Counter
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest_asyncio
import sqlalchemy as sa
from fastapi import FastAPI

from app.channels import service as channel_service
from app.channels import slack_app_changes as changes
from app.connections import chat_sign_in, sign_in_routes
from app.gateway.refusals import refusal_handler
from app.gateway.routers import channel_connections, connections, slack_app
from deerflow.agent_instances.contract import Refusal
from deerflow.config import app_config
from deerflow.mcp import personal_network, service_connections, service_credentials
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow
from support.provider_app import ADDRESS, SERVICE_ID, SERVICE_SECRET, SETTINGS, build
from support.provider_app_company import RETURN, _page
from support.service_endpoint_stub import route_service_stubs
from support.sign_in_service_stub import App, Installation, SignInServiceStub
from support.slack_app import DAY, write_slack_pack

SLACK = "/api/channels/slack/app"
ANOTHER = "another-installation"
NATIVE_TRANSPORT = personal_network.httpx.AsyncHTTPTransport


async def _user(request):
    person = request.headers.get("x-person")
    return SimpleNamespace(id=person) if person else None


async def _administrator(request):
    return request.headers.get("x-person") in ("dora", "dan")


async def until(condition):
    async with asyncio.timeout(20):
        while not condition():
            await asyncio.sleep(0.01)


def _noted(monkeypatch, module, name):
    """Set once ``name`` has said that it has to wait."""
    waits, asked = threading.Event(), getattr(module, name)

    def note(*args):
        answer = asked(*args)
        if answer is None:
            waits.set()
        return answer

    monkeypatch.setattr(module, name, note)
    return waits


class Channels:
    """The channel service, as far as a change of the app goes: it is told, and never while something is held."""

    def __init__(self, store):
        self.runtime_config_store, self.followed = store, []

    async def follow_config(self, name):
        self.followed.append((name, await asyncio.to_thread(self.runtime_config_store.get_provider_config, name)))
        return True


class Adding:
    def __init__(self, company, tmp_path, monkeypatch, signer):
        self.company, self.tmp_path, self.monkeypatch, self.signer = company, tmp_path, monkeypatch, signer
        self.configured = {}
        self.answers, self.pages = [], []
        self.channels = Channels(company.store)
        monkeypatch.setattr(channel_service, "get_channel_service", lambda: self.channels)
        monkeypatch.setattr(channel_connections, "_get_app_config", lambda: SimpleNamespace(model_extra={"channels": {"slack": self.configured}}))
        monkeypatch.setattr(app_config, "peek_loaded_app_config", lambda: None)
        monkeypatch.setattr(connections, "get_current_user_from_request", _user)
        monkeypatch.setattr(sign_in_routes, "get_optional_user_from_request", _user)
        for module in (connections, sign_in_routes):
            monkeypatch.setattr(module, "is_admin_user", _administrator)
        # Somebody who adds the app waits for a request to leave, and "Disconnect" for somebody who adds it.
        self.adding_waits = _noted(monkeypatch, chat_sign_in, "_goes_on")
        self.disconnecting_waits = _noted(monkeypatch, changes, "claim_disconnect")
        self.install()

    def install(self, *, settings=SETTINGS, public=True, **pack):
        """The Gateway starts, after a change of its pack or settings where some are given."""
        self.packs = getattr(self, "packs", 0) + 1
        root = write_slack_pack(self.tmp_path / f"pack{self.packs}", **({"shared": {"verified": DAY}, "address": ADDRESS} | pack))
        self.service = build(root, self.company.sessions, settings=settings, public=public)
        self.service.store.provider_name = "Test Provider"
        self.app = FastAPI()
        self.app.add_exception_handler(Refusal, refusal_handler)
        self.app.include_router(connections.router)
        self.app.include_router(sign_in_routes.router, prefix="/api/connections")
        self.app.include_router(channel_connections.router)
        self.app.include_router(slack_app.router)
        self.app.state.connection_service = self.service

    async def ask(self, method, path, person="dora", **options):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app, raise_app_exceptions=False), base_url="http://test", headers={"x-person": person or ""}) as client:
            answer = await client.request(method, path, **options)
        self.answers.append(answer.text)
        return answer

    async def start(self, person="dora"):
        answer = await self.ask("POST", SLACK + "/sign-in", person)
        assert answer.status_code == 200, answer.text
        return answer.json()["authorize_url"]

    async def allow(self, url):
        """The person answers at Slack; what the browser brings back."""
        self.pages.append(url)
        address = urlsplit(url)
        answer = await asyncio.to_thread(_page, self.signer.port, f"{address.path}?{address.query}")
        assert answer.status == 302
        location = answer.headers["location"]
        assert location.startswith(RETURN + "?")
        self.pages.append(location)
        return dict(parse_qsl(urlsplit(location).query))

    async def come_back(self, back, person="dora"):
        answer = await self.ask("GET", "/api/connections/callback", person, params=back)
        assert (answer.status_code, answer.headers["cache-control"], answer.headers["referrer-policy"]) == (303, "no-store", "no-referrer"), answer.text
        self.pages.append(answer.headers["location"])
        return answer.headers["location"]

    async def returned(self, person="dora"):
        answer = await self.ask("GET", SLACK + "/return", person)
        assert answer.status_code == 200 and answer.headers["cache-control"] == "private, no-store", answer.text
        return answer.json()

    async def add(self, team="T1", person="dora"):
        """All the way there and back. The outcome, and the question if there is one."""
        self.signer.workspace = {"id": team, "name": f"Workspace {team}"}
        await self.come_back(await self.allow(await self.start(person)), person)
        said = await self.returned(person)
        return said["returned"]["outcome"], said["question"]

    @property
    def exchanges(self):
        return self.signer.requests_to("/slack/token")

    @property
    def bots(self):
        return [value for value in self.signer.issued if value.startswith("xoxb-")]

    def sign_ins(self):
        with self.company.sessions() as session:
            return session.scalars(sa.select(ServiceSignInRow).order_by(ServiceSignInRow.created_at)).all()

    def word(self, word):
        self.signer.apps["slack"].state = word

    def lines(self, caplog):
        """What the operator reads, and how often."""
        return Counter(record.getMessage() for record in caplog.records if record.name.startswith(("app.connections", "deerflow.mcp")) and record.levelname in ("ERROR", "WARNING"))


@pytest_asyncio.fixture
async def adding(company, tmp_path, monkeypatch, caplog):
    for row in (ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow):
        row.__table__.create(company.engine)
    for name in ("_told", "_refused_at"):
        monkeypatch.setattr(service_credentials, name, set())
    before = service_connections.get_connection_store()
    signer = SignInServiceStub(
        host=urlsplit(ADDRESS).hostname,
        apps={"slack": App(chat=True), "fennel": App()},
        installations={SERVICE_ID: Installation(SERVICE_SECRET, RETURN), ANOTHER: Installation("another-secret", "https://other.example.test/api/connections/callback")},
    )
    with signer:
        monkeypatch.setattr(personal_network.httpx, "AsyncHTTPTransport", NATIVE_TRANSPORT)
        route_service_stubs(monkeypatch, signer)
        here = Adding(company, tmp_path, monkeypatch, signer)
        yield here
    service_connections.set_connection_store(before)
    tables = [str(rows) for rows in company.contents().values()]
    with company.engine.connect() as connection:
        tables.append(str(connection.execute(sa.select(ServiceSignInRow.__table__)).all()))
        tables.append(str(connection.execute(sa.select(ProviderAppRow.__table__)).all()))
    # The browser of these tests logs the addresses it asks for. The product does not.
    records = [record for record in caplog.records if not (record.name.startswith("httpx") and "http://test/" in record.getMessage())]
    told = "\n".join([*tables, *here.answers, *(f"{record.getMessage()} {record.args} {record.exc_info} {record.exc_text}" for record in records)])
    verifiers = [form["code_verifier"] for form in here.exchanges]
    for secret in (SERVICE_SECRET, *verifiers, *signer.issued):
        assert secret not in told, "A secret is readable."
        assert secret.startswith("code-") or secret not in "\n".join(here.pages), "A secret went through the browser."
