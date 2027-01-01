"""Catalogue-backed definitions, restricted MCP discovery and per-call authorization."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import OrderedDict
from contextlib import AbstractContextManager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Protocol

import httpx
import httpx2
from pydantic import PrivateAttr
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from deerflow.agent_instances.contract import CHOICE_PROBLEMS, KEPT_REASONS
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.config.extensions_config import ExtensionsConfig, McpServerConfig
from deerflow.mcp.call_checkpoint import authorized_request
from deerflow.mcp.call_checkpoint import why_not_given as why_not_given
from deerflow.mcp.headers import apply_header_overrides, illegal_header_value_reason
from deerflow.mcp.service_catalog import GENERAL_CHOICES, TOOL_NAME, LocalizedText, ServiceCatalog
from deerflow.mcp.service_host_binding import connection_hosts, hosts_changed
from deerflow.mcp.wire import forms
from deerflow.persistence.service_connections.model import WITH, WITHOUT, ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow
from deerflow.persistence.user.access import DisabledIdentityRow, holds_admin_role, issuer_key, local_account
from deerflow.persistence.user.model import UserRow


class ConnectionStore(Protocol):
    catalog: ServiceCatalog
    cipher: object | None

    def transaction(self, *, write: bool = False) -> AbstractContextManager[Session]: ...

    def inspect_credentials(self, row): ...

    def open_connection_secrets(self, row, *, session=None): ...

    def open_client_secret(self, row, *, session=None): ...

    def registration(self, session, client_key: str, origin: str, *, for_use: bool = False): ...

    def provider_app_state(self, session, entry) -> str | None: ...

    def private_accounts_allowed(self, session, entry) -> bool | None: ...


logger = logging.getLogger(__name__)

_store: ConnectionStore | None = None
_generation = 0
_cache = OrderedDict()
_cache_lock = threading.Lock()
DISCOVERY_SECONDS = 20
_CACHE_SECONDS = 600


def get_connection_store() -> ConnectionStore | None:
    return _store


def set_connection_store(store: ConnectionStore | None) -> ConnectionStore | None:
    global _store, _generation
    with _cache_lock:
        _generation += 1
        previous, _store = _store, store
        _cache.clear()
    return previous


_CHOICE_BROKEN = "{service} isn't available right now, so nothing uses this connection. It is kept. Do not tell the person to reconnect it: that would not help."

_GUIDANCE = {
    "switched-off": "An administrator switched this service off for the company.",
    "no-longer-offered": "This service is not available right now.",
    "removed": "This connection was disconnected.",
    "tool-not-offered": "This connection does not offer that action.",
    "unreachable": "The service could not be reached. Check whether the action completed before repeating it.",
    "sign-in-unreachable": "{service} cannot be reached right now, so the action was not done. It works again by itself: try again in a few minutes. The connection does not need reconnecting; do not tell the person to reconnect it.",
    "app-unavailable": "{service} isn't available right now, so nothing uses this connection. It is kept, and works again without a new sign-in. Ask {ask}. Do not tell the person to reconnect it or to sign in again: that would not help.",
    "private-not-allowed": "{service} was not used: this connection is a private account, and your company allows only work accounts. It is kept. Ask {ask}.",
    "held-back": "{service} was not used: the person it belongs to has not allowed this action for you. Do not look for another way to do it. They can change what you may do with it in your settings.",
    "choice-without-lists": _CHOICE_BROKEN,
    "choice-unreadable": _CHOICE_BROKEN,
    "not-owner": "This connection belongs to another person.",
    "account-off": "The account this connection belongs to is turned off.",
    "busy": "{service} was not used: the connection was being renewed and the wait ran out, so nothing was sent. Try again in a moment. The connection does not need reconnecting; do not tell the person to reconnect it.",
}

# The same for a connection that needed a new sign-in already.
_SIGN_IN_LATER = (
    "{service} isn't available right now, so nothing uses this connection. It is kept, and needs a new sign-in once {service} is available again. Ask {ask}. Do not tell the person to reconnect it or to sign in now: that would not help."
)


# Why no tools are listed though the connection is in order: it passes by itself, and nobody can do anything.
PASSING_REASONS = frozenset({"sign-in-unreachable", "unreachable", "busy", "timeout"})


def app_unavailable(row, service, ask):
    guidance = None if row.state == "connected" else _SIGN_IN_LATER.format(service=service, ask=ask)
    return ServiceConnectionUnavailable("app-unavailable", service=service, ask=ask, guidance=guidance)


# The company's account belongs to nobody who could be asked in the conversation. In a synth its inventory note says who changes it.
COMPANYS_HELD_BACK = "{service} was not used: the company's connection is on a setting that leaves this action out. Do not look for another way to do it."


class ServiceConnectionUnavailable(RuntimeError):
    def __init__(self, reason, *, service="The service", ask="an administrator", guidance=None, tool_artifact=None):
        self.reason = reason
        self.guidance = guidance or _GUIDANCE.get(reason, "The service connection could not be used.").format(service=service, ask=ask)
        self.tool_artifact = tool_artifact
        super().__init__(self.guidance)


def whom_to_ask(store, administrator):
    """Whom somebody asks about the provider's app: a member the administrator, who asks the provider in turn."""
    return (getattr(store, "provider_name", None) or "your provider") if administrator else "an administrator"


class ConnectionNeedsReconnect(ServiceConnectionUnavailable):
    """``ask``: whom to ask, where signing in again is not possible right now."""

    def __init__(self, definition, state_reason=None, *, administrator=False, setup_needed=False, ask=None):
        data = definition.service_connection
        name = data["label"].rsplit(" (", 1)[0]
        from deerflow.config.ui_config import DEFAULT_PRODUCT_NAME

        product = getattr(definition.store_for_use(), "product_name", DEFAULT_PRODUCT_NAME)
        self.ask = ask
        self.ask_admin = data["scope"] == "personal" and not administrator and (state_reason == "secret-unreadable" or setup_needed or ask is not None)
        if ask is not None:
            whose = "the company's" if data["scope"] == "company" else "your"
            guidance = f"{name} was not used: {whose} {name} connection needs reconnecting, and signing in to {name} isn't available right now. Ask {ask}. Do not tell the person to reconnect it yet."
        elif data["scope"] == "company":
            guidance = f"{name} was not used: the company's {name} connection needs reconnecting. An administrator can reconnect it in {product} on the web, under Settings > Connections."
        elif not administrator and state_reason == "secret-unreadable":
            guidance = f"{name} was not used: {product} cannot read your {name} connection right now. Ask an administrator. Reconnecting would not repair it; do not tell the person to reconnect it."
        elif not administrator and setup_needed:
            guidance = (
                f"{name} was not used: your {name} connection needs reconnecting, and an administrator must first set {name} up again for your company. "
                "Ask an administrator. Reconnecting now would not work; do not tell the person to reconnect it yet."
            )
        else:
            guidance = f"{name} was not used: your {name} connection needs reconnecting. Reconnect it in {product} on the web, under Settings > Connections, then ask again."
        card = dict(kind="reconnect", service_id=data["service_id"], service_name=name, scope=data["scope"], owner_user_id=data["owner_user_id"])
        super().__init__("needs-reconnect", guidance=guidance, tool_artifact={"connection_card": card})


class StoredConnectionDefinition(McpServerConfig):
    """Provenance remains in memory; deserializing a config yields an ordinary MCP server."""

    _generation: int = PrivateAttr(default=-1)
    # Reconnecting keeps the row ID. A routine token renewal keeps this timestamp.
    _connected_at: str | None = PrivateAttr(default=None)
    _shared_synth: bool = PrivateAttr(default=False)
    _synth_id: str | None = PrivateAttr(default=None)
    # The choice it was built with. For the company's, only this limit gets in and never whose it is, so that synths share a list of tools.
    _choice: str | None = PrivateAttr(default=WITH)

    def bind(self, store):
        with _cache_lock:
            if _store is not store:
                raise ServiceConnectionUnavailable("removed")
            self._generation = _generation

    def store_for_use(self):
        with _cache_lock:
            if self._generation != _generation or _store is None:
                raise ServiceConnectionUnavailable("removed")
            return _store


def http_status_of(error: BaseException) -> int | None:
    """The status of a refused request, also inside a group of errors. Sign-ins use ``httpx``, MCP requests ``httpx2``."""
    if isinstance(error, httpx.HTTPStatusError | httpx2.HTTPStatusError):
        return error.response.status_code
    if isinstance(error, BaseExceptionGroup):
        return next((status for child in error.exceptions if (status := http_status_of(child)) is not None), None)
    return None


def _discovery_reason(exc):
    from deerflow.mcp.discovery_errors import discovery_failure

    status = http_status_of(exc)
    if status is not None and status >= 500:
        return "unreachable"
    return discovery_failure(exc)


def _contains(exc, kind):
    return any(_contains(child, kind) for child in exc.exceptions) if isinstance(exc, BaseExceptionGroup) else isinstance(exc, kind)


def _answered_before(definition):
    """Whether anybody here has used this service: then a page in place of an answer is a fault that passes."""
    used = select(ServiceConnectionRow.id).where(ServiceConnectionRow.service_id == definition.service_connection["service_id"], ServiceConnectionRow.last_ok_at.is_not(None))
    try:
        with definition.store_for_use().transaction() as db:
            return db.scalar(used.limit(1)) is not None
    except Exception:
        return False  # The other connections of the run must not go with this one.


async def _listing_failure(exc, definition, *, listed_before):
    """Why no tools could be listed. A lost answer and a busy service pass by themselves, like one that is not reached."""
    from deerflow.mcp.discovery_errors import NotAnMcpMessage

    status = http_status_of(exc)
    passes = status in (408, 429) if status is not None else _contains(exc, httpx.RemoteProtocolError | httpx2.RemoteProtocolError)
    if not passes and status is None and _contains(exc, NotAnMcpMessage):
        passes = listed_before or await asyncio.to_thread(_answered_before, definition)
    return "unreachable" if passes else _discovery_reason(exc)


def account_active(db, owner):
    if owner is None:
        return True
    user = db.get(UserRow, owner)
    if user is None or user.released_at is not None:
        return False
    if local_account(user):
        return db.get(DisabledIdentityRow, (LOCAL_ACCOUNT_ISSUER, owner)) is None
    query = select(DisabledIdentityRow.subject).where(DisabledIdentityRow.subject == user.oauth_id, DisabledIdentityRow.issuer != LOCAL_ACCOUNT_ISSUER)
    if user.oauth_issuer:
        query = query.where(DisabledIdentityRow.issuer == issuer_key(user.oauth_issuer))
    return db.scalar(query.limit(1)) is None


def personal_connection_owner_off(row_id, owner):
    """Classify a denied call without opening credentials or authorizing an operation."""
    store = get_connection_store()
    if store is None:
        return False
    with store.transaction() as db:
        row_owner = db.scalar(select(ServiceConnectionRow.owner_user_id).where(ServiceConnectionRow.id == row_id, ServiceConnectionRow.scope == "personal"))
        return row_owner == owner and not account_active(db, owner)


def credentials_unreadable(store, db, row, entry, *, row_open=None):
    if row_open is None:
        row_open = all(opened is not None for _, _, opened in store.inspect_credentials(row))
    if not row_open:
        return True
    if row.method != "sign-in" or entry.client != "provided" or row.client_origin != "own":
        return False
    client = db.get(ConnectionClientRow, entry.client_key)
    return bool(client and client.client_id == row.client_id and client.client_secret_enc is not None and store.inspect_client(client) is None)


def app_reason(origin, state, *, own_in_use):
    """Why nothing uses a connection made with the app of this ``origin``, whatever is stored at the connection.

    ``state`` is the provider's app: the sign-in service's last word, or None
    where the pack or the settings no longer have it. ``own_in_use``:
    new sign-ins go through the company's app, so signing in again does help.
    """
    if origin == "own" or state in ("open", "stopped"):
        return None
    return "needs-reconnect" if own_in_use else "app-unavailable"


def private_reason(row, allowed):
    """The same for a private account. ``allowed`` is None where nobody tells them apart; the company's own app never does."""
    return "private-not-allowed" if row.client_origin != "own" and row.private_account and allowed is False else None


def app_unusable(store, db, row, service):
    if row.client_origin == "own":
        return None
    own = db.get(ConnectionClientRow, service.client_key)
    own_in_use = own is not None and store.app_for_sign_in(db, service, own) == "own"
    lost = app_reason(row.client_origin, store.provider_app_state(db, service), own_in_use=own_in_use)
    return lost or private_reason(row, store.private_accounts_allowed(db, service))


def choice_problem(choice, service):
    """Why this choice gives a synth nothing of the service, or None. It is worked out here and never stored."""
    if choice == WITH:
        return None
    if choice != WITHOUT:
        return "choice-unreadable"
    return None if service.actions else "choice-without-lists"


def choice_shown(service, *saved):
    """Whether answers speak of a choice. A service whose tools are not sorted has none, unless one that was ``saved`` still holds something back."""
    return bool(service and service.actions) or any(choice != WITH for choice in saved)


def strictest(*choices):
    """What is left where several choices hold at once. One that nobody can read gives nothing."""
    unreadable = [choice for choice in choices if choice not in (WITH, WITHOUT)]
    return unreadable[0] if unreadable else WITHOUT if WITHOUT in choices else WITH


def first_choice(service):
    """What a new connection or switch begins with. Where the tools are not sorted everything is given, and stays so when they are sorted later."""
    return WITHOUT if service.actions else WITH


def offered_tools(service, scope, *, shared_synth=False):
    """The provider's own limit for this way to use the service; None is no limit."""
    if scope == "personal" and shared_synth and service.tools.shared_synth is not None:
        return service.tools.shared_synth
    return getattr(service.tools, scope)


def given_tools(service, offered, choice):
    """The tools a choice leaves of the offered ones; None is all."""
    if choice == WITH:
        return offered
    if choice_problem(choice, service):
        return ()
    return tuple(name for name in service.actions.ordinary if offered is None or name in offered)


@dataclass(frozen=True)
class HeldBack:
    """What a choice keeps from a synth, as far as the service offers it now."""

    choice: LocalizedText
    critical: tuple[str, ...]
    newer: bool  # The service offers something the provider has not sorted.


def limiting_choice(store, entry):
    """What the choice that keeps something back is called at this service, for the person who made it."""
    from deerflow.config.ui_config import DEFAULT_PRODUCT_NAME

    called = (entry.display.choices or GENERAL_CHOICES).without.name
    product = getattr(store, "product_name", DEFAULT_PRODUCT_NAME)
    return LocalizedText(**{language: text.replace("{service}", entry.name).replace("{product}", product) for language, text in called.model_dump().items()})


def held_back(definition, names):
    """For a definition with a limiting choice, or None. ``names``: all that the service offers."""
    data, store = definition.service_connection, definition.store_for_use()
    entry = store.catalog.entry(data["service_id"], "own")
    if "offered_tools" not in data or not entry or not entry.actions:
        return None
    limit, actions = data["offered_tools"], entry.actions
    offered = {name for name in names if limit is None or name in limit}
    return HeldBack(limiting_choice(store, entry), tuple(name for name in actions.critical if name in offered), bool(offered.difference(actions.critical, actions.ordinary)))


def _build(store, db, row, *, shared_synth=False, choice=WITH):
    """``choice`` is the one saved with a synth's switch; every other use has none. The company's own always counts too."""
    from deerflow.agent_instances.connections import catalogue_binding_secret

    if row.scope == "company":
        choice = strictest(row.choice, choice)
    # What is said about the service itself holds for either app.
    service = store.catalog.entry(row.service_id, "own")
    entry = service and store.catalog.with_origin(service, row.client_origin)
    switch = db.get(ConnectionServiceRow, row.service_id)
    unusable = reason = None
    if not service:
        unusable = "no-longer-offered"
    elif not store.cipher or not (switch and switch.enabled):
        unusable = "switched-off"
    elif reason := choice_problem(choice, service):
        unusable = reason
    elif reason := app_unusable(store, db, row, service):
        unusable = reason
    elif row.state != "connected" or hosts_changed(row.issued_hosts, connection_hosts(entry)) or credentials_unreadable(store, db, row, entry):
        unusable = "needs-reconnect"
    name = service.name if service else row.service_id
    personal = row.scope == "personal"
    label = name + (" (yours)" if personal else " (company)")
    offered = service and offered_tools(service, row.scope, shared_synth=shared_synth)
    allowed = service and given_tools(service, offered, choice)
    data = dict(connection_id=row.id, service_id=row.service_id, scope=row.scope, owner_user_id=row.owner_user_id, allowed_tools=None if allowed is None else list(allowed), label=label, unusable=unusable)
    if choice != WITH:
        data["offered_tools"] = None if offered is None else list(offered)
    if reason and reason != "no-longer-offered":
        data["app_lost"] = True  # A synth goes on naming it, with the reason.
    definition = StoredConnectionDefinition(
        enabled=unusable is None and account_active(db, row.owner_user_id),
        type="http",
        url=service.mcp_url if service else None,
        description=f"{label} {service.description.en}" if service else label,
        personal_public_network=True,
        capability={"id": f"service-connection:{row.id}", "instance_binding_secret": catalogue_binding_secret(row.id)},
        service_connection=data,
    )
    definition.bind(store)
    definition._connected_at = row.connected_at.isoformat()
    definition._shared_synth = shared_synth
    definition._choice = choice
    return definition


def _name(definition):
    data = definition.service_connection
    return ("my_" if data["scope"] == "personal" else "") + data["service_id"]


def _tell_broken_choice(fault, row, whose, reason):
    from deerflow.mcp.service_credentials import tell_operator

    broken = reason in CHOICE_PROBLEMS
    tell_operator(fault, broken, f"connections: {row.service_id} gives {whose} nothing ({reason})", f"connections: {row.service_id} works again for {whose} whose choice could not be applied", level=logging.WARNING)


def stored_definitions(*, owner_user_id=None, company=True, shared_synth=False, synth_id=None, synth_choices=None):
    """Return company definitions and/or just this owner's definitions. Call in a worker thread.

    ``synth_choices`` is what the synth's owner chose, by the company
    connection's binding. ``synth_id`` is only for the log.
    """
    from deerflow.agent_instances.connections import catalogue_binding

    store = get_connection_store()
    if store is None:
        return {}
    predicates = []
    if company:
        predicates.append(ServiceConnectionRow.scope == "company")
    if owner_user_id is not None:
        predicates.append(ServiceConnectionRow.owner_user_id == owner_user_id)
    if not predicates:
        return {}
    with store.transaction() as db:
        result = {}
        for row in db.scalars(select(ServiceConnectionRow).where(or_(*predicates)).order_by(ServiceConnectionRow.service_id)):
            chosen = (synth_choices or {}).get(catalogue_binding(row.id), WITH) if row.scope == "company" else WITH
            definition = _build(store, db, row, shared_synth=shared_synth, choice=chosen)
            if row.scope == "company":
                reason = definition.service_connection["unusable"]
                own = store.catalog.entry(row.service_id, "own")
                companys = own and choice_problem(row.choice, own)
                _tell_broken_choice(f"choice {row.id}", row, "the company", reason if companys else None)
                if synth_id:
                    _tell_broken_choice(f"choice {synth_id} {row.id}", row, "a synth", None if companys else reason)
            result[_name(definition)] = definition
        return result


def granted_personal_connections(instance_id, requester_id):
    """The sender's own explicitly granted rows, including ones that are currently unusable."""
    from deerflow.persistence.agent_instances.model import AgentInstanceRow
    from deerflow.persistence.service_connections.model import SynthConnectionGrantRow

    store = get_connection_store()
    if not store:
        return {}
    with store.transaction() as db:
        stmt = (
            select(ServiceConnectionRow, AgentInstanceRow.sharing, SynthConnectionGrantRow.choice)
            .join(SynthConnectionGrantRow, SynthConnectionGrantRow.connection_id == ServiceConnectionRow.id)
            .join(AgentInstanceRow, AgentInstanceRow.id == SynthConnectionGrantRow.agent_instance_id)
            .where(AgentInstanceRow.id == instance_id, AgentInstanceRow.status == "active", SynthConnectionGrantRow.user_id == requester_id, ServiceConnectionRow.scope == "personal", ServiceConnectionRow.owner_user_id == requester_id)
            .order_by(ServiceConnectionRow.service_id)
        )
        result = {}
        for row, sharing, choice in db.execute(stmt):
            definition = _build(store, db, row, shared_synth=sharing == "shared", choice=choice)
            _tell_broken_choice(f"choice {instance_id} {row.id}", row, "a synth", definition.service_connection["unusable"])
            definition._synth_id = instance_id
            result[_name(definition)] = definition
        return result


def check_synth_grant(db, row, instance_id, requester_id):
    """How the synth is shared, and what the person chose for it."""
    from deerflow.persistence.agent_instances.model import AgentInstanceRow
    from deerflow.persistence.service_connections.model import SynthConnectionGrantRow

    if row.scope != "personal" or row.owner_user_id != requester_id:
        raise ServiceConnectionUnavailable("not-requester")
    if not account_active(db, requester_id):
        raise ServiceConnectionUnavailable("account-off")
    grant = db.get(SynthConnectionGrantRow, (instance_id, row.id))
    if grant is None or grant.user_id != requester_id:
        raise ServiceConnectionUnavailable("not-granted")
    sharing = db.scalar(select(AgentInstanceRow.sharing).where(AgentInstanceRow.id == instance_id, AgentInstanceRow.status == "active"))
    if sharing is None:
        raise ServiceConnectionUnavailable("not-granted")
    return sharing, grant.choice


def _current(row_id, *, shared_synth=False, synth_id=None, requester_id=None, choice=WITH):
    """``choice`` limits the company's connection further, as for the synth a definition was built for."""
    store = get_connection_store()
    if store is None:
        raise ServiceConnectionUnavailable("removed")
    with store.transaction() as db:
        row = db.get(ServiceConnectionRow, row_id)
        if row is None:
            raise ServiceConnectionUnavailable("removed")
        if synth_id is not None:
            sharing, choice = check_synth_grant(db, row, synth_id, requester_id)
            shared_synth = sharing == "shared"
        definition = _build(store, db, row, shared_synth=shared_synth, choice=choice)
        definition._synth_id = synth_id
        return definition


def current_personal_definition(instance_id, requester_id, row_id):
    definition = _current(row_id, synth_id=instance_id, requester_id=requester_id)
    if not definition.enabled:
        from deerflow.mcp.service_credentials import _read

        _read(definition, None, requester_id)
        raise ServiceConnectionUnavailable("account-off")
    return definition


def key_headers(entry, values):
    fields = entry.key_fields or ()
    if not fields or not isinstance(values, dict) or values.keys() != {field.name for field in fields}:
        raise ValueError("Incorrect connection fields.")
    result = {}
    for item in fields:
        value = values[item.name]
        if not isinstance(value, str) or not 1 <= len(value) <= 2000 or illegal_header_value_reason(item.prefix + value):
            raise ValueError("Invalid connection field.")
        result[item.header] = item.prefix + value
    return result


@dataclass(repr=False)
class _Discovery:
    definition: StoredConnectionDefinition
    headers: dict = field(repr=False)
    names: list = field(default_factory=list)
    marks: dict = field(default_factory=dict)  # What the service itself says of each tool.
    presentations: dict = field(default_factory=dict)


_discovery: ContextVar[_Discovery | None] = ContextVar("service_discovery", default=None)


def review_listing(listing, complete):
    admission = _discovery.get()
    if admission is None:
        return
    from deerflow.mcp.tool_reviews import presentations

    definition = admission.definition
    catalogue = definition.store_for_use().catalog
    data = definition.service_connection
    entry = catalogue.entry(data["service_id"], "own")
    if entry and entry.mcp_url == definition.url:
        admission.presentations = presentations(catalogue, entry, listing, complete, data["allowed_tools"])


def prepare_service_client(definition, connection):
    """Attach headers only while opening discovery. Returned tools retain no initial credential."""
    admission = _discovery.get()
    if not admission or admission.definition is not definition:
        raise ServiceConnectionUnavailable("changed")

    public_factory = connection["httpx_client_factory"]

    def restricted(headers=None, timeout=None, auth=None):
        active = _discovery.get()
        if active and active.definition is definition:
            headers = apply_header_overrides(headers, active.headers)
        client = public_factory(headers=headers, timeout=timeout, auth=auth)
        if active and active.definition is definition:
            client.review_listing = review_listing
        return client

    connection["httpx_client_factory"] = restricted


_MARKS = ("readOnlyHint", "destructiveHint", "openWorldHint")
# The names the log has shown, by service and kind. A service may invent new ones without end.
_shown: dict[tuple[str, str], set[str]] = {}
_SHOWN_MOST = 1000
_NAMES_IN_A_LINE = 20


def compare_tools(definition, names, marks):
    """How the service's tools differ from the provider's lists, or None where it sorts none. The marks decide nothing."""
    entry = definition.store_for_use().catalog.entry(definition.service_connection["service_id"], "own")
    if not entry or not entry.actions:
        return None
    critical, ordinary = entry.actions.critical, entry.actions.ordinary
    offered = dict.fromkeys(names or ())
    return {
        "tools_unsorted": [name for name in offered if name not in critical and name not in ordinary],
        "tools_gone": [name for name in (*critical, *ordinary) if name not in offered],
        "tools_marked_otherwise": [name for name in offered if (name in ordinary and marks[name] & {"destructiveHint", "openWorldHint"}) or (name in critical and "readOnlyHint" in marks[name])],
    }


def _tell_differences(definition, names, marks):
    """The log names each tool once, until the next start."""
    found = compare_tools(definition, names, marks) or {}
    service = definition.service_connection["service_id"]
    for kind, text in (("tools_unsorted", "offers tools that the pack does not sort, so they count as critical"), ("tools_gone", "one account's list lacks tools that the pack sorts")):
        with _cache_lock:
            shown = _shown.setdefault((service, kind), set())
            new = [name for name in found.get(kind, ()) if name not in shown][: max(0, _SHOWN_MOST - len(shown))]
            shown.update(new)
        if new:
            named = [name for name in new if len(name) <= 128 and TOOL_NAME.fullmatch(name)][:_NAMES_IN_A_LINE]
            more = len(new) - len(named)
            logger.warning("connections: %s: %s: %s", service, text, ", ".join(named) + (f"{' and ' if named else ''}{more} more" if more else ""))


def include_service_tool(definition, original_name, tool):
    data = definition.service_connection
    admission = _discovery.get()
    if admission and admission.definition is definition:
        admission.names.append(original_name)
        admission.marks[original_name] = {mark for mark in _MARKS if (tool.metadata or {}).get(mark) is True}
    if data["allowed_tools"] is not None and original_name not in data["allowed_tools"]:
        return False
    if admission and admission.definition is definition and (presentation := admission.presentations.get(original_name)):
        presentation.apply(tool)
    name = data["label"].rsplit(" (", 1)[0]
    prefix = "Your" if data["scope"] == "personal" else "Company"
    tool.description = f"{prefix} {name}: {tool.description or ''}"
    return True


def service_connection_interceptor(definition):
    async def intercept(request, handler):
        from deerflow.mcp.call_outcome import CallOutcomeUnknown
        from deerflow.mcp.service_credentials import authorized_operation
        from deerflow.runtime.user_context import resolve_runtime_user_id

        execution = None
        owner = resolve_runtime_user_id(request.runtime)
        if definition._synth_id:
            from deerflow.agent_instances.connection_tools import personal_call_execution

            execution = personal_call_execution.get()
            if execution is None or execution.instance.id != definition._synth_id or execution.requester.kind != "human" or execution.connection_origin is None or execution.connection_origin.kind != "message":
                raise ServiceConnectionUnavailable("not-requester")
            owner = execution.requester.subject_id

        async def send(headers):
            if execution is not None:
                # A refresh can yield to removal of a participant or their grant.
                await execution.validate()
                latest = await asyncio.to_thread(current_personal_definition, execution.instance.id, owner, definition.service_connection["connection_id"])
                if latest != definition:
                    raise ServiceConnectionUnavailable("changed")
            outgoing = request.override(headers=apply_header_overrides(request.headers, headers))
            with authorized_request(definition, outgoing):
                return await handler(outgoing)

        try:
            return await authorized_operation(definition, send, tool=request.name, user_id=owner)
        except (ServiceConnectionUnavailable, CallOutcomeUnknown):
            raise
        except Exception as exc:
            if _discovery_reason(exc) in {"unreachable", "timeout", "address-not-public"}:
                raise ServiceConnectionUnavailable("unreachable") from None
            raise

    return intercept


async def _list_tools(definition, headers):
    from deerflow.mcp.tools import get_mcp_tools_by_server
    from deerflow.mcp.wire import listing_ceiling

    name = _name(definition)
    admission = _Discovery(definition, headers)
    token = _discovery.set(admission)
    ceiling = listing_ceiling.set(DISCOVERY_SECONDS)
    try:
        config = ExtensionsConfig(mcpServers={name: definition})
        grouped = await get_mcp_tools_by_server(config, server_names={name}, raise_on_error=True)
        if name not in grouped:
            raise ServiceConnectionUnavailable("unreachable")
        _tell_differences(definition, admission.names, admission.marks)
        return grouped[name].tools, admission.names, admission.marks
    finally:
        listing_ceiling.reset(ceiling)
        _discovery.reset(token)
        admission.headers = {}


async def discover_service_connection(name, *, expected_definition, fresh=False):
    from deerflow.mcp.cache import CompanyServerTools
    from deerflow.mcp.service_credentials import authorized_operation

    if not isinstance(expected_definition, StoredConnectionDefinition) or expected_definition._generation != _generation:
        return CompanyServerTools(reason="changed")
    cached = None
    try:
        async with asyncio.timeout(DISCOVERY_SECONDS):
            data = expected_definition.service_connection
            definition = await asyncio.to_thread(
                _current, data["connection_id"], shared_synth=expected_definition._shared_synth, synth_id=expected_definition._synth_id, requester_id=data["owner_user_id"], choice=expected_definition._choice
            )
            if name != _name(definition) or definition != expected_definition:
                return CompanyServerTools(reason="changed")
            if not definition.enabled:
                if data["unusable"] in ("needs-reconnect", *KEPT_REASONS):
                    from deerflow.mcp.service_credentials import _read

                    await asyncio.to_thread(_read, definition, None, None)
                raise ServiceConnectionUnavailable(data["unusable"] or "account-off", service=data["label"].rsplit(" (", 1)[0])
            cache_key = (definition._generation, definition._connected_at, definition.model_dump_json(), definition._shared_synth, definition._synth_id)
            with _cache_lock:
                cached = _cache.get(cache_key)
                if not fresh and cached and time.monotonic() < cached[0]:
                    _cache.move_to_end(cache_key)
                    return cached[1]

            async def discover(headers):
                from deerflow.mcp.service_questions import catalogue_account

                if catalogue_account.get() != (data["connection_id"], definition._connected_at):
                    raise ServiceConnectionUnavailable("changed")
                return await _list_tools(definition, headers)

            tools, names, _ = await authorized_operation(definition, discover, deadline=time.monotonic() + DISCOVERY_SECONDS)
            latest = await asyncio.to_thread(_current, data["connection_id"], shared_synth=definition._shared_synth, synth_id=definition._synth_id, requester_id=data["owner_user_id"], choice=definition._choice)
            if latest != definition:
                return CompanyServerTools(reason="changed")
            result = CompanyServerTools(tools=tools, definition=definition, names=tuple(names))
            with _cache_lock:
                if definition._generation != _generation:
                    return CompanyServerTools(reason="changed")
                _cache[cache_key] = (time.monotonic() + _CACHE_SECONDS, result)
                _cache.move_to_end(cache_key)
                if len(_cache) > 256:
                    _cache.popitem(last=False)
            return result
    except TimeoutError:
        denied = ServiceConnectionUnavailable("busy", service=expected_definition.service_connection["label"].rsplit(" (", 1)[0])
        return CompanyServerTools(reason=denied.reason, unavailable=denied)
    except ServiceConnectionUnavailable as exc:
        exc.__context__ = exc.__cause__ = None
        return CompanyServerTools(reason=exc.reason, unavailable=exc.with_traceback(None))
    except Exception as exc:
        return CompanyServerTools(reason=await _listing_failure(exc, expected_definition, listed_before=cached is not None))


async def probe_service_key(service_id, values, *, while_off=False):
    """List names before saving a typed company credential. A probe cannot publish callable tools."""
    store = get_connection_store()
    if store is None:
        raise ServiceConnectionUnavailable("removed")
    entry = store.catalog.entry(service_id)
    if entry is None or entry.kinds.company != "key":
        raise ServiceConnectionUnavailable("no-longer-offered")

    def enabled():
        with store.transaction() as db:
            switch = db.get(ConnectionServiceRow, service_id)
            return store.cipher is not None and (while_off or switch is not None and switch.enabled)

    if not await asyncio.to_thread(enabled):
        raise ServiceConnectionUnavailable("switched-off")
    headers = key_headers(entry, values)
    data = dict(connection_id=None, service_id=service_id, scope="company", owner_user_id=None, allowed_tools=None, label=entry.name + " (company)", unusable=None)
    definition = StoredConnectionDefinition(type="http", url=entry.mcp_url, personal_public_network=True, service_connection=data)
    definition.bind(store)
    forms.forget({"url": entry.mcp_url})  # A check asks anew.
    try:
        async with asyncio.timeout(DISCOVERY_SECONDS):
            _, names, _ = await _list_tools(definition, headers)
            return names
    except Exception as exc:
        reason = "refused" if http_status_of(exc) in (401, 403) else _discovery_reason(exc)
        raise ServiceConnectionUnavailable(reason) from None


def _report_description_differences(definition, names):
    service = definition.service_connection["service_id"]
    catalogue = definition.store_for_use().catalog
    descriptions = catalogue.descriptions.get(service)
    if descriptions is None or catalogue.entry(service) is None:
        return
    if names is None:
        logger.warning("connections: %s: cannot compare tool descriptions, listing unavailable", service)
        return
    offered = set(names)
    for label, difference in (("tool descriptions missing for", offered - descriptions.tools.keys()), ("described tools absent", descriptions.tools.keys() - offered)):
        if difference:
            safe = sorted(name for name in difference if len(name) <= 128 and TOOL_NAME.fullmatch(name))[:_NAMES_IN_A_LINE]
            more = len(difference) - len(safe)
            logger.warning("connections: %s: %s: %s", service, label, ", ".join(safe + ([f"{more} more"] if more else [])))


async def probe_connection(row_id, *, verification=False):
    """Fresh Check. A successful, version-fenced tool listing can restore a saved connection."""
    from deerflow.mcp.service_credentials import authorized_operation

    names = marks = problem = None
    try:
        async with asyncio.timeout(DISCOVERY_SECONDS):
            deadline = time.monotonic() + DISCOVERY_SECONDS
            definition = await asyncio.to_thread(_current, row_id)
            unusable = definition.service_connection["unusable"]
            if unusable not in (None, "needs-reconnect"):
                raise ServiceConnectionUnavailable("no-longer-offered" if unusable in CHOICE_PROBLEMS else unusable)
            definition = definition.model_copy(update={"enabled": True})
            forms.forget({"url": definition.url})  # A check asks anew.

            async def discover(headers):
                return await _list_tools(definition, headers)

            _, names, marks = await authorized_operation(definition, discover, check=True, deadline=deadline)
    except ConnectionNeedsReconnect:
        pass
    except ServiceConnectionUnavailable as exc:
        if exc.reason == "busy":
            problem = "timeout"
        elif exc.reason in ("changed", *KEPT_REASONS):
            pass  # Return the current generation’s state, discarding the stale listing.
        elif exc.reason == "sign-in-unreachable":
            problem = exc.reason
        elif exc.reason in ("unreachable", "bad-token-format"):
            problem = "unreachable"
        else:
            raise
    except Exception as exc:
        reason = _discovery_reason(exc)
        if http_status_of(exc) == 403:
            problem = "refused"
        else:
            problem = reason if reason in ("timeout", "not-mcp") else "unreachable"
    latest = await asyncio.to_thread(_current, row_id)
    current = latest.service_connection["unusable"]
    if current in CHOICE_PROBLEMS:
        current = "no-longer-offered"
    if current not in (None, "needs-reconnect", *KEPT_REASONS):
        raise ServiceConnectionUnavailable(current)
    result = dict(state=current or "connected", tool_count=len(names) if names is not None else None, problem=problem)
    if verification:
        result["tool_names"] = names
        _report_description_differences(latest, names)
        if (found := compare_tools(latest, names, marks)) is not None:
            result.update(found if names is not None else dict.fromkeys(found))
    return result


def _not_working(store, db, owner_user_id):
    """The unusable connections of enabled services this person can have: name, scope, whether a new sign-in is needed, and what is said where the person can do something."""
    from deerflow.mcp.service_credentials import _needs, _private

    rows = db.scalars(select(ServiceConnectionRow).where(or_(ServiceConnectionRow.scope == "company", ServiceConnectionRow.owner_user_id == owner_user_id)))
    for row in rows:
        definition = _build(store, db, row)
        data = definition.service_connection
        if data["unusable"] not in ("needs-reconnect", *KEPT_REASONS) or not account_active(db, row.owner_user_id):
            continue
        service = store.catalog.entry(row.service_id, "own")
        if data["unusable"] == "app-unavailable":
            yield service.name, row.scope, row.state != "connected", None
            continue
        if data["unusable"] in CHOICE_PROBLEMS:
            yield service.name, row.scope, False, None
            continue
        if data["unusable"] == "private-not-allowed":
            yield service.name, row.scope, False, ServiceConnectionUnavailable("private-not-allowed", guidance=_private(store, db, row, service, owner_user_id))
            continue
        entry = store.catalog.with_origin(service, row.client_origin)
        reason = row.state_reason
        if data.get("app_lost"):
            reason = "client-replaced"
        elif credentials_unreadable(store, db, row, entry):
            reason = "secret-unreadable"
        elif hosts_changed(row.issued_hosts, connection_hosts(entry)):
            reason = "service-moved"
        yield service.name, row.scope, True, _needs(store, db, definition, row, service, reason, owner_user_id)


def needing_reconnect(owner_user_id):
    """Enabled services whose unusable credentials should be named to this requester's ordinary run."""
    store = get_connection_store()
    if store is None or store.cipher is None:
        return []
    with store.transaction() as db:
        return sorted((name, scope, detail.ask_admin) for name, scope, _, detail in _not_working(store, db, owner_user_id) if detail and detail.reason == "needs-reconnect" and detail.ask is None)


def connections_not_available(owner_user_id):
    """The ones only the provider can help with now, whether each needs a new sign-in afterwards; the private accounts
    that are not allowed, with what this person reads about each; and whom this person asks about the first."""
    store = get_connection_store()
    if store is None or store.cipher is None:
        return [], [], None
    with store.transaction() as db:
        unavailable, private = [], []
        for name, scope, sign_in, detail in _not_working(store, db, owner_user_id):
            if detail and detail.reason == "private-not-allowed":
                private.append((name, scope, detail.guidance))
            elif detail is None or detail.ask is not None:
                unavailable.append((name, scope, sign_in))
        return sorted(unavailable), sorted(private), whom_to_ask(store, holds_admin_role(db, db.get(UserRow, owner_user_id)))
