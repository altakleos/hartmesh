"""Seat release commits only its own rows and cancels through the restricted provider client."""

import asyncio
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest
from sqlalchemy import select
from support.service_endpoint_stub import ServiceEndpointStub, route_service_stubs
from support.service_examples import example_entry
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts

from app.connections.cipher import connections_cipher
from app.connections.service import build_service
from app.gateway.account_data import delete, removal
from app.gateway.auth.accounts import AccountsCommand
from app.gateway.auth.models import User
from deerflow.mcp.service_catalog import ServiceCatalog
from deerflow.mcp.service_host_binding import client_hosts, connection_hosts
from deerflow.persistence.service_connections.model import ConnectionClientRow, ServiceConnectionRow, ServiceSignInRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository


def seed(db, *, owner, peer, cipher, provider, entry):
    now = datetime.now(UTC)
    repo = ServiceConnectionRepository(db)
    db.add(
        ConnectionClientRow(
            client_key="sample-suite",
            client_id=provider.client_id,
            client_secret_enc=cipher.wrap("connection-client:sample-suite:secret", provider.client_secret),
            source="provided",
            redirect_uri="https://web.test/return",
            set_by=owner,
            set_at=now,
            issued_hosts=client_hosts(entry),
        )
    )
    for scope, user, service, token in (("personal", owner, "sample-mail", "own-token"), ("personal", owner, "retired", "old-token"), ("personal", peer, "sample-mail", "peer-token"), ("company", None, "sample-mail", "company-token")):
        repo.save_connection(
            scope=scope,
            owner_user_id=user,
            service_id=service,
            issued_hosts=connection_hosts(entry) if service == entry.id else None,
            method="sign-in",
            client_id=provider.client_id,
            connected_by=owner,
            connected_at=now,
            account_label=None,
            scopes_granted=[],
            access_expires_at=None,
            first_choice="with" if scope == "company" else None,
            wrap_for_id=lambda row_id, value=token: (cipher.wrap(f"service-connection:{row_id}:access", "access-" + value), cipher.wrap(f"service-connection:{row_id}:refresh", value)),
        )
    for index, user in enumerate((owner, owner, peer)):
        db.add(
            ServiceSignInRow(
                state_hash=str(index) * 64,
                user_id=user,
                service_id="sample-mail",
                scope="company" if index == 0 else "personal",
                client_id=provider.client_id,
                code_verifier_enc="wrapped",
                return_to="/workspace",
                created_at=now,
                expires_at=now + timedelta(minutes=15),
            )
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("by", ["the command again", "the server"])
@pytest.mark.parametrize("provider_status", [200, 503])
async def test_release_cancels_personal_connections_and_goes_on_where_a_process_ended(account_storage, monkeypatch, provider_status, by):
    """The company's access and a colleague's account survive, and retries cannot revoke them."""
    _, users, sf, *_ = account_storage
    owner = str((await users.create_user(User(email="owner@example.com", password_hash="fixture"))).id)
    peer = str((await users.create_user(User(email="peer@example.com", password_hash="fixture"))).id)
    input_entry = example_entry("sample-mail").model_copy(update={"revocation_endpoint": "https://id.example.com/revoke"})
    with ServiceEndpointStub(input_entry.id, entry=input_entry) as provider:
        provider.revocation_status = provider_status
        route_service_stubs(monkeypatch, provider)
        entry = input_entry.model_copy(update={"revocation_endpoint": provider.endpoint("revoke")})
        env = {"HARTMESH_PROVIDER_KEYS_SECRET": "secret" * 8}
        service = build_service(SimpleNamespace(), environ=env, catalog=ServiceCatalog([entry], (), verification=True))
        # All reads and writes here borrow the existing account transaction.
        command = AccountsCommand(users, tokens=None, schedules=None, connection_service=service)
        async with sf.begin() as db:
            await db.run_sync(seed, owner=owner, peer=peer, cipher=connections_cipher(env), provider=provider, entry=entry)
        await command.run("disable", account_id=owner)
        async with sf() as db:
            assert len((await db.scalars(select(ServiceConnectionRow))).all()) == 4
        assert not provider.bodies("/revoke")

        rollback = delete._remove_connections

        def interrupt(*args):
            rollback(*args)
            raise RuntimeError("release interrupted")

        with monkeypatch.context() as temporary:
            temporary.setattr(delete, "_remove_connections", interrupt)
            with pytest.raises(RuntimeError, match="release interrupted"):
                await command.run("release-seat", account_id=owner)
        async with sf() as db:
            assert len((await db.scalars(select(ServiceConnectionRow))).all()) == 4
            assert len((await db.scalars(select(ServiceSignInRow))).all()) == 3
        assert not provider.calls()

        from app.connections import accounts

        cancel_access = accounts.cancel_access

        async def check_committed(cancellation):
            async with sf() as db:
                remaining = list(await db.scalars(select(ServiceConnectionRow)))
                # What a service is asked to cancel is kept until it was, so that it is not lost with this process.
                assert {(r.scope, r.owner_user_id, r.service_id) for r in remaining} == {("company", None, "sample-mail"), ("personal", peer, "sample-mail"), ("personal", owner, "sample-mail")}
                assert list(await db.scalars(select(ServiceSignInRow.user_id))) == [peer]
            return await cancel_access(cancellation)

        async def ended(_deletion):
            raise asyncio.CancelledError

        with monkeypatch.context() as temporary:
            temporary.setattr(delete.Deletion, "cancel_connections", ended)
            with pytest.raises(asyncio.CancelledError):
                await command.run("release-seat", account_id=owner)
        assert not provider.bodies("/revoke")
        monkeypatch.setattr(accounts, "cancel_access", check_committed)
        if by == "the server":
            mine = SimpleNamespace(account_id=owner, asked_at=time.time())
            server = removal.Removal(SimpleNamespace(state=SimpleNamespace(connection_service=service)), sf)
            assert await server._connections(mine) == 1 and not provider.bodies("/revoke")
            mine.asked_at = 1
            assert await server._connections(mine) == 1
            assert await server._connections(mine) == 0
            assert [parse_qs(body.decode())["token"] for body in provider.bodies("/revoke")] == [["own-token"]]
            async with sf() as db:
                assert set(await db.scalars(select(ServiceConnectionRow.owner_user_id))) == {None, peer}
            return
        result = await command.run("release-seat", account_id=owner)
        assert result["connections"] == {"deleted": 1, "cancelled": int(provider_status == 200)}
        requests = provider.bodies("/revoke")
        assert len(requests) == 1
        assert parse_qs(requests[0].decode())["token"] == ["own-token"]
        again = await command.run("release-seat", account_id=owner)
        assert again["connections"] == {"deleted": 0, "cancelled": 0}
        assert provider.bodies("/revoke") == requests
