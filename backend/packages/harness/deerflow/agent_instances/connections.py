"""Company connection grants belong to an instance, independently of its adopted brief."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlsplit

from deerflow.agent_instances.contract import CHOICE_PROBLEMS, KEPT_REASONS, AgentConflict, Refusal
from deerflow.capabilities.runtime import installation_id
from deerflow.config import synth_start
from deerflow.config.extensions_config import (
    ExtensionsConfig,
    McpServerConfig,
    atomic_write_extensions_config,
    extensions_config_file_lock,
    extensions_config_write_lock,
    normalize_mcp_transport_alias,
    read_raw_extensions_config,
    validate_raw_extensions_config,
)
from deerflow.persistence.service_connections.model import WITH, WITHOUT, ServiceConnectionRow

BINDING_SECRET = "instance_binding_secret"
# A connection that does not work now may be switched on for a synth: it can work again.
_CAN_GIVE = {None, "switched-off", "needs-reconnect", *KEPT_REASONS}


def _conflict(reason):
    return AgentConflict("Company connection is unavailable.", reason=reason)


def binding_id(definition):
    metadata = definition.get("capability")
    secret = metadata.get(BINDING_SECRET) if isinstance(metadata, dict) else None
    if isinstance(secret, str) and re.fullmatch("(?:adopted:)?[0-9a-f]{64}", secret):
        return hashlib.sha256(secret.encode("ascii")).hexdigest()
    return None


def catalogue_binding_secret(row_id):
    """Reconnect preserves the stored connection's id, while a new connection receives its own binding."""
    return hashlib.sha256(f"hartmesh-service-connection:{row_id}".encode("ascii")).hexdigest()


def catalogue_binding(row_id):
    return binding_id({"capability": {BINDING_SECRET: catalogue_binding_secret(row_id)}})


def catalogue_recipients(raw, row_id):
    """The synths the company's connection is switched on for, each with its owner's choice."""
    key = catalogue_binding(row_id)
    agents = _object(_object(raw, "agentConnections"), "agents")
    return {instance: grants[key].get("choice", WITH) for instance, grants in agents.items() if isinstance(grants, dict) and _known_grant(grants.get(key), chosen=True)}


def preserve_registry_bindings(previous_servers, servers):
    """Preserve the registry-owned field on edits. Discard a client-supplied value on create."""
    if not isinstance(previous_servers, dict) or not isinstance(servers, dict):
        raise ValueError("The MCP server registry must be an object")
    for name, candidate in servers.items():
        if not isinstance(candidate, dict):
            continue  # The configuration validator diagnoses the definition.
        previous = previous_servers.get(name)
        previous_meta = previous.get("capability") if isinstance(previous, dict) else None
        target = candidate.get("capability")
        if isinstance(target, dict):
            target.pop(BINDING_SECRET, None)
        if isinstance(previous_meta, dict):
            # A client may omit the host's catalog identity or binding on edit.
            keep = {k: previous_meta[k] for k in ("id", BINDING_SECRET) if k in previous_meta}
            if keep:
                if not isinstance(target, dict):
                    target = dict(previous_meta)
                    candidate["capability"] = target
                target.update(keep)
        elif name not in previous_servers and normalize_mcp_transport_alias(candidate).get("type") in {"http", "sse"}:
            target = candidate.setdefault("capability", {})
            if not isinstance(target, dict):
                raise ValueError("Remote connection installation metadata must be an object")
            target[BINDING_SECRET] = secrets.token_hex(32)


def sdk_server_definitions(config):
    servers = {name: server.model_dump() for name, server in config.mcp_servers.items()}
    for definition in servers.values():
        metadata = definition.get("capability")
        if isinstance(metadata, dict):
            metadata.pop(BINDING_SECRET, None)
    return servers


def _reason(server):
    if server.type not in {"http", "sse"}:
        return "not-remote"
    try:
        address = urlsplit(server.url or "")
        if address.scheme not in {"http", "https"} or not address.hostname or address.username is not None or address.password is not None or address.fragment or any(c.isspace() for c in server.url):
            return "not-available"
        _ = address.port
    except ValueError:
        return "not-available"
    if server.user_auth and server.user_auth.enabled:
        return "per-person-credentials"
    if server.headers_from_context and server.headers_from_context.enabled:
        return "per-request-credentials"
    if server.agent_auth:
        return "agent-credential"
    if server.task_toolsets:
        return "long-running"
    if not server.enabled:
        return "switched-off"
    return None


def _known_grant(value, *, chosen=False):
    """``chosen``: for the company's account at a service, whose switch may keep a choice. It is on whatever that says;
    a choice nobody can read gives nothing."""
    if not isinstance(value, dict) or set(value).difference({"choice"} if chosen else ()) != {"given_by", "given_at"}:
        return False
    if not isinstance(value["given_by"], str) or not value["given_by"] or not isinstance(value["given_at"], str):
        return False
    try:
        return datetime.fromisoformat(value["given_at"]).tzinfo is not None
    except ValueError:
        return False


def _readable(choice):
    return choice if choice in (WITH, WITHOUT) else None


def _object(parent, key, *, create=False):
    if not isinstance(parent, dict):
        return {}
    if key not in parent and create:
        parent[key] = {}
    result = parent.get(key, {})
    if not isinstance(result, dict):
        if create:
            raise _conflict("not-available")
        return {}
    return result


def _grants(raw, instance, *, create=False):
    return _object(_object(_object(raw, "agentConnections", create=create), "agents", create=create), instance, create=create)


@dataclass(frozen=True)
class CompanyConnection:
    name: str
    selector: str
    binding: str | None
    reason: str | None
    server: McpServerConfig = field(repr=False)
    stored: dict = field(repr=False)
    catalogue: dict | None = field(default=None, repr=False)


def _selector(name, identity, binding):
    return hashlib.sha256(json.dumps([name, identity, binding], ensure_ascii=True).encode()).hexdigest()


def _stored_company_definitions(raw, instance=None):
    """``instance``: with what the synth's owner leaves of each. An entry without a choice is from before there was one."""
    from deerflow.mcp.service_connections import stored_definitions

    choices = {binding: record["choice"] for binding, record in _grants(raw, instance).items() if _known_grant(record, chosen=True) and "choice" in record} if instance else None
    try:
        return stored_definitions(synth_id=instance, synth_choices=choices)
    except Refusal as exc:
        if exc.reason != "sign-in-unavailable":
            raise
        # Existing by-address grants have no database dependency.
        return {}


def _connections(raw, instance=None, *, include_stored=True):
    servers = _object(raw, "mcpServers")
    try:
        effective = validate_raw_extensions_config(raw).mcp_servers
    except (ValueError, TypeError):
        raise _conflict("not-available") from None
    catalogue = {name: item for name, item in (_stored_company_definitions(raw, instance) if include_stored else {}).items() if name not in servers}
    effective = {**effective, **catalogue}
    servers = {**servers, **{name: definition.model_dump() for name, definition in catalogue.items()}}
    identities = {name: installation_id(name, definition) for name, definition in servers.items()}
    counts = Counter(identities.values())
    bindings = {name: binding_id(definition) for name, definition in servers.items()}
    binding_counts = Counter(bindings.values())
    for name, definition in servers.items():
        identity = identities[name]
        binding = bindings[name]
        selector = _selector(name, identity, binding)
        data = catalogue[name].service_connection if name in catalogue else None
        reason = (data and data["unusable"]) or _reason(effective[name])
        metadata = definition.get("capability", {})
        if not isinstance(metadata, dict) or (BINDING_SECRET in metadata and not binding) or ("id" in metadata and (not isinstance(metadata["id"], str) or not metadata["id"].strip())):
            reason = "not-available"
        elif counts[identity] != 1 or (binding and binding_counts[binding] != 1):
            reason = "ambiguous"
        yield CompanyConnection(name, selector, binding, reason, effective[name], definition, data)


def _current():
    try:
        path = ExtensionsConfig.resolve_config_path()
        return read_raw_extensions_config(path) if path else {}
    except (OSError, ValueError, RuntimeError):
        raise _conflict("not-available") from None


def granted_connections(instance):
    """Read the current file strictly. Only a valid, enabled, uniquely bound grant is usable.

    One that lost its app, whose private account is not allowed, or whose choice
    cannot be applied is listed too, with its reason: the synth says so, and it
    gives no tools.
    """
    raw = _current()
    entries = _grants(raw, instance)
    return [item for item in _connections(raw, instance) if item.binding and (not item.reason or (item.catalogue or {}).get("app_lost")) and _known_grant(entries.get(item.binding), chosen=bool(item.catalogue))]


def given_choice(instance, row_id):
    """What the synth's owner leaves of the company's connection, as the file has it now. Refused once it is not given."""
    record = _grants(_current(), instance).get(catalogue_binding(row_id))
    if not _known_grant(record, chosen=True):
        raise _conflict("not-given")
    return record.get("choice", WITH)


def list_connections(instance, *, manager, administrator=False):
    """The company connections as one person sees them: ``manager`` is True for the synth's owner,
    who sees every connection and its switch; everyone else sees only the ones switched on."""
    from deerflow.mcp.service_catalog import current_service_catalog
    from deerflow.mcp.service_connections import choice_shown

    catalogue = current_service_catalog()
    raw = _current()
    entries = _grants(raw, instance)
    result = []
    items = list(_connections(raw, instance))
    labels, companys = {}, {}
    chosen = synth_start.SYNTH_START_READY
    if manager and administrator or chosen:
        row_ids = [item.catalogue["connection_id"] for item in items if item.catalogue]
        if row_ids:
            from sqlalchemy import select

            from deerflow.mcp.service_connections import get_connection_store

            store = get_connection_store()
            if store:
                with store.transaction() as db:
                    row = ServiceConnectionRow
                    rows = db.execute(select(row.id, row.account_label, row.choice).where(row.scope == "company", row.id.in_(row_ids))).all()
                labels = {row.id: row.account_label for row in rows} if manager and administrator else {}
                companys = {row.id: row.choice for row in rows}
    for item in items:
        record = entries.get(item.binding)
        given = item.binding is not None and _known_grant(record, chosen=bool(item.catalogue))
        if not manager and (not given or item.reason):
            continue
        view = {"name": item.name, "service_name": item.catalogue["label"].removesuffix(" (company)") if item.catalogue else None}
        service_id = item.catalogue["service_id"] if item.catalogue else None
        service = catalogue.entry(service_id) if service_id else None
        view.update(picture=catalogue.picture_url(service_id) if service_id else None, glyph=service.display.glyph if service else None)
        saved = [companys[item.catalogue["connection_id"]]] if item.catalogue and item.catalogue["connection_id"] in companys else []
        if given:
            saved.append(record.get("choice", WITH))
        if chosen and item.catalogue and choice_shown(service, *saved):
            words = service.display.choices if service and service.actions else None
            # The owner's and the company's; the stricter of the two holds. One that nobody can read is not shown.
            view.update(
                choice=_readable(record.get("choice", WITH)) if given else None,
                company_choice=_readable(companys.get(item.catalogue["connection_id"])),
                choices=words.model_dump(by_alias=True) if words else None,
            )
        if manager:
            note = service.display.limit_notes.get("company") if service else None
            try:
                # The address in use: the stored text can be the name of a variable. The rest of it stays here.
                host = urlsplit(item.server.url or "").hostname or ""
            except ValueError:
                host = ""
            view.update(
                host=host,
                limited=bool(service and service.tools.company is not None),
                limit_note=note.model_dump() if note else None,
                # For the reader, from the catalogue. The model reads ``description`` below.
                service_description=service.description.model_dump() if service else None,
                id=item.selector,
                service_id=item.catalogue["service_id"] if item.catalogue else None,
                account_label=labels.get(item.catalogue["connection_id"]) if item.catalogue else None,
                description=item.stored.get("description") or "",
                given=given,
                given_at=record["given_at"] if given else None,
                given_by=record["given_by"] if given else None,
                can_give=item.reason in _CAN_GIVE,
                # Nobody repairs a choice that cannot be applied, but it can be switched off or chosen anew.
                reason="no-longer-offered" if item.reason in CHOICE_PROBLEMS else item.reason,
            )
        result.append(view)
    return result


def connection_recipients(raw):
    """Project grants for a current connection. The caller filters deleted instances."""
    agents = _object(_object(raw, "agentConnections"), "agents")
    names = {item.binding: item.name for item in _connections(raw, include_stored=False) if item.binding and item.reason != "ambiguous"}
    recipients = {}
    for instance_id, entries in agents.items():
        if isinstance(entries, dict):
            for binding, record in entries.items():
                if binding in names and _known_grant(record):
                    recipients.setdefault(names[binding], set()).add(instance_id)
    return recipients


def _service_name(item):
    return item.catalogue["label"].removesuffix(" (company)") if item.catalogue else item.name


def _entry_with_choice(target):
    """The service of the company's account while its tools are sorted, or None: then there is nothing to choose."""
    from deerflow.mcp.service_connections import get_connection_store

    store = get_connection_store() if target.catalogue else None
    entry = store and store.catalog.entry(target.catalogue["service_id"], "own")
    return entry if entry and entry.actions else None


def _check_choice(target, choice, *, there):
    """``there``: whether there is anything to choose."""
    if not there:
        raise AgentConflict(f"There is nothing to choose for {_service_name(target)} right now.", reason="no-choice")
    if choice == WITH and target.server._choice != WITH:
        raise AgentConflict("Not with the company's account. An administrator can change that.", reason="company-choice")


def _first_choice(target):
    """What a switch begins with when none is named: never more than the company leaves, and less where the tools are sorted."""
    return WITH if target.server._choice == WITH and _entry_with_choice(target) is None else WITHOUT


def _change(instance, selector, edit):
    """Under the lock of the file. ``edit`` gets its content and the connection, or None, and says whether to save.

    Returns the company's service and what the owner now leaves of it, or None where the switch is off or has no choice.

    The connection is judged without this synth's own choice, which may be what has to be repaired.
    """
    try:
        file = ExtensionsConfig.resolve_config_path()
    except (OSError, ValueError, RuntimeError):
        raise _conflict("not-available") from None
    if not file:
        raise _conflict("removed")
    with extensions_config_write_lock, extensions_config_file_lock(file):
        try:
            raw = read_raw_extensions_config(file)
        except (OSError, ValueError, RuntimeError):
            raise _conflict("not-available") from None
        target = None
        for item in _connections(raw):
            if item.selector == selector:
                target = item
                break
            # Concurrent requests may both have selected a legacy row before its
            # first grant. Its adoption receipt is never minted by a create.
            metadata = item.stored.get("capability")
            secret = metadata.get(BINDING_SECRET) if isinstance(metadata, dict) else None
            if item.binding and isinstance(secret, str) and secret.startswith("adopted:") and _selector(item.name, installation_id(item.name, item.stored), None) == selector:
                target = item
                break
        if edit(raw, target):
            validate_raw_extensions_config(raw)
            atomic_write_extensions_config(file, raw)
        if not synth_start.SYNTH_START_READY or target is None or not target.catalogue:
            return None
        from deerflow.mcp.service_connections import get_connection_store

        record = _grants(raw, instance).get(target.binding)
        store = get_connection_store()
        entry = store and store.catalog.entry(target.catalogue["service_id"], "own")
        return (entry, record.get("choice", WITH)) if entry and record else None


def change_grant(instance, selector, actor_id, *, give, choice=None):
    """The caller is the synth's owner and keeps that through this locked change.

    A ``choice`` that is named replaces the saved one; without one, a switch that is on stays as it is.
    """

    def edit(raw, target):
        if target is None:
            if not give:
                return False
            raise _conflict("removed")
        entries = _grants(raw, instance, create=give)
        key = target.binding
        if not give:
            return entries.pop(key, None) is not None
        if target.reason not in _CAN_GIVE:
            raise _conflict(target.reason)
        named = choice if synth_start.SYNTH_START_READY else None
        if named is not None:
            # The provider may have taken the lists back since the owner chose: it is kept, and never turns into everything.
            _check_choice(target, named, there=target.catalogue)
        if key is None:
            metadata = target.stored.setdefault("capability", {})
            if not isinstance(metadata, dict) or BINDING_SECRET in metadata:
                raise _conflict("not-available")
            metadata[BINDING_SECRET] = "adopted:" + secrets.token_hex(32)
            key = binding_id(target.stored)
        if key in entries:
            if not _known_grant(entries[key], chosen=bool(target.catalogue)):
                raise _conflict("not-available")
            if named is None or entries[key].get("choice") == named:
                return False
            entries[key]["choice"] = named
            return True
        entries[key] = {"given_by": actor_id, "given_at": datetime.now(UTC).isoformat()}
        if target.catalogue and synth_start.SYNTH_START_READY:
            entries[key]["choice"] = named or _first_choice(target)
        return True

    return _change(instance, selector, edit)


def choose_for_grant(instance, selector, choice, *, synth_name):
    """Change what the synth may do with a company connection that is switched on for it; it never switches one on."""

    def edit(raw, target):
        if target is None:
            raise _conflict("removed")
        _check_choice(target, choice, there=_entry_with_choice(target))
        record = _grants(raw, instance).get(target.binding)
        if not _known_grant(record, chosen=True):
            raise AgentConflict(f"{_service_name(target)} is switched off for {synth_name}. Switch it on first.", reason="not-switched-on")
        if record.get("choice") == choice:
            return False
        record["choice"] = choice
        return True

    return _change(instance, selector, edit)


def current_grant(instance, binding):
    """Resolve one issued grant from current on-disk state, with a fixed refusal reason."""
    raw = _current()
    if not binding:
        raise _conflict("removed")
    matches = [item for item in _connections(raw, instance) if item.binding == binding]
    if not matches:
        raise _conflict("removed")
    if len(matches) != 1:
        raise _conflict("ambiguous")
    item = matches[0]
    if not _known_grant(_grants(raw, instance).get(binding), chosen=bool(item.catalogue)):
        raise _conflict("not-given")
    if item.reason in KEPT_REASONS and item.catalogue:
        from deerflow.mcp.service_credentials import _read

        _read(item.server, None, None)  # It refuses, and says what the person who asks can do.
    if item.reason is not None:
        raise _conflict(item.reason)
    return item
