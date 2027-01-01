"""Browser authorization code flow for a fixed, installation-enabled service."""

import asyncio
import base64
import binascii
import hashlib
import json
import logging
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import NamedTuple
from urllib.parse import parse_qsl, urlencode, urlsplit

from sqlalchemy import delete, select

from app.connections import service_status
from app.connections.authority import hold_person, lock_company_administrator
from app.connections.company_choice import end_waiting
from app.connections.store import ConnectionRefusal, Switching, unavailable
from deerflow.mcp.account_continuity import bind_exchange
from deerflow.mcp.service_catalog import ServiceEntry
from deerflow.mcp.service_connections import first_choice, whom_to_ask
from deerflow.mcp.service_credentials import sign_in_service_refuses
from deerflow.mcp.service_host_binding import client_hosts, connection_hosts, destination_allowed, hosts_changed
from deerflow.mcp.service_http import SIGN_IN_ANSWER_BYTES, ServiceTransportError, access_expiry, post_service_json
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, ServiceSignInRow
from deerflow.persistence.service_connections.sql import CHAT_SIGN_IN, ServiceConnectionRepository, past_sign_ins
from deerflow.spaces.contract import PrincipalRef
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Client:
    client_id: str
    secret: str | None = field(default=None, repr=False)

    def fields(self):
        return {"client_id": self.client_id, **({"client_secret": self.secret} if self.secret is not None else {})}


def _now():
    return datetime.now(UTC)


def _safe_text(value, *, redact=()):
    if not isinstance(value, str):
        return None
    for secret in redact:
        if secret:
            value = value.replace(secret, "[redacted]")
    return "".join(c for c in value if c.isprintable())[:200] or None


def _error_message(body, *, redact=()):
    parts = [_safe_text(body.get(key), redact=redact) for key in ("error", "error_description")]
    return ": ".join(part for part in parts if part)[:200] or None


def _return_path(value):
    if not isinstance(value, str) or len(value) > 512 or not value.startswith("/") or value.startswith("//") or any(c in "\\:#" or ord(c) < 32 or ord(c) == 127 for c in value):
        return "/workspace"
    return value


def _redirect(path, value):
    path = _return_path(path)
    route, separator, query = path.partition("?")
    # A return marker from an older visit must not outrank this callback.
    if separator and any(key == "connection_return" for key, _ in parse_qsl(query, keep_blank_values=True)):
        query = urlencode([(key, v) for key, v in parse_qsl(query, keep_blank_values=True) if key != "connection_return"])
        path = route + ("?" + query if query else "")
    return path + ("&" if "?" in path else "?") + "connection_return=" + value


def _hash(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def _write(func, *args):
    return await await_drained(asyncio.to_thread(func, *args))


def _setup_needed(entry, *, unreadable=False):
    return ConnectionRefusal("setup-needed", f"{entry.name} is not set up on this installation right now. An administrator can set it up in Settings, Connections.", **({"cause": "secret-unreadable"} if unreadable else {}))


def _entry(session, service, service_id, scope, user, administrator, *, returning=False, origin="own", switching=None):
    if service.reason is not None:
        raise unavailable(service.reason)
    entry = service.catalog.entry(service_id)
    if entry is None:
        # A tombstone can be revealed only through a connection visible to this caller.
        requested = select(ServiceConnectionRow.id).where(ServiceConnectionRow.service_id == service_id, ServiceConnectionRow.scope == scope, ServiceConnectionRow.owner_user_id == (user if scope == "personal" else None)).limit(1)
        if returning or ((scope == "personal" or administrator) and session.scalar(requested)):
            raise ConnectionRefusal("no-longer-offered", "This service is not available right now.")
        raise ConnectionRefusal("service-unknown", "This service is not on the list of services.", status=404)
    switch = session.get(ConnectionServiceRow, service_id, with_for_update=True)
    if not switch or not switch.enabled:
        # Only an attempt begun to switch it on passes, and only while nobody has moved the switch since.
        if switching is None or (switch.enabled_at if switch else None) != switching.seen:
            raise ConnectionRefusal("service-off", f"{entry.name} is switched off for this company. Ask an administrator to switch it on.")
        service.refuse_taken_name(service_id)
    if getattr(entry.kinds, scope) != "sign-in":
        raise ConnectionRefusal("kind-not-offered", f"{entry.name} cannot be connected this way.", scope=scope)
    if scope == "company" and not administrator:
        raise ConnectionRefusal("not-administrator", "Only an administrator can do this.", status=403)
    used = service.catalog.with_origin(entry, origin)
    if used is None:
        raise _setup_needed(entry)
    return used


def _verifier_variable(hashed, entry, origin):
    """What the proof key is sealed for. With the provider's app also the address, so that no other one is given the code."""
    variable = f"service-sign-in:{hashed}:verifier"
    return variable if origin == "own" else f"{variable}:{entry.token_endpoint}"


def _client(service, entry, registration):
    if registration is None:
        raise _setup_needed(entry)
    if entry.client == "provided":
        if registration.secret is None:
            raise _setup_needed(entry, unreadable=True)
        if hosts_changed(registration.hosts, client_hosts(entry)) or not destination_allowed(registration.hosts, entry.token_endpoint):
            raise _setup_needed(entry)
    if registration.source != entry.client or registration.redirect_uri != service.return_address or registration.refused:
        raise _setup_needed(entry)
    return Client(registration.client_id, registration.secret)


async def post_service(entry: ServiceEntry, url: str, *, form=None, document=None, timeout=15, **options):
    try:
        return await post_service_json(url, form=form, document=document, timeout=timeout, **options)
    except ServiceTransportError:
        raise ConnectionRefusal("unreachable", f"{entry.name} could not be reached. Try again in a few minutes.", status=502) from None


@dataclass(frozen=True)
class NeedRegistration:
    entry: ServiceEntry
    previous: str | None


@dataclass(frozen=True)
class NeedWord:
    """The provider's sign-in service is asked before somebody is sent there, outside the transaction."""

    name: str


def not_answering(service, name, administrator):
    more = f" If it goes on, tell {whom_to_ask(service.store, True)}." if administrator else ""
    return ConnectionRefusal("sign-in-unreachable", f"Signing in to {name} does not work right now, so nothing was changed. Try again in a few minutes.{more}", status=502)


def _stopped(service, entry, administrator):
    whom = whom_to_ask(service.store, administrator)
    own = f", or use your own {service.catalog.client_display(entry.client_key).vendor or entry.name} app: under Services, open Details" if administrator else ""
    return ConnectionRefusal("sign-in-stopped", f"Signing in to {entry.name} isn't available right now. Ask {whom}{own}.")


def _registered_connection_moved(session, entry, row, scope, user):
    connection = session.scalar(
        select(ServiceConnectionRow).where(
            ServiceConnectionRow.service_id == entry.id,
            ServiceConnectionRow.scope == scope,
            ServiceConnectionRow.owner_user_id == (user if scope == "personal" else None),
            ServiceConnectionRow.client_id == row.client_id,
            ServiceConnectionRow.client_origin == "own",
        )
    )
    return connection is not None and hosts_changed(connection.issued_hosts, connection_hosts(entry))


def _switching(row):
    return Switching(row.switch_seen_at) if row.switches_on else None


def _start(service, service_id, scope, user, administrator, return_to, choice, registration, asked=False, *, switch_on=False, synth=None):
    if service.reason is not None:
        raise unavailable(service.reason)
    with service.store.transaction(write=True) as session:
        hold_person(session, user)
        switching = service.switching(session, service_id, switch_on, scope, administrator, synth=synth)
        entry = _entry(session, service, service_id, scope, user, administrator, switching=switching)
        row = session.get(ConnectionClientRow, entry.client_key, with_for_update=True)
        now = _now()
        if registration is not None:
            previous, new = registration
            winner = ServiceConnectionRepository(session).register_client(entry.client_key, client_id=new, redirect_uri=service.return_address, set_at=now, expected_client_id=previous)
            if winner is None:
                raise _setup_needed(entry)
            # The session still holds the row as it was before this write; reading it for use does not refresh it.
            session.get(ConnectionClientRow, entry.client_key, populate_existing=True)
        if registration is None and entry.client == "registered" and (row is None or row.redirect_uri != service.return_address or row.refused_at is not None or _registered_connection_moved(session, entry, row, scope, user)):
            return NeedRegistration(entry, row.client_id if row else None)
        origin = service.store.app_for_sign_in(session, entry, row)
        entry = service.catalog.with_origin(entry, origin)
        client = _client(service, entry, service.store.registration(session, entry.client_key, origin, for_use=True))
        if origin != "own":
            if not asked:
                return NeedWord(entry.name)
            # What is kept may be newer than the answer that was waited for.
            if service.store.provider_app_state(session, entry) != "open":
                raise _stopped(service, entry, administrator)
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
        hashed = _hash(state)
        session.execute(delete(ServiceSignInRow).where(ServiceSignInRow.user_id == user, past_sign_ins(now)))
        previous_rows = select(ServiceSignInRow.state_hash).where(ServiceSignInRow.user_id == user, ServiceSignInRow.consumed_at.is_(None)).order_by(ServiceSignInRow.created_at.desc(), ServiceSignInRow.state_hash.desc()).offset(9)
        session.execute(delete(ServiceSignInRow).where(ServiceSignInRow.state_hash.in_(previous_rows)))
        session.add(
            ServiceSignInRow(
                state_hash=hashed,
                user_id=user,
                service_id=service_id,
                scope=scope,
                client_id=client.client_id,
                client_origin=origin,
                code_verifier_enc=service.store.cipher.wrap(_verifier_variable(hashed, entry, origin), verifier),
                return_to=_return_path(return_to),
                switches_on=switching is not None,
                switch_seen_at=switching.seen if switching else None,
                created_at=now,
                expires_at=now + timedelta(minutes=15),
                choice=choice,
                synth_id=synth,
            )
        )
        params = {"response_type": "code", "client_id": client.client_id, "redirect_uri": service.return_address}
        if entry.scopes:
            params["scope"] = " ".join(entry.scopes)
        params.update(state=state, code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode(), code_challenge_method="S256")
        if entry.resource:
            params["resource"] = entry.resource
        return entry.authorization_endpoint + ("&" if "?" in entry.authorization_endpoint else "?") + urlencode(params | entry.authorize_params)


async def start(service, service_id, *, scope, user, administrator, return_to, product, choice=None, switch_on=False, synth=None):
    """``choice``: what everybody may do with the company's account, saved once it is connected.

    With a ``synth`` the account is the person's own; it is switched on for that
    synth once connected, and ``choice`` is what the synth may do with it.
    """
    args = service, service_id, scope, user, administrator, return_to, choice
    begin = partial(_start, *args, switch_on=switch_on, synth=synth)
    result = await _write(begin, None)
    if isinstance(result, NeedWord):
        if not await service_status.ask(service):
            raise not_answering(service, result.name, administrator)
        result = await _write(begin, None, True)
    if not isinstance(result, NeedRegistration):
        return result
    entry = result.entry
    document = {
        "client_name": f"{product} ({urlsplit(service.return_address).netloc})",
        "redirect_uris": [service.return_address],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }
    if entry.scopes:
        document["scope"] = " ".join(entry.scopes)
    status, body = await post_service(entry, entry.registration_endpoint, document=document)
    new = body.get("client_id")
    if not 200 <= status < 300 or not isinstance(new, str) or not new.strip() or len(new) > 255:
        detail = _error_message(body, redact=[v for k in ("client_secret", "registration_access_token") if isinstance(v := body.get(k), str)])
        raise ConnectionRefusal("registration-refused", f"{entry.name} refused to register this installation.", status=502, **({"service_message": detail} if administrator and detail else {}))
    return await _write(begin, (result.previous, new))


@dataclass(frozen=True)
class Exchange:
    entry: ServiceEntry
    client: Client
    verifier: str = field(repr=False)
    path: str
    scope: str
    origin: str
    switching: bool


class ChatReturn:
    """The state is this person's, and belongs to a chat app that is being added (``chat_sign_in``)."""


def _consume(service, hashed, user, administrator, params):
    if service.store.sessions is None:
        return _redirect("/workspace", "invalid")
    with service.store.transaction(write=True) as session:
        hold_person(session, user)
        row = session.get(ServiceSignInRow, hashed, with_for_update=True)
        if row is None or row.user_id != user:
            return _redirect("/workspace", "invalid")
        if row.service_id.startswith(CHAT_SIGN_IN):
            return ChatReturn()
        location = _redirect(row.return_to, "1")
        if row.consumed_at is not None or row.outcome is not None:
            return location
        now = _now()
        repo = ServiceConnectionRepository(session)
        expires_at = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=UTC)

        def stop(outcome, detail=None):
            repo.record_outcome(hashed, user, outcome=outcome, detail=detail, now=now)
            return location

        if expires_at <= now:
            return stop("state-expired")
        if not repo.consume_sign_in(hashed, user, now):
            return stop("state-invalid")
        detail = _safe_text(params.get("error_description"), redact=(params.get("code"), params.get("state")))
        entry = service.catalog.entry(row.service_id, row.client_origin)
        if "error" in params:
            if params["error"] == "temporarily_unavailable" and row.client_origin != "own":
                app = repo.provider_app(entry.client_key) if entry else None
                return stop("sign-in-stopped" if app and app.state != "open" else "sign-in-unreachable")
            return stop("declined" if params["error"] == "access_denied" else "service-refused", detail)
        if not params.get("code") or (entry and entry.issuer and "iss" in params and params["iss"] != entry.issuer):
            return stop("service-refused", detail)
        try:
            entry = _entry(session, service, row.service_id, row.scope, user, administrator, returning=True, origin=row.client_origin, switching=_switching(row))
            registered = service.store.registration(session, entry.client_key, row.client_origin, for_use=True)
            if not registered or registered.client_id != row.client_id:
                return stop("setup-needed")
            client = _client(service, entry, registered)
        except ConnectionRefusal as exc:
            return stop(exc.reason)
        verifier = service.store.open(_verifier_variable(hashed, entry, row.client_origin), row.code_verifier_enc)
        if verifier is None:
            return stop("state-invalid")
        return Exchange(entry, client, verifier.key, location, row.scope, row.client_origin, row.switches_on)


def _claims(token):
    """What an ``id_token`` says, or nothing where there is none that can be read."""
    if not isinstance(token, str):
        return {}
    try:
        _, body, _ = token.split(".")
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, binascii.Error, UnicodeError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _private_account(store, entry, origin, claims):
    """Whether this is a private account at the vendor. None where nobody tells them apart, as with the company's own app."""
    claim = store.work_account_claim(entry) if origin != "own" else None
    if claim is None:
        return None
    value = claims.get(claim)
    return not (isinstance(value, str) and value.strip())


def _finish(service, hashed, user, administrator, exchange, outcome, detail, invalid_client, tokens):
    with service.store.transaction(write=True) as session:
        if (exchange.scope == "company" or exchange.switching) and administrator:
            administrator = lock_company_administrator(session, user)
        else:
            hold_person(session, user)
        repo = ServiceConnectionRepository(session)
        repo.hold_client(exchange.entry.client_key)
        pending = session.get(ServiceSignInRow, hashed, with_for_update=True)
        if pending is None or pending.user_id != user or pending.outcome is not None:
            return
        now = _now()
        switching = _switching(pending)
        needs_administrator = pending.scope == "company"
        if switching and not administrator and not needs_administrator:
            # A person's own account needs no administrator where the service is on by now.
            row = session.get(ConnectionServiceRow, pending.service_id, with_for_update=True)
            needs_administrator = not (row and row.enabled)
            switching = None
        if needs_administrator and not administrator:
            repo.record_outcome(hashed, user, outcome="not-administrator", detail=None, now=now)
            return
        if invalid_client and exchange.origin == "own":
            repo.mark_client_refused(exchange.entry.client_key, exchange.client.client_id, now)
        account = None
        if tokens is not None:
            claims = _claims(tokens.get("id_token"))
            try:
                entry = _entry(session, service, pending.service_id, pending.scope, user, administrator, returning=True, origin=exchange.origin, switching=switching)
                registered = service.store.registration(session, entry.client_key, exchange.origin, for_use=True)
                if registered is None or registered.client_id != exchange.client.client_id or _client(service, entry, registered) != exchange.client:
                    raise _setup_needed(entry)
                label = _safe_text(claims.get(entry.account_label.claim)) if entry.account_label else None
                private = _private_account(service.store, entry, exchange.origin, claims)
                # The client is held, so the switch is moved either before this or after the connection is there.
                if private and not service.store.private_accounts_allowed(session, entry):
                    account = label
                    raise ConnectionRefusal("private-account", f"{entry.name} was not connected: this is a private account.")
                if switching:
                    # Same transaction as the save below: either both are written or neither.
                    service.switch_on_with_connection(session, entry.id, user, switching)
            except ConnectionRefusal as exc:
                outcome = exc.reason
            else:

                def wrap(row_id):
                    access = service.store.cipher.wrap(f"service-connection:{row_id}:access", tokens["access_token"])
                    refresh = tokens.get("refresh_token")
                    return access, service.store.cipher.wrap(f"service-connection:{row_id}:refresh", refresh) if isinstance(refresh, str) and refresh else None

                seconds = tokens.get("expires_in")
                granted = tokens.get("scope")
                owner = user if pending.scope == "personal" else None
                binding = bind_exchange(service.store, exchange.entry, scope=pending.scope, owner=owner, origin=exchange.origin, method="sign-in", material=tokens, exchange=hashed)
                _, reconnected = repo.save_connection(
                    issued_hosts=connection_hosts(entry),
                    service_id=pending.service_id,
                    scope=pending.scope,
                    owner_user_id=owner,
                    binding=binding,
                    method="sign-in",
                    client_id=exchange.client.client_id,
                    client_origin=exchange.origin,
                    connected_by=user,
                    connected_at=now,
                    account_label=label,
                    private_account=private,
                    scopes_granted=granted.split() if isinstance(granted, str) else list(entry.scopes),
                    access_expires_at=access_expiry(now.timestamp(), seconds),
                    first_choice=first_choice(entry) if pending.scope == "company" else None,
                    choice=pending.choice if pending.scope == "company" else None,
                    wrap_for_id=wrap,
                )
                if pending.scope == "company":
                    end_waiting(session, entry)
                outcome = "reconnected" if reconnected else "connected"
        repo.record_outcome(hashed, user, outcome=outcome, detail=detail, now=now, account=account)
        # A new account only: after "Reconnect" the switches stay as they were.
        if outcome == "connected" and pending.synth_id is not None:
            return ForSynth(pending.synth_id, pending.choice)


class ForSynth(NamedTuple):
    synth_id: str
    choice: str | None


async def _switch_on_for(service, agents, hashed, user, entry, wanted):
    """The account is connected whatever happens here; the line on return says how the switch went."""
    from app.connections.personal_grants import by_current_role, change_personal_grant

    on = False
    if agents is not None:
        try:
            await change_personal_grant(agents, service, PrincipalRef("human", user), wanted.synth_id, entry.id, give=True, choice=wanted.choice, allowed=by_current_role(user))
            on = True
        except Exception:
            logger.warning("A new connection was not switched on for its synth", exc_info=True)
    await _write(_record_switched_on, service, hashed, user, on)


def _record_switched_on(service, hashed, user, on):
    with service.store.transaction(write=True) as session:
        ServiceConnectionRepository(session).record_switched_on(hashed, user, on)


async def callback(service, *, user, administrator, parameters, slack=None, agents=None):
    """The path to go on to. ``slack`` gives what a returning chat app needs, asked for only then."""
    if not parameters.get("state"):
        return _redirect("/workspace", "invalid")
    hashed = _hash(parameters["state"])
    result = await _write(_consume, service, hashed, user, administrator, parameters)
    if isinstance(result, str):
        return result
    if isinstance(result, ChatReturn):
        from app.connections import chat_sign_in

        return await chat_sign_in.come_back(service, await slack(), hashed, user=user, administrator=administrator, parameters=parameters)
    entry = result.entry
    form = {"grant_type": "authorization_code", "code": parameters["code"], "redirect_uri": service.return_address, "code_verifier": result.verifier, **result.client.fields()}
    if entry.resource:
        form["resource"] = entry.resource

    provided = result.origin != "own"
    # An administrator reads what the service said. This installation's ID there is for the operator only.
    private = [parameters["state"], result.verifier, result.client.secret, form["code"], *([result.client.client_id] if provided else [])]

    async def exchange():
        try:
            status, body = await post_service(entry, entry.token_endpoint, form=form, **({"limit": SIGN_IN_ANSWER_BYTES} if provided else {}))
        except ConnectionRefusal as exc:
            await _write(_finish, service, hashed, user, administrator, result, "sign-in-unreachable" if provided else exc.reason, None, False, None)
        else:
            valid = 200 <= status < 300 and isinstance(body.get("access_token"), str) and bool(body["access_token"]) and isinstance(body.get("token_type"), str) and body["token_type"].lower() == "bearer"
            outcome, detail = "exchange-failed", None if valid else _error_message(body, redact=[*private, *[v for k in ("access_token", "refresh_token", "id_token") if isinstance(v := body.get(k), str)]])
            if provided and not sign_in_service_refuses(status, body) and not valid:
                outcome, detail = "sign-in-unreachable", None
            wanted = await _write(_finish, service, hashed, user, administrator, result, outcome, detail, not valid and body.get("error") == "invalid_client", body if valid else None)
            if wanted is not None:
                await _switch_on_for(service, agents, hashed, user, entry, wanted)

    await await_drained(exchange())
    return result.path
