"""A reader's scoped connections list and the removal of a connected account."""

import asyncio
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import func, select

from app.connections.sign_in import Client, post_service
from app.connections.store import ConnectionRefusal, unavailable
from deerflow.agent_instances.connections import catalogue_binding
from deerflow.config.extensions_config import ExtensionsConfig, atomic_write_extensions_config, extensions_config_file_lock, extensions_config_write_lock, read_raw_extensions_config, validate_raw_extensions_config
from deerflow.mcp.service_catalog import ServiceEntry
from deerflow.mcp.service_host_binding import client_hosts, connection_hosts, destination_allowed, hosts_changed
from deerflow.persistence.service_connections.model import ServiceConnectionRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.utils.file_io import await_drained


def read_connections(service, user, administrator, *, returned=False):
    result = {"sign_in": service.reason is None, "reason": service.reason, "administrator": administrator, "return_address": service.return_address if administrator else None, "returned": None, "services": []}
    result["categories"] = [category.model_dump() for category in service.catalog.categories]
    if administrator:
        result["catalogue"] = service.catalog.catalogue_state
    if service.store.sessions is None:
        result["categories"] = []
        return result
    if returned:
        with service.store.transaction(write=True) as session:
            outcome = ServiceConnectionRepository(session).take_outcome(user, datetime.now(UTC))
            if outcome is not None and not administrator:
                outcome["detail"] = None
            result["returned"] = outcome
    no_secret = service.reason == "no-secret"
    snapshot = service._snapshot(user, company=administrator or not no_secret, administrator=administrator)
    ids = set(snapshot.by_service)
    counts = None
    if administrator and not no_secret:
        # An obsolete service can still have personal rows. Reveal its name and their number only.
        with service.store.transaction() as session:
            counts = dict(session.execute(select(ServiceConnectionRow.service_id, func.count()).group_by(ServiceConnectionRow.service_id)).tuples().all())
        ids.update(counts)
    if not no_secret:
        ids.update(entry.id for entry in service.catalog.entries())
    for identifier in ids:
        if service.catalog.entry(identifier) is None and identifier in service._valid:
            continue  # Unverified entries are available only in verification mode.
        view = service._view(identifier, user, administrator, snapshot)
        if counts is not None:
            view["connection_count"] = counts.get(identifier, 0)
        if administrator or view["personal"] or (not no_secret and (view["company"] or (view["status"] == "on" and view["offered"]["personal"] == "sign-in"))):
            result["services"].append(view)
    result["services"].sort(key=lambda view: (view["name"], view["service_id"]))
    return result


@dataclass(frozen=True)
class Cancellation:
    entry: ServiceEntry
    client: Client
    token: str = field(repr=False)
    hint: str


def cancellation_for(service, row, session):
    entry = service.catalog.entry(row.service_id, row.client_origin)
    if row.method != "sign-in" or service.reason == "no-secret" or not service.store.cipher or not entry or not entry.revocation_endpoint:
        return None
    if hosts_changed(row.issued_hosts, connection_hosts(entry)) or not destination_allowed(row.issued_hosts, entry.revocation_endpoint):
        return None
    client = Client(row.client_id)
    if entry.client == "provided":
        # Only read: the caller holds the connection already, and a client is locked before it.
        registration = service.store.registration(session, entry.client_key, row.client_origin)
        if not registration or registration.client_id != client.client_id:
            return None
        if hosts_changed(registration.hosts, client_hosts(entry)) or not destination_allowed(registration.hosts, entry.revocation_endpoint):
            return None
        if registration.secret is None:
            return None
        client = Client(row.client_id, registration.secret)
    tokens = service.store.open_connection_secrets(row, session=session)
    if tokens is None:
        return None
    access, refresh = tokens
    return Cancellation(entry, client, refresh or access, "refresh_token" if refresh else "access_token")


async def cancel_access(cancellation):
    if cancellation is None:
        return None
    form = {"token": cancellation.token, "token_type_hint": cancellation.hint, **cancellation.client.fields()}
    try:
        status, _ = await post_service(cancellation.entry, cancellation.entry.revocation_endpoint, form=form)
    except ConnectionRefusal:
        return False
    return status == 200


def _remove_grants(path, row_id):
    raw = read_raw_extensions_config(path)
    key = catalogue_binding(row_id)
    changed = False
    for grants in raw.get("agentConnections", {}).get("agents", {}).values():
        if isinstance(grants, dict) and key in grants:
            del grants[key]
            changed = True
    if changed:
        validate_raw_extensions_config(raw)
        atomic_write_extensions_config(path, raw)


def _remove(service, service_id, scope, user, administrator):
    if service.store.sessions is None:
        raise unavailable("no-database")
    if scope == "company" and not administrator:
        raise ConnectionRefusal("not-administrator", "Only an administrator can do this.", status=403)
    path = ExtensionsConfig.resolve_config_path() if scope == "company" else None
    lock = extensions_config_write_lock if path else nullcontext()
    with lock, extensions_config_file_lock(path) if path else nullcontext(), service.store.transaction(write=True) as session:
        row = session.scalar(
            select(ServiceConnectionRow).where(ServiceConnectionRow.service_id == service_id, ServiceConnectionRow.scope == scope, ServiceConnectionRow.owner_user_id == (user if scope == "personal" else None)).with_for_update()
        )
        if row is None:
            raise ConnectionRefusal("not-connected", "There is no such connection.", status=404)
        revoke = cancellation_for(service, row, session)
        session.delete(row)
        session.flush()
        # A failed file write rolls back the database delete. The file write is
        # atomic and readers take the same locks as other changes to synth grants.
        if path:
            _remove_grants(path, row.id)
    return revoke


async def disconnect(service, service_id, *, scope, user, administrator):
    async def remove_and_cancel():
        cancellation = await asyncio.to_thread(_remove, service, service_id, scope, user, administrator)
        return await cancel_access(cancellation)

    return await await_drained(remove_and_cancel())
