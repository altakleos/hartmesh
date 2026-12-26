"""Personal connection switches belong to the signed-in person on one accessible synth."""

from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker
from support.service_examples import example_catalogue
from test_agent_conversation_http import app_for
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_synth_account_commands import world as world

from app.connections.service import build_service
from deerflow.mcp.service_host_binding import connection_hosts
from deerflow.persistence.service_connections.model import ConnectionServiceRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.spaces.contract import PrincipalRef

pytestmark = pytest.mark.asyncio


def browser(world, monkeypatch, who, service=None):
    app = app_for(world.service, world.authority, None, monkeypatch, actor=PrincipalRef("human", who))
    app.state.connection_service = service
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture", "csrf_token": "fixture"}, headers={"X-CSRF-Token": "fixture"})


def installation(world):
    # Route reads borrow the synth's transaction, including the access check.
    return build_service(SimpleNamespace(), environ={"HARTMESH_PROVIDER_KEYS_SECRET": "s" * 32}, sessions=sessionmaker(world.sf.kw["bind"].sync_engine), catalog=example_catalogue())


def personal(db, service, owner, service_id="sample-mail"):
    entry = service.catalog.entry(service_id)
    return ServiceConnectionRepository(db).save_connection(
        service_id=service_id,
        issued_hosts=connection_hosts(entry) if entry else None,
        scope="personal",
        owner_user_id=owner,
        method="sign-in",
        client_id="client",
        connected_by=owner,
        connected_at=datetime.now(UTC),
        account_label=f"{owner}@example.com",
        scopes_granted=[],
        access_expires_at=None,
        wrap_for_id=lambda row_id: (service.store.cipher.wrap(f"service-connection:{row_id}:access", "test-token"), None),
    )[0]


async def test_unknown_and_unshared_synths_answer_unavailable_before_connection_checks(world, monkeypatch):
    agent = await world.synth("private")
    async with browser(world, monkeypatch, world.peer) as http:
        for ident in (agent.id, "0" * 32, "no%00such"):
            path = f"/api/agent-instances/{ident}/my-connections"
            for method in ("GET", "PUT", "DELETE"):
                response = await http.request(method, path + ("/sample-mail" if method != "GET" else ""))
                assert response.status_code == 404 and response.json()["reason"] == "unavailable", (method, response.text)


async def test_only_the_readers_own_connections_are_listed_and_granted_with_or_without_a_synth_owner(world, monkeypatch):
    from deerflow.config import app_config

    service = installation(world)
    agent = await world.synth("shared", world.peer)
    async with world.sf.begin() as db:
        for who in [world.owner, world.peer]:
            await db.run_sync(personal, service, who)
        await db.run_sync(personal, service, world.owner, "sample-board")
        db.add(ConnectionServiceRow(service_id="sample-mail", enabled=True, enabled_by="admin", enabled_at=datetime.now(UTC)))
    path = f"/api/agent-instances/{agent.id}/my-connections"
    monkeypatch.setattr(app_config, "agent_connections_enabled", lambda: True)
    async with browser(world, monkeypatch, world.peer, service) as http:
        listing = await http.get(path)
        assert listing.status_code == 200, listing.text
        rows = listing.json()["connections"]
        sample = service.catalog.entry("sample-mail")
        assert rows == [
            {
                "service_id": "sample-mail",
                "name": "Sample Mail",
                "account_label": f"{world.peer}@example.com",
                "state": "connected",
                "granted": False,
                "granted_at": None,
                "choice": None,
                "choices": None,
                "limited": True,
                "picture": service.catalog.picture_url("sample-mail"),
                "glyph": "mail",
                "limit_note": sample.display.limit_notes["shared_synth"].model_dump(),
            }
        ]
        assert (await http.put(path + "/sample-board")).json()["reason"] == "not-connected"
        assert (await http.put(path + "/sample-mail")).status_code == 204
        stamp = (await http.get(path)).json()["connections"][0]["granted_at"]
        assert stamp
        assert (await http.put(path + "/sample-mail")).status_code == 204
        assert (await http.get(path)).json()["connections"][0]["granted_at"] == stamp
        await world.disable()
        assert (await http.delete(path + "/sample-mail")).status_code == 204
        assert (await http.delete(path + "/sample-mail")).status_code == 204
        assert (await http.put(path + "/sample-mail")).status_code == 204
        monkeypatch.setattr(app_config, "agent_connections_enabled", lambda: False)
        assert (await http.put(path + "/sample-mail")).json()["reason"] == "not-available"
        assert (await http.delete(path + "/sample-mail")).status_code == 204
        assert not (await http.get(path)).json()["connections"][0]["granted"]


@pytest.mark.parametrize("revoke", ["unshare", "disable", "disconnect", "replace"])
@pytest.mark.parametrize("grant_first", [False, True])
async def test_a_concurrent_withdrawal_never_leaves_personal_access_for_the_synth(world, monkeypatch, revoke, grant_first):
    import asyncio
    import threading

    from app.connections.accounts import _remove
    from app.connections.personal_grants import change_personal_grant
    from deerflow.agent_instances.sharing import change_person
    from deerflow.config import app_config
    from deerflow.persistence.service_connections.model import SynthConnectionGrantRow

    svc = installation(world)
    agent = await world.synth("shared", world.peer)
    person = PrincipalRef("human", world.peer)
    async with world.sf.begin() as db:
        await db.run_sync(personal, svc, world.peer)
        db.add(ConnectionServiceRow(service_id="sample-mail", enabled=True, enabled_by="admin", enabled_at=datetime.now(UTC)))

    ready, resume = threading.Event(), threading.Event()
    if grant_first:
        # The grant holds the synth, person and credential locks at this point.
        def feature():
            ready.set()
            assert resume.wait(15)
            return True

        monkeypatch.setattr(app_config, "agent_connections_enabled", feature)
    else:
        # The request observed the original connection before the withdrawal.
        reserve = world.service._reserve_writer

        async def pause_once(db):
            if not ready.is_set():
                ready.set()
                await asyncio.to_thread(resume.wait, 15)
            await reserve(db)

        monkeypatch.setattr(world.service, "_reserve_writer", pause_once)
        monkeypatch.setattr(app_config, "agent_connections_enabled", lambda: True)

    started = asyncio.Event()

    async def withdraw():
        started.set()
        if revoke == "unshare":
            return await change_person(world.service, actor=PrincipalRef("human", world.owner), instance_id=agent.id, user_id=world.peer, share=False)
        if revoke == "disable":
            return await world.command.run("disable", account_id=world.peer)
        async with world.sf() as db:
            # The production disconnect owns its transaction. The test service
            # borrows the async engine via SQLAlchemy's adapted sync connection.
            await db.run_sync(lambda _: _remove(svc, "sample-mail", "personal", world.peer, False))
        if revoke == "replace":
            async with world.sf.begin() as db:
                await db.run_sync(personal, svc, world.peer)

    grant = asyncio.create_task(change_personal_grant(world.service, svc, person, agent.id, "sample-mail", give=True))
    if not await asyncio.to_thread(ready.wait, 15):
        assert not grant.done(), repr(grant.exception())
        pytest.fail("grant did not reach the test barrier")
    try:
        removal = asyncio.create_task(withdraw())
        await asyncio.wait_for(started.wait(), 15)
        if grant_first:
            assert not removal.done()
        else:
            await asyncio.wait_for(asyncio.shield(removal), 15)
    finally:
        resume.set()
    result, removed = await asyncio.wait_for(asyncio.gather(grant, removal, return_exceptions=True), 25)
    assert not isinstance(removed, BaseException), repr(removed)
    if grant_first:
        assert result is None
    elif revoke in {"disconnect", "replace"}:
        assert result.reason == "not-connected"
    else:
        from deerflow.agent_instances.contract import AgentDenied

        assert isinstance(result, AgentDenied)
    async with world.sf() as db:
        assert list(await db.scalars(select(SynthConnectionGrantRow.connection_id))) == []


async def test_disconnected_retired_and_switched_off_services_retain_only_their_existing_switches(world, monkeypatch):
    from deerflow.config import app_config
    from deerflow.persistence.service_connections.model import ServiceConnectionRow

    svc = installation(world)
    synth = await world.synth("private")
    async with world.sf.begin() as db:
        row_id = await db.run_sync(personal, svc, world.owner)
        await db.run_sync(personal, svc, world.owner, "retired")
        db.add(ConnectionServiceRow(service_id="sample-mail", enabled=True, enabled_by="admin", enabled_at=datetime.now(UTC)))
    path = f"/api/agent-instances/{synth.id}/my-connections"
    monkeypatch.setattr(app_config, "agent_connections_enabled", lambda: True)
    async with browser(world, monkeypatch, world.owner, svc) as http:
        refusal = (await http.put(path + "/retired")).json()
        assert refusal["reason"] == "no-longer-offered"
        assert refusal["detail"] == "This service is not available right now."
        assert (await http.put(path + "/absent")).json()["reason"] == "not-connected"
        assert (await http.delete(path + "/absent")).status_code == 204
        async with world.sf.begin() as db:
            row = await db.get(ServiceConnectionRow, row_id)
            row.state, row.state_reason = "needs-reconnect", "token-refused"
        assert (await http.put(path + "/sample-mail")).status_code == 204
        rows = (await http.get(path)).json()["connections"]
        assert [(r["service_id"], r["state"], r["granted"]) for r in rows] == [("sample-mail", "needs-reconnect", True), ("retired", "no-longer-offered", False)]
        assert rows[0]["limited"] == (svc.catalog.entry("sample-mail").tools.personal is not None)
        async with world.sf.begin() as db:
            (await db.get(ConnectionServiceRow, "sample-mail")).enabled = False
        assert (await http.put(path + "/sample-mail")).json()["reason"] == "service-off"
        row = (await http.get(path)).json()["connections"][0]
        assert row["state"] == "switched-off" and row["granted"]
        assert (await http.delete(path + "/sample-mail")).status_code == 204
