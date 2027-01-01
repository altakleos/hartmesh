"""Use scoped credentials with database-fenced refreshes. No network call holds a transaction."""

from __future__ import annotations

import asyncio
import html
import json
import logging
import threading
import time
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select, update

from deerflow.agent_instances.contract import AgentConflict
from deerflow.mcp.account_continuity import bind_exchange
from deerflow.mcp.call_checkpoint import require_permission
from deerflow.mcp.headers import illegal_header_value_reason
from deerflow.mcp.service_connections import (
    ConnectionNeedsReconnect,
    ServiceConnectionUnavailable,
    account_active,
    app_unavailable,
    app_unusable,
    choice_problem,
    credentials_unreadable,
    http_status_of,
    key_headers,
    strictest,
    whom_to_ask,
)
from deerflow.mcp.service_host_binding import client_hosts, connection_hosts, destination_allowed, hosts_changed
from deerflow.mcp.service_http import SIGN_IN_ANSWER_BYTES, ServiceTransportError, access_expiry, post_service_json
from deerflow.mcp.service_questions import catalogue_account
from deerflow.persistence.channel_leases.sql import db_now
from deerflow.persistence.service_connections.model import WITH, ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.persistence.user.access import holds_admin_role
from deerflow.persistence.user.model import UserRow
from deerflow.utils.file_io import await_drained

logger = logging.getLogger("deerflow.mcp.service_connections")

REFRESH_SECONDS = 10
LEASE_POLL_SECONDS = 0.2
LEASE_WAIT_SECONDS = 12
LEASE_RENEW_SECONDS = 5


@dataclass(frozen=True, repr=False)
class Access:
    id: str
    version: int
    method: str
    access: str
    refresh: str | None
    expiry: float | None
    entry: object
    client_id: str | None
    state: str
    scope: str
    live_lease: bool
    issued_hosts: tuple[str, ...]
    connected_at: datetime
    client_origin: str
    owner_user_id: str | None
    credential_sign_in: str | None = None

    def headers(self):
        if self.method == "key":
            try:
                return key_headers(self.entry, json.loads(self.access))
            except (TypeError, ValueError):
                raise ServiceConnectionUnavailable("bad-token-format") from None
        if illegal_header_value_reason(self.access):
            raise ServiceConnectionUnavailable("bad-token-format")
        return {"Authorization": "Bearer " + self.access}


# In a synth: who wrote to it, or "" where it works alone. What is said there may be read by others too.
synth_reader: ContextVar[str | None] = ContextVar("connection_synth_reader", default=None)
# The synth that uses the connection now. It never gets into a definition: synths with the same limit share one.
calling_synth: ContextVar[str | None] = ContextVar("connection_calling_synth", default=None)
# Internal proof of the installation selected for this operation's headers.
_selected_sign_in: ContextVar[str | None] = ContextVar("selected_sign_in", default=None)


def _administrator(db, row, user_id):
    """Whether who reads the answer is one. ``user_id``: who asks, for a connection of the company."""
    reader = synth_reader.get()
    person = row.owner_user_id or (user_id if reader is None else reader)
    return holds_admin_role(db, db.get(UserRow, person) if person else None)


def _next_sign_in(store, db, row, entry):
    """What keeps a new sign-in from working now: whether the provider's app is not open, and whether the company has to set up its own first."""
    client = None
    stopped = False
    if entry.client == "provided":
        # Signing in again uses the app in use now, whichever this connection was made with.
        origin = store.app_for_sign_in(db, store.catalog.entry(row.service_id, "own"), db.get(ConnectionClientRow, entry.client_key))
        entry = store.catalog.entry(row.service_id, origin)
        client = store.registration(db, entry.client_key, origin)
        stopped = origin != "own" and store.provider_app_state(db, entry) != "open"
    needs_setup = entry.client == "provided" and (not client or client.refused or client.secret is None or hosts_changed(client.hosts, client_hosts(entry)) or getattr(store, "return_address", client.redirect_uri) != client.redirect_uri)
    return stopped, needs_setup


def _needs(store, db, definition, row, entry, reason=None, user_id=None):
    administrator = _administrator(db, row, user_id)
    stopped, needs_setup = _next_sign_in(store, db, row, entry)
    ask = whom_to_ask(store, administrator) if stopped else None
    return ConnectionNeedsReconnect(definition, reason or row.state_reason, administrator=administrator, setup_needed=needs_setup, ask=ask)


def _private(store, db, row, service, user_id, *, shared_synth=False):
    """Why nothing uses this private account, and what the person can do now.

    Its name goes to its owner, and the company's to administrators, but not
    where others read it. It comes from outside and stands in a prompt.
    """
    mine, administrator = row.scope == "personal", _administrator(db, row, user_id)
    named = not shared_synth if mine else administrator and synth_reader.get() is None
    account = html.escape(row.account_label, quote=False) if named and row.account_label else "This"
    vendor = store.catalog.client_display(service.client_key).vendor or service.name
    if not mine and not administrator:
        remedy = " Ask an administrator."
    elif any(_next_sign_in(store, db, row, service)):
        remedy = ""
    else:
        remedy = f" {'You can connect your' if mine else 'Connect a'} work account in Settings > Connections."
    return f"{account} is a private {vendor} account, and your company allows only work accounts.{remedy}"


def _owners_choice(row):
    """What the owner of the synth that calls leaves of the company's connection, as saved now. Nobody else calls with less."""
    from deerflow.agent_instances.connections import given_choice

    if not (synth := calling_synth.get()):
        return WITH
    try:
        return given_choice(synth, row.id)
    except AgentConflict as exc:
        raise ServiceConnectionUnavailable(exc.reason) from None


def _credential_session(store, connection):
    if connection is None:
        return store.transaction(write=True)
    if store.sessions is None or store.sessions.kw.get("bind") is not connection.engine or not connection.in_transaction():
        raise ServiceConnectionUnavailable("removed")
    # The controlled review already owns the writer and row locks.
    return store.sessions(bind=connection, join_transaction_mode="rollback_only")


def _read(definition, tool, user_id, *, check=False, connection=None):
    data = definition.service_connection
    store = definition.store_for_use()
    with _credential_session(store, connection) as db:
        row = db.get(ServiceConnectionRow, data["connection_id"], with_for_update=True)
        if row is None or (row.service_id, row.scope, row.owner_user_id) != (data["service_id"], data["scope"], data["owner_user_id"]):
            raise ServiceConnectionUnavailable("removed")
        shared_synth, choice = definition._shared_synth, definition._choice
        if row.scope == "company":
            # The definition holds the synth's limit in case the synth itself is ever not known here.
            choice = strictest(row.choice, choice, _owners_choice(row) if tool is not None else WITH)
        elif definition._synth_id:
            from deerflow.mcp.service_connections import check_synth_grant

            sharing, choice = check_synth_grant(db, row, definition._synth_id, user_id if tool is not None else row.owner_user_id)
            shared_synth = sharing == "shared"
        elif row.owner_user_id and tool is not None and user_id != row.owner_user_id:
            raise ServiceConnectionUnavailable("not-owner")
        service = store.catalog.entry(row.service_id, "own")
        if service is None or service.mcp_url != definition.url or getattr(service.kinds, row.scope) != row.method:
            raise ServiceConnectionUnavailable("no-longer-offered")
        switch = db.get(ConnectionServiceRow, row.service_id)
        if not store.cipher or not switch or not switch.enabled:
            raise ServiceConnectionUnavailable("switched-off")
        if not account_active(db, row.owner_user_id):
            raise ServiceConnectionUnavailable("account-off")
        if problem := choice_problem(choice, service):
            raise ServiceConnectionUnavailable(problem, service=service.name)
        if reason := app_unusable(store, db, row, service):
            if reason == "needs-reconnect":
                raise _needs(store, db, definition, row, service, "client-replaced", user_id)
            if reason == "private-not-allowed":
                why = _private(store, db, row, service, user_id, shared_synth=shared_synth)
                raise ServiceConnectionUnavailable(reason, guidance=f"{service.name} was not used: {why} The connection is kept, and works again when an administrator allows private accounts.")
            ask = whom_to_ask(store, _administrator(db, row, user_id))
            raise app_unavailable(row, service.name, ask) if reason == "app-unavailable" else ServiceConnectionUnavailable(reason)
        entry = store.catalog.with_origin(service, row.client_origin)
        if tool is not None:
            # The definition may be from before the choice, so its limit is not trusted here.
            require_permission(entry, tool, row.scope, shared_synth, choice)
        secrets = store.open_connection_secrets(row, session=db)
        if credentials_unreadable(store, db, row, entry, row_open=secrets is not None):
            raise _needs(store, db, definition, row, entry, "secret-unreadable", user_id)
        if hosts_changed(row.issued_hosts, connection_hosts(entry)) or not destination_allowed(row.issued_hosts, definition.url):
            raise _needs(store, db, definition, row, entry, "service-moved", user_id)
        # The service may still accept access whose app is gone. A check renews it with the app in place, or leaves it ended.
        ended = row.state_reason == "client-replaced" and secrets[1] is None
        if row.state != "connected" and (ended or not check):
            raise _needs(store, db, definition, row, entry, user_id=user_id)
        db.refresh(row)
        live_lease = bool(row.refresh_lease_owner and row.refresh_lease_until and row.refresh_lease_until >= db.scalar(select(db_now(db.get_bind().dialect.name))))
        return Access(
            row.id,
            row.version,
            row.method,
            secrets[0],
            secrets[1],
            row.access_expires_at,
            entry,
            row.client_id,
            row.state,
            row.scope,
            live_lease,
            tuple(row.issued_hosts),
            row.connected_at,
            row.client_origin,
            row.owner_user_id,
            row.credential_sign_in if row.credential_version == row.version else None,
        )


def _repository(store, operation, *args, **kwargs):
    with store.transaction(write=True) as db:
        return operation(ServiceConnectionRepository(db), *args, **kwargs)


def _reject(store, access, reason, lease=None, *, refused_client=False):
    """Reconnect/delete invalidates both the version and the token-holder's authority."""
    now = datetime.now(UTC)
    refused_client = refused_client and access.client_origin == "own"
    with store.transaction(write=True) as db:
        if refused_client:
            # The client before the connection, as a finishing sign-in locks them.
            db.get(ConnectionClientRow, access.entry.client_key, with_for_update=True)
        row = ServiceConnectionRow.__table__
        predicate = (row.c.id == access.id, row.c.version == access.version)
        if lease:
            predicate += (row.c.refresh_lease_owner == lease,)
        changed = db.execute(update(row).where(*predicate).values(state="needs-reconnect", state_reason=reason, state_since=now, last_error_at=now, version=row.c.version + 1, refresh_lease_owner=None, refresh_lease_until=None)).rowcount
        if changed and refused_client:
            ServiceConnectionRepository(db).mark_client_refused(access.entry.client_key, access.client_id, now)
    if changed:
        logger.info("connections: %s %s needs reconnecting (%s)", access.entry.id, access.scope, reason)
    return bool(changed)


_told: set[str] = set()
_refused_at: set[str] = set()
_told_lock = threading.Lock()


def tell_operator(fault, present, begins, over, *, level=logging.ERROR):
    """One line when a fault begins and one when it is over, however often this process meets it."""
    with _told_lock:
        if present == (fault in _told):
            return
        (_told.add if present else _told.discard)(fault)
    logger.log(level if present else logging.INFO, begins if present else over)


def installation_refused(address, status, body, *, accepted=False):
    """Whether the sign-in service does not know this installation. ``accepted``: it has just shown that it does.

    One ``address`` of the service may refuse what another accepts. It is over when none refuses.
    """
    refused = body.get("error") == "invalid_client" or (status == 401 and body.get("error") != "invalid_grant")
    if refused or accepted:
        with _told_lock:
            (_refused_at.add if refused else _refused_at.discard)(address)
        tell_operator(
            "installation",
            bool(_refused_at),
            "connections: the sign-in service does not accept this installation's ID and secret; check HARTMESH_SIGN_IN_SERVICE_ID and HARTMESH_SIGN_IN_SERVICE_SECRET",
            "connections: the sign-in service accepts this installation's ID and secret again",
        )
    return refused


def sign_in_service_refuses(status, body):
    """Whether the provider's sign-in service refuses this person's access or code, so that signing in again helps.

    Every other fault passes by itself or is the operator's, who reads here
    that a setting is wrong. Nobody's connection changes for it.
    """
    refuses = status in (400, 401) and body.get("error") == "invalid_grant"
    installation_refused("token", status, body, accepted=refuses or 200 <= status < 300)
    return refuses


def _not_renewed(access):
    """No fault of the person's access: the connection stays as it is."""
    return ServiceConnectionUnavailable("unreachable" if access.client_origin == "own" else "sign-in-unreachable", service=access.entry.name)


def _refresh_form(store, access):
    if not destination_allowed(access.issued_hosts, access.entry.token_endpoint):
        raise ServiceConnectionUnavailable("service-moved")
    form = {"grant_type": "refresh_token", "refresh_token": access.refresh, "client_id": access.client_id}
    if access.entry.resource:
        form["resource"] = access.entry.resource
    if access.entry.token_endpoint_auth_method == "client_secret_post":
        with store.transaction(write=True) as db:
            client = store.registration(db, access.entry.client_key, access.client_origin, for_use=True)
            if access.client_origin != "own":
                # The settings hold now. Without them the connection is kept: signing in again would not help.
                if client is None:
                    raise _not_renewed(access)
                form["client_id"] = client.client_id
            elif client is None or client.client_id != access.client_id:
                return None
            if hosts_changed(client.hosts, client_hosts(access.entry)) or not destination_allowed(client.hosts, access.entry.token_endpoint):
                raise ServiceConnectionUnavailable("service-moved")
            if client.secret is None:
                raise ServiceConnectionUnavailable("unreachable")
            form["client_secret"] = client.secret
    return form


def _finish(store, access, lease_owner, body):
    value = body.get("access_token")
    if not isinstance(value, str) or not value or illegal_header_value_reason(value) or str(body.get("token_type", "")).lower() != "bearer":
        raise _not_renewed(access)
    refresh = body.get("refresh_token", access.refresh)
    if not isinstance(refresh, str) or not refresh:
        raise _not_renewed(access)
    expires = access_expiry(time.time(), body.get("expires_in"))
    return _repository(
        store,
        ServiceConnectionRepository.finish_refresh,
        access.id,
        lease_owner,
        binding=bind_exchange(store, access.entry, scope=access.scope, owner=access.owner_user_id, origin=access.client_origin, method=access.method, material=body, exchange=lease_owner, renewing=True),
        access_token_enc=store.cipher.wrap(f"service-connection:{access.id}:access", value),
        refresh_token_enc=store.cipher.wrap(f"service-connection:{access.id}:refresh", refresh),
        access_expires_at=expires,
    )


async def _under_lease(store, access, owner):
    async def maintain():
        while True:
            await asyncio.sleep(LEASE_RENEW_SECONDS)
            if not await asyncio.to_thread(_repository, store, ServiceConnectionRepository.renew_refresh, access.id, owner):
                return

    keeper = asyncio.create_task(maintain())
    request = None
    try:
        form = await asyncio.to_thread(_refresh_form, store, access)
        if form is None:
            return await asyncio.to_thread(_reject, store, access, "client-replaced", owner)
        limit = {} if access.client_origin == "own" else {"limit": SIGN_IN_ANSWER_BYTES}
        request = asyncio.create_task(post_service_json(access.entry.token_endpoint, form=form, timeout=REFRESH_SECONDS, **limit))
        finished, _ = await asyncio.wait((request, keeper), return_when=asyncio.FIRST_COMPLETED)
        if keeper in finished:
            keeper.result()
            return
        try:
            status, body = request.result()
        except ServiceTransportError:
            raise _not_renewed(access) from None
        refuses = access.client_origin != "own" and sign_in_service_refuses(status, body)
        if not 200 <= status < 300:
            if access.client_origin != "own":
                if not refuses:
                    raise _not_renewed(access)
                return await asyncio.to_thread(_reject, store, access, "renewal-refused", owner)
            error = body.get("error")
            if status == 403 or status >= 500:
                raise ServiceConnectionUnavailable("unreachable")
            if error == "invalid_client":
                return await asyncio.to_thread(_reject, store, access, "client-replaced", owner, refused_client=True)
            elif status in (400, 401) or error == "invalid_grant":
                return await asyncio.to_thread(_reject, store, access, "renewal-refused", owner)
            else:
                raise ServiceConnectionUnavailable("unreachable")
        else:
            # The old renewal token may be spent, so a cancelled call saves the new one before the lease goes back.
            await await_drained(asyncio.to_thread(_finish, store, access, owner, body))
    finally:
        tasks = [keeper] if request is None else [keeper, request]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.to_thread(_repository, store, ServiceConnectionRepository.release_refresh, access.id, owner)


async def _renew(definition, access, read, deadline):
    store = definition.store_for_use()
    owner = str(uuid4())
    version = access.version
    wait_until = min(deadline, time.monotonic() + LEASE_WAIT_SECONDS)
    access = await read()
    if access.version != version:
        return access
    while True:
        can_finish = deadline - time.monotonic() >= REFRESH_SECONDS
        if not can_finish and not access.live_lease:
            raise ServiceConnectionUnavailable("busy", service=access.entry.name)
        if can_finish and await asyncio.to_thread(_repository, store, ServiceConnectionRepository.claim_refresh, access.id, version=version, lease_owner=owner):
            rejected = await _under_lease(store, access, owner)
            current = await read()
            if rejected and current.state != "connected":
                await asyncio.to_thread(_read, definition, None, None)
            if current.version == version:
                raise ServiceConnectionUnavailable("busy", service=access.entry.name)
            return current
        current = await read()
        if current.version != version:
            return current
        access = current
        remaining = wait_until - time.monotonic()
        if remaining <= 0:
            raise ServiceConnectionUnavailable("busy", service=access.entry.name)
        await asyncio.sleep(min(remaining, LEASE_POLL_SECONDS))


async def authorized_operation(definition, operation, *, tool=None, user_id=None, deadline=float("inf"), check=False):
    async def read():
        return await asyncio.to_thread(_read, definition, tool, user_id, check=check)

    access = await read()
    renewable = access.method == "sign-in" and access.refresh is not None
    if renewable and (check and access.state != "connected" or access.expiry is not None and access.expiry <= time.time() + 60):
        try:
            access = await _renew(definition, access, read, deadline)
        except ServiceConnectionUnavailable as exc:
            if access.client_origin == "own" or exc.reason not in ("sign-in-unreachable", "busy"):
                raise
            # It is renewed a minute early, so the access there is may still count. Without an end it is a newer one.
            access = await read()
            if access.state != "connected" or access.expiry is not None and access.expiry <= time.time():
                raise
    for attempt in range(2):
        try:
            # Use the very credential that supplies the headers, including
            # when authorization is retried after a refresh.
            account = catalogue_account.set((access.id, access.connected_at.isoformat()))
            selected = _selected_sign_in.set(getattr(access, "credential_sign_in", None))
            try:
                result = await operation(access.headers())
            finally:
                _selected_sign_in.reset(selected)
                catalogue_account.reset(account)
        except Exception as exc:
            if http_status_of(exc) != 401:
                raise
        else:
            if check:
                if not await asyncio.to_thread(_checked, definition.store_for_use(), access):
                    raise ServiceConnectionUnavailable("changed")
            elif tool is not None:
                try:
                    await asyncio.to_thread(_repository, definition.store_for_use(), ServiceConnectionRepository.record_success, access.id, datetime.now(UTC))
                except Exception:
                    # The external action already completed. A missing activity timestamp must not invite a replay.
                    logger.warning("connections: could not record a successful %s %s call", access.entry.id, access.scope)
            return result
        if attempt == 0 and access.method == "sign-in" and access.refresh:
            access = await _renew(definition, access, read, deadline)
            continue
        await asyncio.to_thread(_reject, definition.store_for_use(), access, "key-refused" if access.method == "key" else "token-refused")
        current = await read()
        if current.state != "connected":
            raise ConnectionNeedsReconnect(definition)
        raise ServiceConnectionUnavailable("changed")
    raise AssertionError("Unexpected authorization retry")


def _checked(store, access):
    now = datetime.now(UTC)
    with store.transaction(write=True) as db:
        row = ServiceConnectionRow.__table__
        if access.state != "connected":
            changed = db.execute(update(row).where(row.c.id == access.id, row.c.version == access.version).values(state="connected", state_reason=None, state_since=now, last_ok_at=now, version=row.c.version + 1))
            return bool(changed.rowcount)
        if db.scalar(select(row.c.version).where(row.c.id == access.id).with_for_update()) != access.version:
            return False
        ServiceConnectionRepository(db).record_success(access.id, now)
        return True
