"""A network response cannot authorize a company credential after its administrator loses access."""

import asyncio
import os
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from support.service_examples import example_catalogue
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_synth_account_commands import world as world

from app.connections import probes, sign_in
from app.connections.service import build_service
from app.connections.store import ConnectionRefusal
from deerflow.persistence.postgres_schema import dsn_with_search_path
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow


@pytest_asyncio.fixture
async def connected(world):
    url = world.sf.kw["bind"].url
    if url.get_backend_name() == "sqlite":
        engine = sa.create_engine(url.set(drivername="sqlite"))
    else:
        async with world.sf() as db:
            schema = await db.scalar(sa.text("select current_schema()"))
        engine = sa.create_engine(make_url(dsn_with_search_path(os.environ["TEST_POSTGRES_URI"], schema)).set(drivername="postgresql+psycopg"))
    for model in (ConnectionServiceRow, ServiceConnectionRow, ConnectionClientRow, ProviderAppRow, ServiceSignInRow):
        model.__table__.create(engine, checkfirst=True)
    cfg = SimpleNamespace(database=SimpleNamespace(backend="sqlite" if engine.dialect.name == "sqlite" else "postgres"), connection_sign_in=SimpleNamespace(public_base_url="https://app.example.org", verification=True))
    service = build_service(cfg, environ={"HARTMESH_PROVIDER_KEYS_SECRET": "s" * 40}, sessions=sessionmaker(engine), read_extensions=lambda: {}, catalog=example_catalogue())
    try:
        yield service
    finally:
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("loss", ["demote", "disable", "release"])
@pytest.mark.parametrize("kind", ["key", "sign-in"])
async def test_lost_administrator_cannot_replace_a_company_credential_after_the_provider_answers(world, connected, monkeypatch, loss, kind):
    service = connected
    slug = "sample-pay" if kind == "key" else "sample-mail"
    service.set_enabled(slug, True, world.owner)
    if loss == "demote":
        world.person.oauth_provider = "test"
        world.person.oauth_issuer = "https://fixture.example"
        world.person.oauth_id = "administrator"
        await world.repo.update_user(world.person)
    waiting, resume = asyncio.Event(), asyncio.Event()
    complete = False

    async def provider(*_args, **_kwargs):
        if complete:
            waiting.set()
            await resume.wait()
        return (200, {"access_token": "confirmed-access", "token_type": "bearer", "refresh_token": "confirmed-refresh"}) if kind == "sign-in" else ["lookup"]

    if kind == "key":
        monkeypatch.setattr(probes, "probe_service_key", provider)

        async def submit():
            return await probes.put_key(service, slug, world.owner, {"api_key": "new-key" if complete else "prior-key"})
    else:
        service.set_client("sample-suite", "example-client", "example-secret", world.owner)
        monkeypatch.setattr(sign_in, "post_service", provider)

        async def submit():
            url = await sign_in.start(service, slug, scope="company", user=world.owner, administrator=True, return_to="/workspace", product="Test")
            state = parse_qs(urlsplit(url).query)["state"][0]
            return await sign_in.callback(service, user=world.owner, administrator=True, parameters={"state": state, "code": "fixture-code"})

    def saved():
        with service.store.transaction() as db:
            row = db.scalars(sa.select(ServiceConnectionRow)).one()
            return row.id, row.version, row.connected_at, row.connected_by, row.access_token_enc

    await submit()
    original = saved()
    complete = True
    pending = asyncio.create_task(submit())
    try:
        await asyncio.wait_for(waiting.wait(), 10)
        if loss == "demote":
            recorded, lowered, _ = await world.repo.limit_role("https://fixture.example", "administrator", "user")
            assert recorded and lowered == 1
            assert (await world.repo.get_user_by_id(world.owner)).system_role == "user"
        else:
            assert (await world.disable())["verdict"] == "disabled"
            if loss == "release":
                assert (await world.release())["released"] == world.owner
    finally:
        resume.set()
    if kind == "key":
        with pytest.raises(ConnectionRefusal) as refused:
            await pending
        assert refused.value.status == 403 and refused.value.reason == "not-administrator"
    else:
        assert await pending == "/workspace?connection_return=1"
        with service.store.transaction() as db:
            outcomes = list(db.scalars(sa.select(ServiceSignInRow.outcome)))
            assert "not-administrator" in outcomes or (loss == "release" and not outcomes)
    assert saved() == original


@pytest.mark.asyncio
async def test_admin_write_honors_identity_role_ceilings_and_the_explicit_local_auth_mode(world, connected, monkeypatch):
    from datetime import UTC, datetime

    from app.connections.authority import lock_company_administrator
    from app.gateway.auth_disabled import AUTH_DISABLED_USER_ID
    from deerflow.persistence.user.access import RoleLimitRow
    from deerflow.persistence.user.model import UserRow

    with connected.store.transaction(write=True) as db:
        db.add(RoleLimitRow(issuer="https://identity.example", subject="subject", role="user", limited_at=datetime.now(UTC)))
        # A saved administrator role can outlive the issuer's ceiling.
        for actor, issuer in (("limited", "https://identity.example/"), ("legacy", None), ("different", "https://other.example")):
            db.add(UserRow(id=actor, email=actor + "@example.com", system_role="admin", oauth_provider=actor, oauth_id="subject", oauth_issuer=issuer))
    with connected.store.transaction(write=True) as db:
        assert lock_company_administrator(db, "different")
        assert not lock_company_administrator(db, "limited")
        assert not lock_company_administrator(db, "legacy")
        db.get(UserRow, world.owner).needs_setup = True
        assert not lock_company_administrator(db, world.owner)
        monkeypatch.setattr("app.connections.authority.is_auth_disabled", lambda: False)
        assert not lock_company_administrator(db, AUTH_DISABLED_USER_ID)
        monkeypatch.setattr("app.connections.authority.is_auth_disabled", lambda: True)
        assert lock_company_administrator(db, AUTH_DISABLED_USER_ID)
        assert not lock_company_administrator(db, "roleless")
