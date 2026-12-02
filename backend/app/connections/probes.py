"""Validate a company key or check an existing account without holding database locks over the network."""

import json
from datetime import UTC, datetime

from sqlalchemy import select

from app.connections.store import ConnectionRefusal, unavailable
from app.gateway.persistent_writes import run_drained_write
from deerflow.persistence.service_connections.model import ConnectionServiceRow, ServiceConnectionRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.utils.file_io import run_file_io


class InvalidConnectionFields(ValueError):
    pass


def _refusal(reason, name):
    if reason in {"no-longer-offered", "removed"}:
        return ConnectionRefusal("no-longer-offered", f"{name} is no longer offered. You can only disconnect it.")
    if reason in {"service-off", "switched-off"}:
        return ConnectionRefusal("service-off", f"{name} is switched off for this company. Ask an administrator to switch it on.")
    if reason in {"service-refused", "refused"}:
        return ConnectionRefusal("service-refused", f"{name} refused the connection.", status=502)
    return ConnectionRefusal("unreachable", f"{name} could not be reached. Try again in a few minutes.", status=502)


def _enabled(service, db, service_id, *, writing=False):
    entry = service.catalog.entry(service_id)
    if entry is None:
        existing = db.scalar(select(ServiceConnectionRow.id).where(ServiceConnectionRow.service_id == service_id).limit(1))
        if existing:
            raise _refusal("no-longer-offered", service_id)
        raise ConnectionRefusal("service-unknown", "This service is not on the list of services.", status=404)
    switch = db.get(ConnectionServiceRow, service_id, with_for_update=writing)
    if not switch or not switch.enabled:
        raise _refusal("service-off", entry.name)
    return entry


def _key_target(service, db, service_id, *, writing=False):
    entry = _enabled(service, db, service_id, writing=writing)
    if entry.kinds.company != "key":
        raise ConnectionRefusal("kind-not-offered", f"{entry.name} cannot be connected this way.", scope="company")
    return entry


def _key_name(service, service_id):
    with service.store.transaction() as db:
        return _key_target(service, db, service_id).name


async def probe_key(service_id, values):
    from deerflow.mcp.service_connections import probe_service_key

    return await probe_service_key(service_id, values)


async def probe_saved(row_id, *, verification):
    from deerflow.mcp.service_connections import probe_connection

    return await probe_connection(row_id, verification=verification)


def _save_key(service, service_id, actor, values):
    with service.store.transaction(write=True) as db:
        _key_target(service, db, service_id, writing=True)
        ServiceConnectionRepository(db).save_connection(
            service_id=service_id,
            scope="company",
            owner_user_id=None,
            method="key",
            client_id=None,
            connected_by=actor,
            connected_at=datetime.now(UTC),
            account_label=None,
            scopes_granted=[],
            access_expires_at=None,
            wrap_for_id=lambda row_id: (service.store.cipher.wrap(f"service-connection:{row_id}:key", json.dumps(values, ensure_ascii=False)), None),
        )
    return service.service_view(service_id, actor, True)["company"]


async def put_key(service, service_id, actor, values):
    if service.reason in {"no-secret", "no-database"}:
        raise unavailable(service.reason)
    name = await run_file_io(_key_name, service, service_id)
    try:
        await probe_key(service_id, values)
    except ValueError:
        raise InvalidConnectionFields("Invalid connection fields.") from None
    except Exception as exc:
        from deerflow.mcp.service_connections import ServiceConnectionUnavailable

        if isinstance(exc, ServiceConnectionUnavailable):
            raise _refusal(exc.reason, name) from None
        raise
    return await run_drained_write("save checked company key", _save_key, (ConnectionRefusal,), service, service_id, actor, values)


def _check_target(service, service_id, scope, owner):
    with service.store.transaction() as db:
        row_id = db.scalar(select(ServiceConnectionRow.id).where(ServiceConnectionRow.service_id == service_id, ServiceConnectionRow.scope == scope, ServiceConnectionRow.owner_user_id == (owner if scope == "personal" else None)))
        if row_id is None:
            raise ConnectionRefusal("not-connected", "There is no such connection.", status=404)
        return row_id, _enabled(service, db, service_id).name


async def check(service, service_id, scope, owner):
    if service.reason in {"no-secret", "no-database"}:
        raise unavailable(service.reason)
    row_id, name = await run_file_io(_check_target, service, service_id, scope, owner)
    try:
        result = await probe_saved(row_id, verification=service.verification)
    except Exception as exc:
        from deerflow.mcp.service_connections import ServiceConnectionUnavailable

        if isinstance(exc, ServiceConnectionUnavailable):
            if exc.reason == "removed":
                raise ConnectionRefusal("not-connected", "There is no such connection.", status=404) from None
            raise _refusal(exc.reason, name) from None
        raise
    if not service.verification:
        result = {key: value for key, value in result.items() if key != "tool_names"}
    return result
