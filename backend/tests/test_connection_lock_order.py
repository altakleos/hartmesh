"""A client is locked before its connection, so nothing takes a finishing sign-in's save away.

PostgreSQL ends one of two transactions that lock the two in opposite orders.
SQLite has one writer at a time. Each test stops the one that holds the client
until the other waits for it, and lets it go on to the connection then.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from support.provider_app import NOW, WRAPPING, build, seed, write_pack

from app.connections import sign_in
from app.connections.accounts import _remove
from app.connections.cipher import connections_cipher
from deerflow.mcp import service_connections, service_credentials
from deerflow.persistence.postgres_schema import dsn_with_search_path
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.persistence.user.access import DisabledIdentityRow, RoleLimitRow
from deerflow.persistence.user.model import UserRow

SERVICE, KEY = "moss-crm", "moss"
CONNECTION = f"{SERVICE}-ana"
TOKENS = {"access_token": "fresh-access", "token_type": "Bearer", "refresh_token": "fresh-renewal"}


@pytest.fixture
def company(tmp_path):
    uri = os.getenv("TEST_POSTGRES_URI")
    if not uri:
        pytest.skip("requires TEST_POSTGRES_URI")
    schema = "lock_order_" + uuid4().hex
    admin = sa.create_engine(make_url(uri).set(drivername="postgresql+psycopg"))
    with admin.begin() as connection:
        connection.execute(sa.schema.CreateSchema(schema))
    engine = sa.create_engine(make_url(dsn_with_search_path(uri, schema)).set(drivername="postgresql+psycopg"), connect_args={"application_name": schema})
    for row in (ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow, UserRow, DisabledIdentityRow, RoleLimitRow):
        row.__table__.create(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    # The secrets in the rows are under the wrapping secret before this one.
    service = build(write_pack(tmp_path / "pack"), sessions, settings={"HARTMESH_PROVIDER_KEYS_SECRET": "y" * 40, "HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS": WRAPPING["HARTMESH_PROVIDER_KEYS_SECRET"]}, backend="postgres")
    seed(sessions, service.catalog)
    with sessions.begin() as session:
        session.add(UserRow(id="ana", email="ana@example.test", system_role="user"))
        session.get(ConnectionClientRow, KEY).refused_at = None
        row = session.get(ServiceConnectionRow, CONNECTION)
        row.state, row.state_reason = "connected", None
    previous = service_connections.set_connection_store(service.store)

    def until_somebody_waits():
        query = sa.text("SELECT count(*) FROM pg_stat_activity WHERE application_name = :name AND wait_event_type = 'Lock'")
        pause = Event()
        for _ in range(500):
            with admin.connect() as connection:
                if connection.scalar(query, {"name": schema}):
                    return
            pause.wait(0.02)
        raise AssertionError("Nobody waits for the client")

    yield SimpleNamespace(service=service, sessions=sessions, until_somebody_waits=until_somebody_waits)
    service_connections.set_connection_store(previous)
    with engine.begin() as connection:
        connection.execute(sa.schema.DropSchema(schema, cascade=True))
    engine.dispose()
    admin.dispose()


def _against_a_finishing_sign_in(company, monkeypatch, other):
    """Run ``other`` while ana's sign-in holds the client and has not yet reached the connection."""
    service, state = company.service, "a-state"
    hashed = sign_in._hash(state)
    with company.sessions.begin() as session:
        session.add(
            ServiceSignInRow(
                state_hash=hashed,
                user_id="ana",
                service_id=SERVICE,
                scope="personal",
                client_id="moss-app",
                code_verifier_enc=service.store.cipher.wrap(f"service-sign-in:{hashed}:verifier", "a-verifier"),
                return_to="/workspace",
                created_at=NOW,
                expires_at=NOW.replace(year=9999),
            )
        )
    exchange = sign_in._consume(service, hashed, "ana", False, {"code": "a-code"})
    assert isinstance(exchange, sign_in.Exchange)
    with company.sessions.begin() as session:
        session.get(ConnectionClientRow, KEY).client_secret_enc = connections_cipher(WRAPPING).wrap(f"connection-client:{KEY}:secret", "moss-app-secret")
    holding, go_on = Event(), Event()
    save = ServiceConnectionRepository.save_connection

    def stop_before_saving(self, **values):
        holding.set()
        assert go_on.wait(20)
        return save(self, **values)

    monkeypatch.setattr(ServiceConnectionRepository, "save_connection", stop_before_saving)
    with ThreadPoolExecutor(2) as workers:
        finishing = workers.submit(sign_in._finish, service, hashed, "ana", False, exchange, None, None, False, TOKENS)
        try:
            assert holding.wait(20)
            following = workers.submit(other)
            company.until_somebody_waits()
        finally:
            go_on.set()
        finishing.result(timeout=20)
        result = following.result(timeout=20)
    with company.sessions() as session:
        return result, session.get(ServiceSignInRow, hashed).outcome, session.get(ServiceConnectionRow, CONNECTION), session.get(ConnectionClientRow, KEY)


def test_a_renewal_whose_app_is_refused_leaves_the_access_of_a_finishing_sign_in(company, monkeypatch):
    definition = service_connections.stored_definitions(owner_user_id="ana", company=False)[f"my_{SERVICE}"]
    access = service_credentials._read(definition, None, None)
    rejected, outcome, row, client = _against_a_finishing_sign_in(company, monkeypatch, lambda: service_credentials._reject(company.service.store, access, "client-replaced", refused_client=True))
    assert (rejected, outcome, row.state, client.refused_at) == (False, "reconnected", "connected", None)
    assert company.service.store.open(f"service-connection:{CONNECTION}:access", row.access_token_enc).key == "fresh-access"


def test_a_renewal_whose_app_is_refused_still_marks_both(company):
    definition = service_connections.stored_definitions(owner_user_id="ana", company=False)[f"my_{SERVICE}"]
    access = service_credentials._read(definition, None, None)
    assert service_credentials._reject(company.service.store, access, "client-replaced", refused_client=True)
    with company.sessions() as session:
        assert session.get(ServiceConnectionRow, CONNECTION).state_reason == "client-replaced"
        assert session.get(ConnectionClientRow, KEY).refused_at is not None


def test_disconnecting_reads_the_client_without_waiting_for_a_finishing_sign_in(company):
    """It holds the connection by then, so it must not write to the client, not even a rewrapped secret."""
    with company.sessions.begin() as holder:
        holder.get(ConnectionClientRow, KEY, with_for_update=True)
        with ThreadPoolExecutor(1) as worker:
            removing = worker.submit(_remove, company.service, SERVICE, "personal", "ana", False)
            try:
                cancellation = removing.result(timeout=5)
            finally:
                holder.rollback()
    assert (cancellation.client.client_id, cancellation.client.secret, cancellation.token) == ("moss-app", "moss-app-secret", "fictional-renewal")
    with company.sessions() as session:
        assert session.get(ServiceConnectionRow, CONNECTION) is None


def test_binding_hosts_at_the_start_locks_the_client_first(company):
    with company.sessions.begin() as session:
        session.get(ConnectionClientRow, KEY).issued_hosts = None
        session.get(ServiceConnectionRow, CONNECTION).issued_hosts = None
    with ThreadPoolExecutor(1) as worker, company.sessions.begin() as holder:
        holder.get(ConnectionClientRow, KEY, with_for_update=True)
        binding = worker.submit(company.service.store.bind_legacy_credentials)
        company.until_somebody_waits()
        holder.execute(sa.update(ServiceConnectionRow).where(ServiceConnectionRow.id == CONNECTION).values(last_error_at=datetime.now(UTC)))
        holder.commit()
        assert binding.result(timeout=20) == (1, 1)
