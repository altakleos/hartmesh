"""Qualify packaged profiles across Gateway, database and ordinary run tools using local services."""

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import parse_qs
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from support.service_gateway import ORIGIN, PROFILES, ROOT, local_gateway
from test_service_connection_setup import installation as installation

from app.gateway import deps
from app.gateway.auth import config as auth_config
from app.gateway.auth.jwt import create_access_token
from app.gateway.auth.local_provider import LocalAuthProvider
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from deerflow.mcp import service_connections as runtime
from deerflow.mcp.personal_network import personal_httpx_client_factory
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.user_context import reset_current_user, set_current_user
from deerflow.tools.tools import get_available_tools


@pytest.fixture
def gateway(installation, monkeypatch, tmp_path):
    build, sessions, _ = installation
    with local_gateway(sessions, build().store.cipher, tmp_path, monkeypatch) as configure:
        yield configure


async def enable(client, entry, provider, *, configure_client=True):
    if entry.client == "provided" and configure_client:
        response = await client.put(f"{ROOT}/clients/{entry.client_key}", json={"client_id": provider.client_id, "client_secret": provider.client_secret})
        assert response.status_code == 200, response.text
    response = await client.put(f"{ROOT}/services/{entry.id}", json={"enabled": True})
    assert response.status_code == 200, response.text


async def connect(client, entry, provider, expected="connected", *, scope="company"):
    base = f"{ROOT}/{entry.id}"
    if entry.key_fields:
        fields = {field.name: provider.key if field.secret else provider.location for field in entry.key_fields}
        response = await client.put(base + "/key", json=fields)
        assert response.status_code == 200 and response.json()["method"] == "key", response.text
        assert provider.key not in response.text
    else:
        started = await client.post(base + "/sign-in", json={"scope": scope, "return_to": "/workspace?settings=connections"})
        assert started.status_code == 200, started.text
        async with personal_httpx_client_factory() as browser:
            approved = await browser.get(started.json()["authorize_url"])
        assert approved.status_code == 302
        returned = await client.get(approved.headers["location"])
        assert returned.status_code == 303 and returned.headers["location"] == "/workspace?settings=connections&connection_return=1"
        state = (await client.get(ROOT + "?returned=1")).json()
        assert state["returned"]["outcome"] == expected, state["returned"]
        assert (await client.get(ROOT + "?returned=1")).json()["returned"] is None


async def ordinary_tool(entry, provider, scope="company"):
    config = SimpleNamespace(tools=[], models=[], get_model_config=lambda _: None)
    inventory = await asyncio.to_thread(get_available_tools, app_config=config)
    prefix = ("Company " if scope == "company" else "Your ") + entry.name + ": "
    tools = [tool for tool in inventory if tool.description.startswith(prefix)]
    assert tools
    for tool in tools:
        assert await tool.ainvoke({}) is not None
    calls = [json.loads(body) for body in provider.bodies("/mcp")]
    raw_names = {call["params"]["name"] for call in calls if call.get("method") == "tools/call"}
    selected = getattr(entry.tools, scope)
    allowed = set(provider.tools) if selected is None else set(selected).intersection(provider.tools)
    assert raw_names == allowed
    return tools[0]


def counts(provider):
    return len(provider.bodies("/mcp")), len(provider.bodies("/token"))


def assert_recorded_action(row, projection, prefix, actor, start, end):
    assert getattr(row, f"{prefix}_by") == projection[f"{prefix}_by"] == actor
    stored = getattr(row, f"{prefix}_at")
    if stored.tzinfo is None:  # SQLite returns UTC without an offset.
        stored = stored.replace(tzinfo=UTC)
    assert start <= stored <= end
    assert datetime.fromisoformat(projection[f"{prefix}_at"]) == stored


@pytest.mark.asyncio
async def test_authenticated_switch_setup_and_reconnect_persist_each_actor_and_action_time(installation, monkeypatch, tmp_path):
    build, sessions, _ = installation
    first, second = str(uuid4()), str(uuid4())
    with local_gateway(sessions, build().store.cipher, tmp_path, monkeypatch, actor_id=None) as configure:
        env = configure("gmail")
        entry = env.entries[0]
        provider = env.providers[entry.id]
        with sessions.begin() as db:
            url = db.get_bind().url
            for actor, email in [(first, "ana@example.com"), (second, "ben@example.com")]:
                db.add(UserRow(id=actor, email=email, system_role="admin"))
        auth_db = create_async_engine(url.set(drivername="sqlite+aiosqlite") if url.get_backend_name() == "sqlite" else url)
        try:
            accounts = LocalAuthProvider(SQLiteUserRepository(async_sessionmaker(auth_db)))
            monkeypatch.setattr(deps, "get_local_provider", lambda: accounts)
            monkeypatch.setattr(auth_config, "_auth_config", auth_config.AuthConfig(jwt_secret="fixture-only-connection-audit-secret"))
            async with env.client as ana, httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url=ORIGIN) as ben:
                assert (await ana.get(ROOT)).status_code == 401
                ana.cookies.set("access_token", create_access_token(first))
                ben.cookies.set("access_token", create_access_token(second))

                before_switch = datetime.now(UTC)
                assert (await ana.put(f"{ROOT}/services/gmail", json={"enabled": True})).status_code == 200
                before_setup = datetime.now(UTC)
                assert (await ben.put(f"{ROOT}/clients/google", json={"client_id": provider.client_id, "client_secret": provider.client_secret})).status_code == 200
                before_connection = datetime.now(UTC)
                await connect(ana, entry, provider)
                before_reconnect = datetime.now(UTC)
                [view] = (await ben.get(ROOT)).json()["services"]
                with sessions() as db:
                    original = db.scalars(select(ServiceConnectionRow)).one()
                    connection_id = original.id
                    assert_recorded_action(original, view["company"], "connected", first, before_connection, before_reconnect)

                await connect(ben, entry, provider, "reconnected")
                after_reconnect = datetime.now(UTC)
                [view] = (await ana.get(ROOT)).json()["services"]
                with sessions() as db:
                    switch = db.get(ConnectionServiceRow, "gmail")
                    setup = db.get(ConnectionClientRow, "google")
                    connection = db.scalars(select(ServiceConnectionRow)).one()
                    assert connection.id == connection_id
                    assert_recorded_action(switch, view, "enabled", first, before_switch, before_setup)
                    assert_recorded_action(setup, view["setup"], "set", second, before_setup, before_connection)
                    assert_recorded_action(connection, view["company"], "connected", second, before_reconnect, after_reconnect)

                before_disable = datetime.now(UTC)
                assert (await ben.put(f"{ROOT}/services/gmail", json={"enabled": False})).status_code == 200
                before_rotation = datetime.now(UTC)
                assert (await ana.put(f"{ROOT}/clients/google", json={"client_id": provider.client_id, "client_secret": "replacement"})).status_code == 200
                after_rotation = datetime.now(UTC)
                [view] = (await ben.get(ROOT)).json()["services"]
                with sessions() as db:
                    assert_recorded_action(db.get(ConnectionServiceRow, "gmail"), view, "enabled", second, before_disable, before_rotation)
                    assert_recorded_action(db.get(ConnectionClientRow, "google"), view["setup"], "set", first, before_rotation, after_rotation)
        finally:
            await auth_db.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(("profile", "scope"), [(name, "company") for name in PROFILES] + [(name, "personal") for name in PROFILES if name not in {"stripe", "highlevel"}])
async def test_connection_lifecycle_on_packaged_profile(gateway, profile, scope):
    env = gateway(profile)
    runtime_name = "my_" + profile if scope == "personal" else profile
    identity = set_current_user(SimpleNamespace(id="admin"))
    try:
        await exercise_lifecycle(env, scope, runtime_name)
    finally:
        reset_current_user(identity)


async def exercise_lifecycle(env, scope, runtime_name):
    [entry] = env.entries
    provider = env.providers[entry.id]
    path = f"{ROOT}/{entry.id}"
    async with env.client as client:
        await enable(client, entry, provider)
        await connect(client, entry, provider, scope=scope)
        check = await client.post(path + "/check?scope=" + scope)
        assert check.status_code == 200 and check.json()["tool_names"] == list(provider.tools)
        action = await ordinary_tool(entry, provider, scope)
        before = counts(provider)
        env.mode(False)
        assert (await client.get(ROOT)).json()["services"] == []
        assert (await client.put(f"{ROOT}/services/{entry.id}", json={"enabled": True})).status_code == 404
        assert not runtime.stored_definitions(owner_user_id="admin")[runtime_name].enabled
        with pytest.raises(runtime.ServiceConnectionUnavailable):
            await action.ainvoke({})
        assert counts(provider) == before
        env.mode(True)
        action = await ordinary_tool(entry, provider, scope)
        if entry.key_fields:
            original = provider.key
            provider.key = original + "-replaced"
        else:
            provider.authority.access.clear()
            assert await action.ainvoke({}) is not None
            exchanges = [parse_qs(body.decode()).get("grant_type") for body in provider.bodies("/token")]
            assert exchanges.count(["refresh_token"]) == 1
            assert env.app.state.connection_service.status()["by_state"]["connected"] == 1
            provider.authority.access.clear()
            provider.authority.refresh.clear()
        with pytest.raises(runtime.ConnectionNeedsReconnect):
            await action.ainvoke({})
        [view] = (await client.get(ROOT)).json()["services"]
        assert view[scope]["state"] == "needs-reconnect"
        with env.sessions() as session:
            original_id = session.scalar(select(ServiceConnectionRow.id))
        await connect(client, entry, provider, "reconnected", scope=scope)
        with env.sessions() as session:
            assert session.scalar(select(ServiceConnectionRow.id)) == original_id
        action = await ordinary_tool(entry, provider, scope)
        active_refresh = set(provider.authority.refresh)
        removed = await client.delete(path + "?scope=" + scope)
        assert removed.status_code == 200 and removed.json()["revoked"] is (True if entry.revocation_endpoint else None)
        if entry.revocation_endpoint:
            assert active_refresh and not (active_refresh & provider.authority.refresh.keys())
        assert (await client.get(ROOT)).json()["services"][0][scope] is None
        after = counts(provider)
        assert not runtime.stored_definitions(owner_user_id="admin")
        with pytest.raises(runtime.ServiceConnectionUnavailable):
            await action.ainvoke({})
        assert counts(provider) == after


@pytest.mark.asyncio
@pytest.mark.parametrize("removed", ["gmail", "google-calendar"])
@pytest.mark.parametrize("coupled", [False, True], ids=["independent-revocation", "coupled-revocation"])
async def test_shared_google_client_keeps_the_other_local_connection(gateway, coupled, removed):
    env = gateway("gmail", "google-calendar")
    gmail, calendar = env.entries
    mail, agenda = env.providers.values()
    mail.authority.revoke_all_for_client = coupled
    async with env.client as client:
        await enable(client, gmail, mail)
        await enable(client, calendar, agenda, configure_client=False)
        await connect(client, gmail, mail)
        await connect(client, calendar, agenda)
        remaining = calendar if removed == gmail.id else gmail
        tool = await ordinary_tool(remaining, env.providers[remaining.id])
        assert (await client.delete(f"{ROOT}/{removed}?scope=company")).json() == {"revoked": None}
        assert not mail.bodies("/revoke")
        mail.authority.access.clear()
        assert await tool.ainvoke({}) is not None
        refreshes = [parse_qs(body.decode()).get("grant_type") for body in mail.bodies("/token")]
        assert refreshes.count(["refresh_token"]) == 1
        states = {row["service_id"]: row["company"] for row in (await client.get(ROOT)).json()["services"]}
        assert states[removed] is None
        assert states[remaining.id]["state"] == "connected"
        with env.sessions() as session:
            assert session.scalars(select(ConnectionClientRow.client_key)).all() == ["google"]
