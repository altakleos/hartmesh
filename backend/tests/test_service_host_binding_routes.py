"""Verify credential host bindings across catalogue restarts with offline endpoints."""

import json
import logging
import shutil
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select
from test_service_pack import edit
from test_service_pack_routes import build
from test_service_pack_routes import fresh_snapshot as fresh_snapshot
from test_service_pack_routes import pack as pack
from test_service_pack_routes import sessions as sessions

from app.connections import cli, probes, sign_in
from app.connections.accounts import disconnect
from app.connections.store import ConnectionRefusal
from deerflow.mcp import service_connections as runtime
from deerflow.mcp import service_credentials
from deerflow.mcp.service_catalog import reset_configured_service_catalog
from deerflow.mcp.service_host_binding import client_hosts, connection_hosts
from deerflow.persistence.service_connections.model import ConnectionClientRow, ServiceConnectionRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.persistence.user.access import DisabledIdentityRow, RoleLimitRow
from deerflow.persistence.user.model import UserRow

MAIL = "sample-mail"
PAY = "sample-pay"
ACTOR = "administrator"
CLIENT = "example-client"
SECRET = "offline-test-client-secret"


@pytest.fixture
def fake_provider(sessions, monkeypatch):
    with sessions.begin() as db:
        for table in (UserRow, DisabledIdentityRow, RoleLimitRow):
            table.__table__.create(db.connection())
        db.add(UserRow(id=ACTOR, email="administrator@example.com", system_role="admin"))
    previous = runtime.get_connection_store()
    exchange = AsyncMock(return_value=(200, {"access_token": "test-access", "refresh_token": "test-renewal", "token_type": "bearer"}))
    renewal = AsyncMock(return_value=(200, {"access_token": "refreshed-access", "token_type": "bearer", "expires_in": 3600}))
    monkeypatch.setattr(sign_in, "post_service_json", exchange)
    monkeypatch.setattr(service_credentials, "post_service_json", renewal)
    monkeypatch.setattr(probes, "probe_service_key", AsyncMock())
    yield exchange, renewal
    runtime.set_connection_store(previous)


async def pending_sign_in(service, identifier=MAIL):
    address = await sign_in.start(service, identifier, scope="company", user=ACTOR, administrator=True, return_to="/workspace/chats/new", product="Example Assistant")
    return {"state": parse_qs(urlsplit(address).query)["state"][0], "code": "offline-code"}


def install(sessions, path):
    reset_configured_service_catalog()
    service = build(sessions, path)
    service.startup()
    runtime.set_connection_store(service.store)
    return service


def connection(sessions, identifier):
    with sessions() as db:
        return db.scalar(select(ServiceConnectionRow).where(ServiceConnectionRow.service_id == identifier))


@pytest.mark.asyncio
async def test_oauth_binding_blocks_new_destination_and_a_restored_catalogue_works_again(pack, sessions, fake_provider, tmp_path, monkeypatch, caplog, capsys):
    exchange, renewal = fake_provider
    original = install(sessions, pack)
    entry = original.catalog.entry(MAIL)
    original.set_enabled(MAIL, True, ACTOR)
    original.set_client(entry.client_key, CLIENT, SECRET, ACTOR)
    with sessions() as db:
        assert db.get(ConnectionClientRow, entry.client_key).issued_hosts == client_hosts(entry)
    await sign_in.callback(original, user=ACTOR, administrator=True, parameters=await pending_sign_in(original))
    assert connection(sessions, MAIL).issued_hosts == connection_hosts(entry)
    assert exchange.await_args.args == (entry.token_endpoint,)
    callback_in_flight = await pending_sign_in(original)
    saved = connection(sessions, MAIL)
    with sessions.begin() as db:
        db.get(ServiceConnectionRow, saved.id).access_expires_at = 0

    candidate = shutil.copytree(pack, tmp_path / "changed")
    for identifier in (MAIL, "sample-calendar"):
        edit(candidate, f"connections/services/{identifier}.json", ("token_endpoint",), "https://renewal.example.com/token")
    with caplog.at_level(logging.INFO):
        changed = install(sessions, candidate)
    current = changed.catalog.entry(MAIL)
    view = changed.service_view(MAIL, ACTOR, True)
    assert view["company"]["state"] == "needs-reconnect"
    assert view["company"]["state_reason"] == "service-moved"
    assert view["company"]["can_cancel_at_service"] is False
    assert view["setup"]["state"] == "service-moved"
    assert view["status"] == "being-set-up"
    assert any(f"{MAIL}: 1 connection and its client were made for a host" in line for line in caplog.messages)
    assert connection(sessions, MAIL).state_reason is None
    with pytest.raises(ConnectionRefusal) as rejected:
        changed.set_client(current.client_key, CLIENT, None, ACTOR)
    assert rejected.value.reason == "setup-needed"

    definition = runtime.stored_definitions()[MAIL]
    assert not definition.enabled
    for tool in (None, current.tools.company[0]):
        send = AsyncMock()
        with pytest.raises(runtime.ConnectionNeedsReconnect) as blocked:
            await service_credentials.authorized_operation(definition, send, user_id=ACTOR, tool=tool)
        assert blocked.value.reason == "needs-reconnect"
        send.assert_not_awaited()
    await sign_in.callback(changed, user=ACTOR, administrator=True, parameters=callback_in_flight)
    assert exchange.await_count == 1
    renewal.assert_not_awaited()

    monkeypatch.setattr(cli, "_OPERATOR_DIRECTORY", tmp_path)
    monkeypatch.setattr(cli, "_load_service", lambda: original)
    assert cli.main(["pack", "--candidate", str(candidate)]) == 0
    report = json.loads(capsys.readouterr().out)["pack"]
    assert report["verdict"] == "attention"
    assert {"service_id": MAIL, "connections": 1, "client": True} in report["moved"]
    assert original.pack()["moved"] == []

    restored = install(sessions, pack)
    assert restored.service_view(MAIL, ACTOR, True)["company"]["state"] == "connected"
    assert restored.service_view(MAIL, ACTOR, True)["setup"]["state"] == "ready"
    await service_credentials.authorized_operation(runtime.stored_definitions()[MAIL], AsyncMock())
    assert renewal.await_args.args == (entry.token_endpoint,)

    changed = install(sessions, candidate)
    changed.set_client(current.client_key, CLIENT, SECRET, ACTOR)
    with sessions() as db:
        assert db.get(ConnectionClientRow, current.client_key).issued_hosts == client_hosts(current)
    await sign_in.callback(changed, user=ACTOR, administrator=True, parameters=await pending_sign_in(changed))
    assert exchange.await_args.args == (current.token_endpoint,)
    assert connection(sessions, MAIL).issued_hosts == connection_hosts(current)
    assert changed.service_view(MAIL, ACTOR, True)["company"]["state"] == "connected"

    # This credential belongs to the newer snapshot. Removing it on the
    # original snapshot is local because its recorded destinations differ.
    restored = install(sessions, pack)
    assert restored.service_view(MAIL, ACTOR, True)["company"]["state_reason"] == "service-moved"
    before = exchange.await_count
    assert await disconnect(restored, MAIL, user=ACTOR, administrator=True, scope="company") is None
    assert exchange.await_count == before
    assert connection(sessions, MAIL) is None


@pytest.mark.asyncio
async def test_key_binding_preserves_path_changes_and_refuses_a_different_host(pack, sessions, fake_provider, tmp_path):
    original = install(sessions, pack)
    original.set_enabled(PAY, True, ACTOR)
    entry = original.catalog.entry(PAY)
    values = dict.fromkeys((field.name for field in entry.key_fields), "offline-value")
    await probes.put_key(original, PAY, ACTOR, values)
    assert connection(sessions, PAY).issued_hosts == connection_hosts(entry)

    candidate = shutil.copytree(pack, tmp_path / "changed")
    edit(candidate, f"connections/services/{PAY}.json", ("mcp_url",), entry.mcp_url.rstrip("/") + "/v2")
    same_host = install(sessions, candidate)
    assert same_host.service_view(PAY, ACTOR, True)["company"]["state"] == "connected"
    operation = AsyncMock()
    await service_credentials.authorized_operation(runtime.stored_definitions()[PAY], operation)
    operation.assert_awaited_once()

    moved_pack = shutil.copytree(candidate, tmp_path / "other-host")
    edit(moved_pack, f"connections/services/{PAY}.json", ("mcp_url",), "https://pay-new.example.com/mcp")
    moved = install(sessions, moved_pack)
    assert moved.service_view(PAY, ACTOR, True)["company"]["state_reason"] == "service-moved"
    operation.reset_mock()
    with pytest.raises(runtime.ConnectionNeedsReconnect):
        await service_credentials.authorized_operation(runtime.stored_definitions()[PAY], operation)
    operation.assert_not_awaited()

    restored = install(sessions, pack)
    assert restored.service_view(PAY, ACTOR, True)["company"]["state"] == "connected"
    await service_credentials.authorized_operation(runtime.stored_definitions()[PAY], operation)
    operation.assert_awaited_once()

    moved = install(sessions, moved_pack)
    await probes.put_key(moved, PAY, ACTOR, values)
    assert connection(sessions, PAY).issued_hosts == connection_hosts(moved.catalog.entry(PAY))
    assert moved.service_view(PAY, ACTOR, True)["company"]["state"] == "connected"
    operation.reset_mock()
    await service_credentials.authorized_operation(runtime.stored_definitions()[PAY], operation)
    operation.assert_awaited_once()


@pytest.mark.asyncio
async def test_registered_clients_remain_unbound_and_register_again_after_a_move(pack, sessions, fake_provider, tmp_path):
    identifier = "sample-notes"
    exchange, _ = fake_provider
    registration_ids = iter(("original-registration", "new-registration"))

    def reply(url, *, form=None, document=None, **options):
        if document is not None:
            return 201, {"client_id": next(registration_ids)}
        assert "client_secret" not in form
        return 200, {"access_token": "offline-access", "token_type": "bearer"}

    exchange.side_effect = reply
    original = install(sessions, pack)
    entry = original.catalog.entry(identifier)
    original.set_enabled(identifier, True, ACTOR)
    await sign_in.callback(original, user=ACTOR, administrator=True, parameters=await pending_sign_in(original, identifier))
    assert connection(sessions, identifier).client_id == "original-registration"
    with sessions() as db:
        client = db.get(ConnectionClientRow, entry.client_key)
        assert client.client_secret_enc is None and client.issued_hosts is None

    candidate = shutil.copytree(pack, tmp_path / "changed")
    edit(candidate, f"connections/services/{identifier}.json", ("token_endpoint",), "https://notes-new.example.com/token")
    changed = install(sessions, candidate)
    assert changed.service_view(identifier, ACTOR, True)["company"]["state_reason"] == "service-moved"
    await sign_in.callback(changed, user=ACTOR, administrator=True, parameters=await pending_sign_in(changed, identifier))
    assert connection(sessions, identifier).client_id == "new-registration"
    assert changed.service_view(identifier, ACTOR, True)["company"]["state"] == "connected"
    assert [call.args[0] for call in exchange.await_args_list if call.kwargs["document"] is not None] == [
        entry.registration_endpoint,
        changed.catalog.entry(identifier).registration_endpoint,
    ]
    with sessions() as db:
        client = db.get(ConnectionClientRow, entry.client_key)
        assert client.client_secret_enc is None and client.issued_hosts is None


def test_startup_stamps_legacy_credentials_only_for_known_entries(pack, sessions, caplog):
    service = build(sessions, pack)
    entry = service.catalog.entry(MAIL)
    service.set_client(entry.client_key, CLIENT, SECRET, ACTOR)
    with sessions.begin() as db:
        db.get(ConnectionClientRow, entry.client_key).issued_hosts = None
        for identifier in (MAIL, "sample-retired"):
            ServiceConnectionRepository(db).save_connection(
                service_id=identifier,
                scope="company",
                owner_user_id=None,
                method="sign-in",
                client_id=CLIENT,
                connected_by=ACTOR,
                connected_at=datetime.now(UTC),
                account_label=None,
                scopes_granted=[],
                access_expires_at=None,
                first_choice="with",
                wrap_for_id=lambda row_id: (service.store.cipher.wrap(f"service-connection:{row_id}:access", "offline-access"), None),
            )
    with caplog.at_level(logging.INFO):
        service.startup()
        service.startup()
    assert caplog.messages.count("connections: bound 1 connection and 1 client to their services' hosts") == 1
    assert connection(sessions, MAIL).issued_hosts == connection_hosts(entry)
    assert connection(sessions, "sample-retired").issued_hosts is None
    with sessions() as db:
        assert db.get(ConnectionClientRow, entry.client_key).issued_hosts == client_hosts(entry)
