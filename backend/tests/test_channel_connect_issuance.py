"""A request admitted before account or provider removal cannot issue a usable code afterwards."""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
from _router_auth_helpers import make_authed_test_app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import DropSchema
from support.postgres import asyncpg_test_url

from app.channels.runtime_config_store import ChannelRuntimeConfigStore, SqlChannelRuntimeConfigStore
from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.accounts import AccountsCommand
from app.gateway.auth.models import User
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.routers import channel_connections
from deerflow.config.app_config import AppConfig
from deerflow.persistence.channel_connections import ChannelConnectionRepository, ChannelCredentialCipher
from deerflow.persistence.channel_runtime_configs import SqlChannelRuntimeConfigRepository
from deerflow.persistence.engine import close_engine, get_engine, get_session_factory, init_engine
from deerflow.persistence.postgres_schema import dsn_with_search_path

_CREDENTIALS = {"bot_token": "test", "app_token": "test"}
_CONNECT = "/api/channels/slack/connect"
_RUNTIME = "/api/channels/slack/runtime-config"
_DISABLE = {"X-HartMesh-Channel-Action": "disable-for-everyone"}


@pytest.fixture
async def stores(tmp_path, request, monkeypatch):
    schema = None
    if request.param == "postgres":
        uri = os.environ.get("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("requires TEST_POSTGRES_URI")
        schema = f"channel_issuance_{uuid4().hex}"
        await init_engine("postgres", url=asyncpg_test_url(uri), postgres_schema=schema)
        sync = create_engine(make_url(dsn_with_search_path(uri, schema)).set(drivername="postgresql+psycopg"))
    else:
        path = tmp_path / "channels.db"
        await init_engine("sqlite", url=f"sqlite+aiosqlite:///{path}", sqlite_dir=str(tmp_path))
        sync = create_engine(f"sqlite:///{path}")
    try:
        config = AppConfig.model_validate(
            {
                "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
                "channel_connections": {"enabled": True, "slack": {"enabled": True}},
                "channels": {"slack": {"enabled": True, **_CREDENTIALS}},
            }
        )
        monkeypatch.setattr(channel_connections, "_get_app_config", lambda: config)
        monkeypatch.setattr("app.channels.service.get_channel_service", lambda: None)
        monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "0")
        cipher = ChannelCredentialCipher.from_key("test")
        local = ChannelRuntimeConfigStore(tmp_path / "runtime-config.json") if request.param == "json" else None

        def client(user, repo):
            app = make_authed_test_app(user_factory=lambda: user, signed_in=True)
            app.state.channel_connection_repo = repo
            app.state.channel_runtime_config_store = local or SqlChannelRuntimeConfigStore(SqlChannelRuntimeConfigRepository(sessionmaker(sync)), cipher=cipher)
            app.include_router(channel_connections.router)
            return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

        factory = get_session_factory()
        yield SQLiteUserRepository(factory), ChannelConnectionRepository(factory), ChannelConnectionRepository(factory), client
    finally:
        sync.dispose()
        if schema:
            async with get_engine().begin() as connection:
                await connection.execute(DropSchema(schema, cascade=True))
        await close_engine()


@pytest.mark.anyio
@pytest.mark.parametrize("stores", ["sqlite", "postgres", "json"], indirect=True)
@pytest.mark.parametrize("change", ["disable", "reenable", "remove", "reconfigure", "after_commit"])
async def test_issuance_cannot_outlive_removal(stores, monkeypatch, change):
    users, issuing, peer, client = stores
    user = await users.create_user(User(email="user@example.com", oauth_provider="sso", oauth_id="one", oauth_issuer="https://login.example.com"))
    owner = str(user.id)
    accounts = AccountsCommand(users, schedules=None, tokens=None, channel_connections=peer)
    issue = issuing.create_oauth_state_within_cap
    attempted = []

    async def interrupt_issuance(**kwargs):
        attempted.append(kwargs["state"])
        if change == "after_commit":
            assert await issue(**kwargs)
        if change in ("disable", "reenable"):
            disabled = await accounts.run("disable", email=user.email)
            assert disabled["returncode"] == 0 and disabled["sessions_ended"]
            if change == "reenable":
                assert (await accounts.run("enable", email=user.email))["returncode"] == 0
        else:
            async with client(User(email="admin@example.com", system_role="admin"), peer) as admin:
                assert (await admin.delete(_RUNTIME, headers=_DISABLE)).status_code == 200
                if change == "reconfigure":
                    assert (await admin.post(_RUNTIME, json={"values": _CREDENTIALS})).status_code == 200
        return change == "after_commit" or await issue(**kwargs)

    monkeypatch.setattr(issuing, "create_oauth_state_within_cap", interrupt_issuance)
    async with client(user, issuing) as browser:
        response = await browser.post(_CONNECT)
    [code] = attempted
    binding = await peer.confirm_binding(provider="slack", state=code, external_account_id="account", workspace_id="workspace")
    assert (response.status_code, code in response.text, binding) == (409, False, None)
    assert await peer.count_oauth_states(owner_user_id=owner, provider="slack") == 0
    if change in ("reenable", "reconfigure"):
        async with client(await users.get_user_by_id(owner), peer) as fresh:
            assert (await fresh.post(_CONNECT)).status_code == 200


@pytest.mark.anyio
@pytest.mark.parametrize("stores", ["sqlite", "postgres"], indirect=True)
async def test_tombstone_and_pending_codes_roll_back_together(stores, monkeypatch):
    users, issuing, peer, client = stores
    user = await users.create_user(User(email="user@example.com"))
    disconnect = SqlChannelRuntimeConfigStore.disconnect_in_session

    async def fail_after_tombstone(self, provider, session):
        assert await disconnect(self, provider, session)
        raise RuntimeError("interrupted removal")

    monkeypatch.setattr(SqlChannelRuntimeConfigStore, "disconnect_in_session", fail_after_tombstone)
    async with client(user, issuing) as browser, client(User(email="admin@example.com", system_role="admin"), peer) as admin:
        code = (await browser.post(_CONNECT)).json()["code"]
        with pytest.raises(RuntimeError, match="interrupted removal"):
            await admin.delete(_RUNTIME, headers=_DISABLE)
        assert (await browser.post(_CONNECT)).status_code == 200
        assert await peer.confirm_binding(provider="slack", state=code, external_account_id="account", workspace_id="workspace")


@pytest.mark.anyio
@pytest.mark.parametrize("stores", ["sqlite", "postgres"], indirect=True)
async def test_browser_issuance_requires_a_live_account_before_session_invalidation(stores):
    users, issuing, _, client = stores
    user = User(email="user@example.com", oauth_provider="sso", oauth_id="one", oauth_issuer="https://login.example.com")
    async with client(user, issuing) as browser:
        assert (await browser.post(_CONNECT)).status_code == 409
        await users.create_user(user)
        await users.disable_identity(user.oauth_issuer, user.oauth_id, actor=OPERATOR)
        assert (await browser.post(_CONNECT)).status_code == 409
    assert await issuing.count_oauth_states(owner_user_id=str(user.id), provider="slack") == 0


@pytest.mark.anyio
@pytest.mark.parametrize("stores", ["sqlite", "postgres"], indirect=True)
@pytest.mark.parametrize("kind", ["local", "provider", "issuerless"])
async def test_refusal_blocks_transfer_and_replay_before_the_hold_sweep(stores, monkeypatch, kind):
    from app.channels.service import _make_connection_repo
    from deerflow.config.channel_connections_config import ChannelConnectionsConfig

    users, issuing, peer, client = stores
    monkeypatch.setattr(channel_connections, "sign_on_only", lambda: False)
    worker = _make_connection_repo(ChannelConnectionsConfig(enabled=True), credentials_cipher=ChannelCredentialCipher.from_key("test"))
    issuer = "https://login.example.com"
    provider = {} if kind == "local" else {"oauth_provider": "sso", "oauth_id": "one", "oauth_issuer": None if kind == "issuerless" else f"\t{issuer}/ "}
    user = await users.create_user(User(email="user@example.com", **provider))
    selector = {"email": user.email} if kind == "local" else {"issuer": issuer, "subject": user.oauth_id}
    prior_user = await users.create_user(User(email="prior@example.com"))
    identity = {"provider": "slack", "external_account_id": "prior", "workspace_id": "workspace"}
    prior = await worker.upsert_connection(owner_user_id=str(prior_user.id), **identity)
    await worker.store_credentials(prior["id"], access_token="offline", extra={"context": "initial"})
    credentials = await worker.get_credentials(prior["id"])
    assert credentials is not None
    async with client(user, issuing) as browser:
        first = (await browser.post(_CONNECT)).json()["code"]
        second = (await browser.post(_CONNECT)).json()["code"]
    delivered = {**identity, "external_account_id": "existing", "state": first, "platform_event_id": "event-1"}
    confirmed = await worker.confirm_binding(**delivered)
    assert confirmed is not None
    disable = users.disable_identity
    results = []

    async def redeem_between_refusal_and_hold(*args, **kwargs):
        change = await disable(*args, **kwargs)
        results.append(await worker.confirm_binding(**delivered))
        results.append(await worker.confirm_binding(**identity, state=second, platform_event_id="event-2"))
        return change

    monkeypatch.setattr(users, "disable_identity", redeem_between_refusal_and_hold)
    command = AccountsCommand(users, schedules=None, tokens=None, channel_connections=peer)
    disabled = await command.run("disable", **selector)
    enabled = await command.run("enable", restore_held=True, **selector)
    assert disabled["returncode"] == enabled["returncode"] == 0
    assert results == [None, None]
    assert disabled["surfaces"]["channel_bindings"]["connect_codes_ended"] == 1
    assert enabled["restored"]["channel_bindings"] == [confirmed.connection_id]
    assert (await worker.find_connection_by_external_identity(**identity))["id"] == prior["id"]
    assert await worker.get_credentials(prior["id"]) == credentials
    assert await worker.confirm_binding(**identity, state=second, platform_event_id="event-2") is None


@pytest.mark.anyio
@pytest.mark.parametrize("stores", ["sqlite", "postgres"], indirect=True)
@pytest.mark.parametrize("change", ["removed", "restored_without_sweep"])
async def test_account_backed_code_cannot_become_an_unbound_or_restored_credential(stores, change):
    from sqlalchemy import delete

    from deerflow.persistence.user.model import UserRow

    users, issuing, peer, client = stores
    user = await users.create_user(User(email="user@example.com", oauth_provider="sso", oauth_id="one", oauth_issuer="https://login.example.com"))
    owner = str(user.id)
    async with client(user, issuing) as browser:
        code = (await browser.post(_CONNECT)).json()["code"]

    if change == "removed":
        async with issuing.session_factory.begin() as session:
            await session.execute(delete(UserRow).where(UserRow.id == owner))
    else:
        # Simulate the disable command being interrupted before its code sweep.
        await users.disable_identity(user.oauth_issuer, user.oauth_id, actor=OPERATOR)
        await users.end_sessions(owner)
        await users.enable_identity(user.oauth_issuer, user.oauth_id, actor=OPERATOR)

    assert await peer.confirm_binding(provider="slack", state=code, external_account_id="platform", workspace_id="workspace") is None
    assert await peer.consume_oauth_state(provider="slack", state=code) is None
    assert await peer.list_connections(owner) == []


@pytest.mark.anyio
@pytest.mark.parametrize("stores", ["sqlite", "postgres"], indirect=True)
async def test_account_proof_stays_private_in_all_attempt_metadata(stores):
    users, issuing, peer, client = stores
    user = await users.create_user(User(email="user@example.com", oauth_provider="sso", oauth_id="one", oauth_issuer="https://login.example.com", token_version=7))
    async with client(user, issuing) as browser:
        first = (await browser.post(_CONNECT)).json()["code"]
        second = (await browser.post(_CONNECT)).json()["code"]
    assert await peer.get_pending_binding_metadata(provider="slack", state=first) == {}
    assert (await peer.consume_oauth_state(provider="slack", state=first))["metadata"] == {}
    seen = []
    assert await peer.confirm_binding(provider="slack", state=second, external_account_id="platform", workspace_id="workspace", workspace_name_from_attempt=seen.append)
    assert seen == [{}]
    assert (await peer.list_connections(str(user.id)))[0]["metadata"] == {}


@pytest.mark.anyio
@pytest.mark.parametrize("stores", ["sqlite", "postgres"], indirect=True)
@pytest.mark.parametrize("local_passwords", [True, False])
async def test_accountless_local_and_unbound_internal_codes_still_work(stores, tmp_path, monkeypatch, local_passwords):
    from fastapi import FastAPI, Request, Response

    from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED, AUTH_SOURCE_INTERNAL, get_auth_disabled_user
    from app.gateway.internal_auth import get_internal_user

    _, issuing, peer, _ = stores
    config = channel_connections._get_app_config()
    config.auth.local.enabled = local_passwords
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: config)
    app = FastAPI()
    app.state.channel_connection_repo = issuing
    app.state.channel_runtime_config_store = ChannelRuntimeConfigStore(tmp_path / "local.json")
    for source, user in ((AUTH_SOURCE_AUTH_DISABLED, get_auth_disabled_user()), (AUTH_SOURCE_INTERNAL, get_internal_user("unbound"))):
        request = Request({"type": "http", "app": app, "state": {"user": user, "auth_source": source}})
        attempt = await channel_connections.connect_channel_provider("slack", request, Response())
        binding = await peer.confirm_binding(provider="slack", state=attempt.code, external_account_id=source, workspace_id="workspace")
        assert binding.owner_user_id == user.id


@pytest.mark.anyio
@pytest.mark.parametrize("stores", ["sqlite", "postgres"], indirect=True)
async def test_switch_to_sign_on_only_blocks_local_transfer_and_replay(stores, monkeypatch):
    from app.channels.service import _make_connection_repo
    from deerflow.config.channel_connections_config import ChannelConnectionsConfig

    users, issuing, _, client = stores
    config = channel_connections._get_app_config()
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: config)
    worker = _make_connection_repo(ChannelConnectionsConfig(enabled=True), credentials_cipher=ChannelCredentialCipher.from_key("test"))
    owner = await users.create_user(User(email="local@example.com"))
    prior = await users.create_user(User(email="prior@example.com", oauth_provider="sso", oauth_id="prior", oauth_issuer="https://login.example.com"))
    target = {"provider": "slack", "external_account_id": "protected", "workspace_id": "workspace"}
    active = await worker.upsert_connection(owner_user_id=str(prior.id), **target)
    await worker.store_credentials(active["id"], access_token="offline")
    credentials = await worker.get_credentials(active["id"])
    async with client(owner, issuing) as browser:
        first, second = [(await browser.post(_CONNECT)).json()["code"] for _ in range(2)]
    delivered = {**target, "external_account_id": "local", "state": first, "platform_event_id": "event"}
    assert await worker.confirm_binding(**delivered)

    config.auth.local.enabled = False
    replay = await worker.confirm_binding(**delivered)
    transfer = await worker.confirm_binding(**target, state=second)
    assert (replay, transfer) == (None, None)
    assert await worker.consume_oauth_state(provider="slack", state=second) is None
    assert (await worker.find_connection_by_external_identity(**target))["id"] == active["id"]
    assert await worker.get_credentials(active["id"]) == credentials
    async with client(prior, issuing) as browser:
        allowed = (await browser.post(_CONNECT)).json()["code"]
    assert await worker.confirm_binding(**target, state=allowed)
