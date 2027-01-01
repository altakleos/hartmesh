"""Validate a company key or check an existing account without holding database locks over the network."""

import json
from contextvars import ContextVar
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select

from app.connections.authority import lock_company_administrator
from app.connections.company_choice import end_waiting
from app.connections.store import ConnectionRefusal, unavailable
from app.gateway.persistent_writes import run_drained_write
from deerflow.mcp.account_continuity import bind_exchange
from deerflow.mcp.service_connections import ServiceConnectionUnavailable, first_choice, get_connection_store, probe_connection, probe_service_key
from deerflow.mcp.service_host_binding import connection_hosts
from deerflow.persistence.service_connections.model import ConnectionServiceRow, ServiceConnectionRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.utils.file_io import run_file_io

# The installed adapter can associate local evidence with this probe. Never send this to the service.
key_exchange: ContextVar[str | None] = ContextVar("connection_key_exchange", default=None)


class InvalidConnectionFields(ValueError):
    pass


def _refusal(reason, name):
    if reason in {"no-longer-offered", "removed"}:
        return ConnectionRefusal("no-longer-offered", "This service is not available right now.")
    if reason in {"service-off", "switched-off"}:
        return ConnectionRefusal("service-off", f"{name} is switched off for this company. Ask an administrator to switch it on.")
    if reason in {"service-refused", "refused"}:
        return ConnectionRefusal("service-refused", f"{name} refused the connection.", status=502)
    return ConnectionRefusal("unreachable", f"{name} could not be reached. Try again in a few minutes.", status=502)


def _enabled(service, db, service_id, *, writing=False, switching=None):
    entry = service.catalog.entry(service_id)
    if entry is None:
        existing = db.scalar(select(ServiceConnectionRow.id).where(ServiceConnectionRow.service_id == service_id).limit(1))
        if existing:
            raise _refusal("no-longer-offered", service_id)
        raise ConnectionRefusal("service-unknown", "This service is not on the list of services.", status=404)
    switch = db.get(ConnectionServiceRow, service_id, with_for_update=writing)
    if not switch or not switch.enabled:
        if switching is None or (switch.enabled_at if switch else None) != switching.seen:
            raise _refusal("service-off", entry.name)
        service.refuse_taken_name(service_id)
    return entry


def _key_target(service, db, service_id, *, writing=False, switching=None):
    entry = _enabled(service, db, service_id, writing=writing, switching=switching)
    if entry.kinds.company != "key":
        raise ConnectionRefusal("kind-not-offered", f"{entry.name} cannot be connected this way.", scope="company")
    return entry


def _key_start(service, service_id, switch_on):
    # Writing: an attempt that is to switch the service on holds its row.
    with service.store.transaction(write=switch_on) as db:
        switching = service.switching(db, service_id, switch_on, "company", True)
        return _key_target(service, db, service_id, switching=switching), switching


def _save_key(service, service_id, actor, values, choice, switching, probed, exchange):
    with service.store.transaction(write=True) as db:
        if not lock_company_administrator(db, actor):
            raise ConnectionRefusal("not-administrator", "Only an administrator can do this.", status=403)
        entry = _key_target(service, db, service_id, writing=True, switching=switching)
        if switching is not None:
            service.switch_on_with_connection(db, service_id, actor, switching)
        binding = None
        if probed == entry:
            binding = bind_exchange(service.store, entry, scope="company", owner=None, origin="own", method="key", material=values, exchange=exchange)
        ServiceConnectionRepository(db).save_connection(
            binding=binding,
            issued_hosts=connection_hosts(entry),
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
            first_choice=first_choice(entry),
            choice=choice,
            wrap_for_id=lambda row_id: (service.store.cipher.wrap(f"service-connection:{row_id}:key", json.dumps(values, ensure_ascii=False)), None),
        )
        end_waiting(db, entry)
    return service.service_view(service_id, actor, True)["company"]


async def put_key(service, service_id, actor, values, *, choice=None, switch_on=False):
    """``choice``: what everybody may do with it. Without one, a connection in place keeps its own."""
    if service.reason in {"no-secret", "no-database"}:
        raise unavailable(service.reason)
    entry, switching = await run_file_io(_key_start, service, service_id, switch_on)
    # The probe uses the runtime store. Only its own successful exchange can attest to the key being installed.
    probed = entry if get_connection_store() is service.store else None
    if isinstance(values, dict):
        values = values.copy()
    exchange = uuid4().hex
    token = key_exchange.set(exchange)
    try:
        await probe_service_key(service_id, values, **({} if switching is None else {"while_off": True}))
    except ValueError:
        raise InvalidConnectionFields("Invalid connection fields.") from None
    except ServiceConnectionUnavailable as exc:
        raise _refusal(exc.reason, entry.name) from None
    finally:
        key_exchange.reset(token)
    return await run_drained_write("save checked company key", _save_key, (ConnectionRefusal,), service, service_id, actor, values, choice, switching, probed, exchange)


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
        result = await probe_connection(row_id, verification=service.verification)
    except ServiceConnectionUnavailable as exc:
        if exc.reason == "removed":
            raise ConnectionRefusal("not-connected", "There is no such connection.", status=404) from None
        raise _refusal(exc.reason, name) from None
    if not service.verification:
        result = {key: value for key, value in result.items() if key != "tool_names"}
    return result
