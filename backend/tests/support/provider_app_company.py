"""An installation that signs in with the provider's app: a real database, and every other side on loopback.

``company`` builds the installation: its sign-in service, the vendor with its
own sign-in, and the service whose tools are called. People: dora administers,
ana and ben do not.
"""

import asyncio
import os
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import partial
from http.client import HTTPConnection
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.connections import accounts, sign_in
from app.connections.cipher import connections_cipher
from deerflow.mcp import personal_network, service_connections, service_credentials
from deerflow.mcp.service_host_binding import client_hosts
from deerflow.persistence.postgres_schema import dsn_with_search_path
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.persistence.service_questions.model import ServiceQuestionRow
from deerflow.persistence.user.access import DisabledIdentityRow, RoleLimitRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.user_context import reset_current_user, set_current_user
from support.provider_app import ADDRESS, ADMINISTRATOR, NOW, SERVICE_ID, SERVICE_SECRET, SETTINGS, SHARED, WRAPPING, build, write_pack
from support.service_endpoint_stub import ServiceEndpointStub, route_service_stubs
from support.sign_in_service_stub import App, Installation, SignInServiceStub

RETURN = "https://app.example.test/api/connections/callback"
TABLES = (ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow, ServiceQuestionRow, UserRow, DisabledIdentityRow, RoleLimitRow)
BOTH_DATABASES = pytest.mark.parametrize("database", ["sqlite", "postgres"], indirect=True)


@contextmanager
def as_person(person):
    identity = set_current_user(SimpleNamespace(id=person))
    try:
        yield
    finally:
        reset_current_user(identity)


def _page(port, path):
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request("GET", path)
        return connection.getresponse()
    finally:
        connection.close()


class Company:
    def __init__(self, service, sessions, slug, key, signer, vendor):
        self.service, self.sessions, self.slug, self.key, self.signer, self.vendor = service, sessions, slug, key, signer, vendor
        self.pages = []  # Every address a browser was sent to.

    def begin(self, person, *, scope="personal", choice=None):
        return sign_in.start(self.service, self.slug, scope=scope, user=person, administrator=person == ADMINISTRATOR, return_to="/workspace", product="Test", choice=choice)

    async def browse(self, url):
        """The browser follows the address, and brings back what the return address was given."""
        self.pages.append(url)
        address = urlsplit(url)
        port = self.signer.port if address.hostname == self.signer.host else self.vendor.port
        # Not with the product's client: what a browser asks for is in nobody's log here.
        answer = await asyncio.to_thread(_page, port, f"{address.path}?{address.query}")
        if answer.status != 302:
            return answer
        self.pages.append(answer.headers["location"])
        assert answer.headers["location"].startswith(RETURN + "?")
        return dict(parse_qsl(urlsplit(answer.headers["location"]).query))

    async def come_back(self, person, parameters):
        location = await sign_in.callback(self.service, user=person, administrator=person == ADMINISTRATOR, parameters=parameters)
        self.pages.append(location)
        return location

    async def outcome(self, person):
        return (await asyncio.to_thread(accounts.read_connections, self.service, person, person == ADMINISTRATOR, returned=True))["returned"]

    async def connect(self, person, *, scope="personal"):
        await self.come_back(person, await self.browse(await self.begin(person, scope=scope)))
        return (await self.outcome(person))["outcome"]

    def disconnect(self, person, *, scope="personal"):
        return accounts.disconnect(self.service, self.slug, scope=scope, user=person, administrator=person == ADMINISTRATOR)

    def row(self, person=None):
        with self.sessions() as session:
            return session.scalar(sa.select(ServiceConnectionRow).where(ServiceConnectionRow.service_id == self.slug, ServiceConnectionRow.owner_user_id == person))

    def tokens(self, person=None):
        return self.service.store.open_connection_secrets(self.row(person))

    def view(self, person):
        return self.service.service_view(self.slug, person, person == ADMINISTRATOR)

    def says(self, word, app=None):
        """The provider stops, ends or opens its app, and the installation has asked since."""
        self.signer.apps[app or self.key].state = word
        with self.sessions.begin() as session:
            ServiceConnectionRepository(session).record_app_state(app or self.key, word, datetime.now(UTC))

    def word(self, app=None):
        """The word that is kept, or None where the service never answered."""
        with self.sessions() as session:
            row = session.get(ProviderAppRow, app or self.key)
            return row and row.state

    def change(self, person=None, **values):
        with self.sessions.begin() as session:
            session.execute(sa.update(ServiceConnectionRow).where(ServiceConnectionRow.service_id == self.slug, ServiceConnectionRow.owner_user_id == person).values(**values))

    def end_access(self, person=None):
        """The access token has run out, at the service whose tools are called as well."""
        self.vendor.expire_access(self.tokens(person)[0])
        self.change(person, access_expires_at=1.0)

    async def tool(self, person=None):
        """The first tool of the connection, as a chat gets it."""
        definitions = await asyncio.to_thread(partial(service_connections.stored_definitions, owner_user_id=person, company=person is None))
        [(name, definition)] = [(name, item) for name, item in definitions.items() if item.service_connection["service_id"] == self.slug]
        found = await service_connections.discover_service_connection(name, expected_definition=definition)
        if found.unavailable is not None:
            raise found.unavailable
        assert found.reason is None
        return found.tools[0]

    async def call(self, person=None):
        """The refusal of what a chat does with the connection, or None where it works."""
        try:
            tool = await self.tool(person)
        except service_connections.ServiceConnectionUnavailable as refused:
            return refused
        return await self.use(tool, person)

    @staticmethod
    async def use(tool, person=None):
        """The same with a tool that the chat has already."""
        with as_person(person or ADMINISTRATOR):
            try:
                await tool.ainvoke({})
            except service_connections.ServiceConnectionUnavailable as refused:
                return refused
        return None


@pytest.fixture
def database(request, tmp_path):
    """The address of a new database with the tables of the connections."""
    schema, uri = None, os.getenv("TEST_POSTGRES_URI")
    if getattr(request, "param", "sqlite") == "postgres":
        if not uri:
            pytest.skip("requires TEST_POSTGRES_URI")
        schema = "provider_app_" + uuid4().hex
        admin = sa.create_engine(make_url(uri).set(drivername="postgresql+psycopg"))
        with admin.begin() as connection:
            connection.execute(sa.schema.CreateSchema(schema))
        url = make_url(dsn_with_search_path(uri, schema)).set(drivername="postgresql+psycopg")
    else:
        url = make_url(f"sqlite:///{tmp_path / 'app.db'}")
    engine = open_database(url)
    for row in TABLES:
        row.__table__.create(engine)
    yield engine
    engine.dispose()
    if schema is not None:
        with admin.begin() as connection:
            connection.execute(sa.schema.DropSchema(schema, cascade=True))
        admin.dispose()


def open_database(url):
    if make_url(url).get_backend_name() != "sqlite":
        return sa.create_engine(url)
    engine = sa.create_engine(url, connect_args={"timeout": 30})
    sa.event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA synchronous=OFF").close())
    return engine


@pytest.fixture
def company(database, tmp_path, monkeypatch):
    """``company(slug)`` gives an installation where nobody set anything up; ``own`` adds the company's own app."""
    monkeypatch.setattr(service_credentials, "_told", set())
    monkeypatch.setattr(service_credentials, "_refused_at", set())
    previous = service_connections.get_connection_store()
    sessions = sessionmaker(database, expire_on_commit=False)
    stubs, routes, transport = [], [], personal_network.httpx.AsyncHTTPTransport

    def make(slug="fern-mail", *, own=False, settings=SETTINGS, verification=False, **pack_options):
        pack = write_pack(tmp_path / "pack", **({"shared": SHARED, "address": ADDRESS} | pack_options))
        service = build(pack, sessions, settings=settings, verification=verification)
        entry = service.catalog.entry(slug)
        vendor = ServiceEndpointStub(slug, entry=entry)
        vendor.origin = f"https://{entry.client_key}.example.test"
        vendor.returned_issuer = entry.issuer
        vendor.account_email = "own@example.test"
        vendor.authority.clients = {f"{entry.client_key}-app": f"{entry.client_key}-app-secret"}
        host = urlsplit(service.catalog.sign_in_address or ADDRESS).hostname
        signer = SignInServiceStub(
            host=host,
            apps={key: App() for key in ("fennel", "moss", "reed")},
            installations={SERVICE_ID: Installation(SERVICE_SECRET, RETURN), "another-installation": Installation("another-secret", "https://other.example.test/api/connections/callback")},
            authority=vendor.authority,
        )
        for stub in (vendor, signer):
            stub.__enter__()
            stubs.append(stub)
        routes.extend(
            [SimpleNamespace(host=host, port=signer.port), SimpleNamespace(host=urlsplit(entry.token_endpoint).hostname, port=vendor.port), SimpleNamespace(host=urlsplit(entry.mcp_url).hostname, port=vendor.port)],
        )
        monkeypatch.setattr(personal_network.httpx, "AsyncHTTPTransport", transport)  # Not one route inside another.
        route_service_stubs(monkeypatch, *routes)
        with sessions.begin() as session:
            for identifier in ("fern-mail", "fern-calendar", "moss-crm"):
                session.merge(ConnectionServiceRow(service_id=identifier, enabled=True, enabled_by=ADMINISTRATOR, enabled_at=NOW))
            for person in ("ana", "ben", ADMINISTRATOR):
                session.merge(UserRow(id=person, email=f"{person}@example.test", system_role="admin" if person == ADMINISTRATOR else "user"))
            if own:
                session.add(own_app(entry))
        service_connections.set_connection_store(service.store)
        return Company(service, sessions, slug, entry.client_key, signer, vendor)

    yield make
    service_connections.set_connection_store(previous)
    for stub in stubs:
        stub.__exit__(None, None, None)


def own_app(entry):
    """The company's own app, as an administrator set it up."""
    key = entry.client_key
    secret = connections_cipher(WRAPPING).wrap(f"connection-client:{key}:secret", f"{key}-app-secret")
    return ConnectionClientRow(client_key=key, client_id=f"{key}-app", client_secret_enc=secret, source="provided", redirect_uri=RETURN, set_by=ADMINISTRATOR, set_at=NOW, issued_hosts=client_hosts(entry))
