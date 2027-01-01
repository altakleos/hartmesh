"""Installation setup, operator diagnostics and authorization-scoped views of connections."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import and_, create_engine, delete, event, func, inspect, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import sessionmaker

from app.connections.authority import lock_company_administrator
from app.connections.cipher import connections_cipher
from app.connections.sign_in_service import sign_in_service_report
from app.connections.store import ConnectionRefusal, ConnectionStore, Switching, unavailable
from app.gateway import first_page
from app.gateway.provider_keys.cipher import WrappingKeyInvalid
from deerflow.config import synth_start
from deerflow.config.channel_catalog import SHARED, installed, load_channels
from deerflow.config.extensions_config import ExtensionsConfig, read_raw_extensions_config
from deerflow.config.model_provider_catalog import load_providers
from deerflow.config.prompt_pack import read_prompts
from deerflow.config.search_catalog import load_searches
from deerflow.config.sign_in_service import SignInServiceSettings, missing_for_chat_app, return_address
from deerflow.mcp.service_catalog import ServiceEntry, configured_service_catalog
from deerflow.mcp.service_connections import app_reason, choice_problem, choice_shown, private_reason
from deerflow.mcp.service_host_binding import client_hosts, connection_hosts, hosts_changed
from deerflow.mcp.service_pack import pack_summary
from deerflow.mcp.theme_pack import load_themes
from deerflow.persistence.agents.sql import get_sync_sessionmaker
from deerflow.persistence.json_compat import dumps_json_safe
from deerflow.persistence.service_connections.model import WITH, WITHOUT, ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow
from deerflow.persistence.service_connections.sql import REMOVED_CLIENT_SECONDS, ServiceConnectionRepository
from deerflow.persistence.user.model import UserPreferenceRow
from deerflow.utils.time import coerce_iso

logger = logging.getLogger("app.connections")
_BLOCKED_SETUP = frozenset({"needed", "unreadable", "service-moved", "refused", "address-changed"})


def _iso(value):
    return coerce_iso(value) if value is not None else None


def _raw_extensions():
    path = ExtensionsConfig.resolve_config_path()
    return read_raw_extensions_config(path) if path else {}


def _unknown(identifier, *, client=False):
    operator = f"no client key {identifier} in this installation's list of services" if client else f"no service has the id {identifier} in this installation's list of services"
    return ConnectionRefusal("service-unknown", "This service is not on the list of services.", status=404, operator_message=operator)


def _insert(session, model):
    return (sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert)(model)


@dataclass
class _Snapshot:
    switches: dict = field(default_factory=dict)
    clients: dict = field(default_factory=dict)
    by_service: dict = field(default_factory=lambda: defaultdict(list))
    # These values describe the wrapping key used, never the cleartext.
    client_keys: dict = field(default_factory=dict)
    connection_keys: dict = field(default_factory=dict)
    # The provider's app by client key: the last word, or None where it is not there.
    app_states: dict = field(default_factory=dict)
    # The services where anybody has a connection made with the provider's app.
    provider_used: set = field(default_factory=set)
    # Whose app a new sign-in uses, by client key, and how many connections use the company's own beside the provider's.
    in_use: dict = field(default_factory=dict)
    own_connections: dict = field(default_factory=dict)
    # Where its private accounts are told apart: the decision, by whom and when, and how many are connected.
    private_accounts: dict = field(default_factory=dict)


def _key_state(value):
    if value is None:
        return "unreadable"
    return "previous" if value.under_previous else "current"


class ConnectionService:
    def __init__(
        self,
        store: ConnectionStore,
        *,
        verification: bool,
        return_address: str | None,
        secret: str,
        read_extensions: Callable,
        owned_engine=None,
        product_name=None,
        tenant_path=None,
        channel_verification=False,
        fallback_apps=frozenset(),
        model_verification=False,
        sign_in_settings=SignInServiceSettings(),
        chat_app_missing=(),
        provider_name=None,
    ):
        self.started = False  # ``startup`` runs after the migrations.
        self.sign_in_settings = sign_in_settings
        self.tasks = []  # What runs until the Gateway ends.
        self.chat_app_added = asyncio.Event()  # Wakes ``chat_leaving``.
        self.tenant_path = tenant_path
        self.catalog = store.catalog
        self.themes = load_themes(self.catalog.report.source)
        self.fallback_apps = fallback_apps
        self.channel_verification = channel_verification
        self.chat_app_missing = chat_app_missing
        self.channels = installed(str(self.catalog.report.source) if self.catalog.report.source else None, channel_verification, chat_app_missing)
        self.model_providers = load_providers(self.catalog.report.source, model_verification)
        self.searches = load_searches(self.catalog.report.source, model_verification)
        self.prompts = read_prompts(self.catalog.report.source)
        self.store = store
        store.return_address = return_address
        store.sign_in_settings = sign_in_settings
        store.provider_name = provider_name
        if product_name:
            store.product_name = product_name
        self._owned_engine = owned_engine
        self.verification = verification
        self.return_address = return_address
        self.secret = secret
        self.read_extensions = read_extensions
        self.reason = None
        if secret != "set":
            self.reason = "no-secret"
        elif store.sessions is None:
            self.reason = "no-database"
        elif not return_address:
            self.reason = "no-public-host"
        self._valid = {entry.id: entry for entry in self.catalog.valid_entries()}
        self._offered = {entry.id: entry for entry in self.catalog.entries()}
        self._siblings = defaultdict(list)
        for entry in self._valid.values():
            self._siblings[entry.client_key].append(entry)

    def provider_apps(self) -> list[str]:
        """Every provider's app that the sign-in service is asked about, of services and of chat apps."""
        return sorted({name for name in self.channels.shared if self.channels.shared_offered(name)}.union(self.store.provider_apps()))

    def close(self):
        if self._owned_engine is not None:
            self._owned_engine.dispose()

    def _snapshot(self, user_id=None, *, operator=False, company=True, service_id=None, administrator=False, session=None):
        """``administrator``: with what only an administrator's view shows."""
        if self.store.sessions is None:
            return _Snapshot()
        if session is None:
            with self.store.transaction() as read_session:
                result = self._snapshot(user_id, operator=operator, company=company, service_id=service_id, administrator=administrator, session=read_session)
                read_session.expunge_all()
                return result
        result = _Snapshot(
            switches={row.service_id: row for row in session.scalars(select(ConnectionServiceRow))},
            clients={row.client_key: row for row in session.scalars(select(ConnectionClientRow))},
            app_states={key: self.store.provider_app_state(session, entries[0]) for key, entries in self._siblings.items()},
            private_accounts=self._private_accounts(session, counted=administrator),
            provider_used=set(session.scalars(select(ServiceConnectionRow.service_id).where(ServiceConnectionRow.client_origin != "own").distinct())),
        )
        for key, entries in self._siblings.items():
            own = result.clients.get(key)
            result.in_use[key] = self.store.app_for_sign_in(session, entries[0], own)
            if administrator and own and result.app_states[key]:
                result.own_connections[key] = self._affected(session, entries, own.client_id, ServiceConnectionRow.state == "connected")
        connections = select(ServiceConnectionRow)
        if not operator:
            owned = (ServiceConnectionRow.scope == "personal") & (ServiceConnectionRow.owner_user_id == user_id)
            connections = connections.where(or_(owned, ServiceConnectionRow.scope == "company") if company else owned)
        if service_id is not None:
            connections = connections.where(ServiceConnectionRow.service_id == service_id)
        for row in session.scalars(connections):
            result.by_service[row.service_id].append(row)
            if self.store.cipher:
                result.connection_keys[row.id] = [_key_state(opened) for _, _, opened in self.store.inspect_credentials(row)]
        for client in result.clients.values():
            if client.client_secret_enc is not None and self.store.cipher:
                result.client_keys[client.client_key] = _key_state(self.store.inspect_client(client))
        return result

    def _private_accounts(self, session, *, counted):
        """The decision for each client whose private accounts are told apart. ``counted``: with how many are connected."""
        apart = {key: entries for key, entries in self._siblings.items() if self.store.work_account_claim(entries[0]) is not None}
        if not apart:
            return {}
        app, row = ProviderAppRow, ServiceConnectionRow
        decided = {key: (allowed, by, at) for key, allowed, by, at in session.execute(select(app.app, app.private_allowed, app.private_by, app.private_at))}
        numbers = {}
        if counted:
            numbers = dict(session.execute(select(row.service_id, func.count()).where(row.client_origin != "own", row.private_account.is_(True)).group_by(row.service_id)).tuples().all())
        result = {}
        for key, entries in apart.items():
            allowed, by, at = decided.get(key, (False, None, None))
            result[key] = {"allowed": allowed, "number": sum(numbers.get(entry.id, 0) for entry in entries), "by": by, "at": _iso(at)}
        return result

    def _setup_state(self, entry, snap):
        if entry is None or entry.client is None:
            return None
        row = snap.clients.get(entry.client_key)
        if entry.client == "registered":
            return "registered" if row else "registers"
        if self._sign_in_state(entry, snap):
            return "ready"
        if not row:
            return "needed"
        if snap.client_keys.get(entry.client_key) not in {"current", "previous"}:
            return "unreadable"
        if hosts_changed(row.issued_hosts, client_hosts(entry)):
            return "service-moved"
        if row.refused_at:
            return "refused"
        if row.redirect_uri != self.return_address:
            return "address-changed"
        return "ready"

    def _provider_state(self, entry, snap):
        """The last word on the provider's app, or None where it is not offered.

        An app that is stopped or ended is as good as none for a company that
        has none of its services on: it can set up its own.
        """
        state = snap.app_states.get(entry.client_key)
        switched_on = any(switch.enabled for sibling in self._siblings[entry.client_key] if (switch := snap.switches.get(sibling.id)))
        return state if state == "open" or switched_on else None

    def _sign_in_state(self, entry, snap):
        """The last word on the app a new sign-in uses, or None where that is not the provider's."""
        return self._provider_state(entry, snap) if entry is not None and snap.in_use.get(entry.client_key) == "provider" else None

    def _app_setup(self, entry, snap):
        """What an administrator decides by, where the provider's app is offered. ``own_connections`` still use the company's own."""
        state, shared = self._provider_state(entry, snap), self.catalog.client_display(entry.client_key).shared
        if state is None:
            return None
        return {
            "in_use": snap.in_use[entry.client_key],
            "state": state,
            "tested": shared.verified is not None,
            "trouble": _localized_dict(shared.trouble),
            "own_app": entry.client_key in snap.clients,
            "own_connections": snap.own_connections.get(entry.client_key, 0),
            **({"private_accounts": private} if (private := snap.private_accounts.get(entry.client_key)) else {}),
        }

    def _service_status(self, identifier, snap):
        if identifier not in self._valid:
            return "no-longer-offered"
        if not self._offered.get(identifier):
            return "unverified"
        switch = snap.switches.get(identifier)
        if not switch or not switch.enabled:
            return "off"
        return "being-set-up" if self._setup_state(self._valid[identifier], snap) in _BLOCKED_SETUP else "on"

    def _entry_of(self, row):
        """The service as the app of this connection uses it."""
        entry = self._offered.get(row.service_id)
        return self.catalog.with_origin(entry, row.client_origin) if entry else None

    def _state(self, row, snap):
        entry = self._entry_of(row)
        unreadable = "unreadable" in snap.connection_keys.get(row.id, ())
        if row.method == "sign-in" and entry and entry.client == "provided" and row.client_origin == "own":
            client = snap.clients.get(entry.client_key)
            unreadable |= bool(client and client.client_id == row.client_id and snap.client_keys.get(entry.client_key) == "unreadable")
        reason, state = row.state_reason, row.state
        if unreadable:
            reason, state = "secret-unreadable", "needs-reconnect"
        elif entry and hosts_changed(row.issued_hosts, connection_hosts(entry)):
            reason, state = "service-moved", "needs-reconnect"
        switch = snap.switches.get(row.service_id)
        service = self._offered.get(row.service_id)
        if service is None:
            state = "no-longer-offered"
        elif not switch or not switch.enabled:
            state = "switched-off"
        elif row.scope == "company" and (problem := choice_problem(row.choice, service)):
            state, reason = "no-longer-offered", problem
        elif lost := self._app_reason(service, row.client_origin, snap) or private_reason(row, snap.private_accounts.get(service.client_key, {}).get("allowed")):
            # Worked out here and never stored, so that nothing needs a repair when it can be used again.
            state, reason = lost, "client-replaced" if lost == "needs-reconnect" else lost
        elif state == "connected" and self._other_app(row, service, snap).get("app_removed") and row.access_expires_at <= time.time():
            # The next use would store the same.
            state, reason = "needs-reconnect", "client-replaced"
        return state, reason

    @staticmethod
    def _other_app(row, service, snap):
        """Whether signing in again moves the connection to another app: the one in use, where the provider's is there
        too, or whatever came after its own one, which is gone. Then it stops within the hour, except that a removal
        by the operator, or without the provider's app, cuts nothing short."""
        if row.method != "sign-in" or service is None or service.client != "provided":
            return {}
        key = service.client_key
        client = snap.clients.get(key)
        gone = row.client_origin == "own" and (client is None or client.client_id != row.client_id)
        # The end was set by the process that removed the app, whose clock may be a minute ahead of this one's.
        if gone and row.access_expires_at is not None and row.access_expires_at <= time.time() + REMOVED_CLIENT_SECONDS + 60:
            return {"other_app": True, "app_removed": True}
        return {"other_app": True} if snap.app_states.get(key) and row.client_origin != snap.in_use[key] else {}

    def _app_reason(self, service, origin, snap):
        key = service.client_key
        return app_reason(origin, snap.app_states.get(key), own_in_use=key in snap.clients and snap.in_use[key] == "own")

    def _service_setup(self, entry: ServiceEntry, snap):
        if entry.client is None:
            return None
        row = snap.clients.get(entry.client_key)
        scopes = list(dict.fromkeys(scope for sibling in self._siblings[entry.client_key] for scope in sibling.scopes))
        client_display = self.catalog.client_display(entry.client_key)
        return {
            "client_key": entry.client_key,
            "vendor": client_display.vendor or entry.name,
            "guide": client_display.guide.model_dump(mode="json") if client_display.guide else None,
            **({"client_id": row.client_id} if row and entry.client == "provided" else {}),
            "client": entry.client,
            "state": self._setup_state(entry, snap),
            "set_by": row.set_by if row and row.source != "registered" else None,
            "set_at": _iso(row.set_at) if row else None,
            "scopes": scopes,
            **({"app": app} if (app := self._app_setup(entry, snap)) else {}),
        }

    def _synth_counts(self, row):
        """The shared synths the company's connection is switched on for, and those among them that would lose something if the company allowed less."""
        from deerflow.agent_instances.connections import catalogue_recipients
        from deerflow.agent_instances.contract import SHARED as SHARED_SYNTH
        from deerflow.persistence.agent_instances.model import AgentInstanceRow

        raw = self.read_extensions()
        if not raw.get("agentConnections", {}).get("agents"):
            return 0, 0
        chosen = catalogue_recipients(raw, row.id)
        if not chosen:
            return 0, 0
        with self.store.transaction() as session:
            # An administrator is shown nothing of a private synth, not even that it uses a connection.
            shared = session.scalars(select(AgentInstanceRow.id).where(AgentInstanceRow.id.in_(chosen), AgentInstanceRow.status != "deleted", AgentInstanceRow.sharing == SHARED_SYNTH)).all()
        return len(shared), sum(chosen[synth] == WITH for synth in shared)

    def _connection_view(self, row, snap, administrator):
        is_company = row.scope == "company"
        state, reason = self._state(row, snap)
        # Everybody may know what the company's account may be used for. One that nobody can read is not shown.
        chosen = {"choice": row.choice if row.choice in (WITH, WITHOUT) else None} if is_company and synth_start.SYNTH_START_READY and choice_shown(self._offered.get(row.service_id), row.choice) else {}
        if is_company and not administrator:
            return {"state": state, **chosen} if state not in {"switched-off", "no-longer-offered"} else None
        entry = self._entry_of(row)
        service = self._offered.get(row.service_id)
        synths, losing = self._synth_counts(row) if is_company else (None, None)
        return {
            **self._other_app(row, service, snap),
            "state": state,
            "state_reason": reason,
            "state_since": _iso(row.state_since),
            "connected_at": _iso(row.connected_at),
            "last_ok_at": _iso(row.last_ok_at),
            "account_label": row.account_label,
            "connected_by": row.connected_by if is_company else None,
            "method": row.method,
            "can_cancel_at_service": bool(entry and entry.revocation_endpoint and not hosts_changed(row.issued_hosts, connection_hosts(entry))),
            "agent_count": synths,
            **chosen,
            **({"losing": losing} if chosen else {}),
        }

    def _view(self, identifier, user_id, administrator, snap):
        entry = self._offered.get(identifier)
        switch = snap.switches.get(identifier)
        rows = snap.by_service.get(identifier, ())
        company = next((row for row in rows if row.scope == "company"), None)
        personal = next((row for row in rows if row.scope == "personal" and row.owner_user_id == user_id), None)
        display = entry.display if entry else None
        client_display = self.catalog.client_display(entry.client_key) if entry else None
        vendor = client_display.vendor if client_display and client_display.vendor else entry.name if entry else identifier
        names = sorted(sibling.name for sibling in self._siblings[entry.client_key] if sibling.id in self._offered) if entry else [identifier]
        view = {
            "service_id": identifier,
            "picture": self.catalog.picture_url(identifier),
            "glyph": display.glyph if display else None,
            "note": display.note.model_dump() if display and display.note else None,
            "shared": {"vendor": vendor, "services": names},
            "approvals_address": client_display.approvals_address if client_display else None,
            "limit_notes": {kind: _localized_dict(display.limit_notes.get(kind)) if display else None for kind in ("personal", "company", "shared_synth")},
            "disconnect_note": {
                "personal": _localized_dict(client_display.disconnect_note.get("personal")) if client_display else None,
                "company": _localized_dict(client_display.disconnect_note.get("company")) if administrator and client_display else None,
            },
            "name": entry.name if entry else identifier,
            "description": entry.description.model_dump() if entry else None,
            "category": display.category if display else None,
            "offered": entry.kinds.model_dump() if entry else {"personal": None, "company": None},
            "limited": {kind: bool(entry and getattr(entry.tools, kind) is not None) for kind in ("company", "personal", "shared_synth")},
            "status": self._service_status(identifier, snap),
            "personal": self._connection_view(personal, snap, administrator) if personal else None,
            "company": self._connection_view(company, snap, administrator) if company else None,
        }
        if synth_start.SYNTH_START_READY:
            # Also before anybody is connected: the question comes first. None tells the page that choices exist here, and that this service has none.
            view["choices"] = display.choices.model_dump(by_alias=True) if entry and entry.actions and display.choices else None
        if sign_in_state := self._sign_in_state(entry, snap):
            view["sign_in_state"] = sign_in_state
        if administrator:
            view.update(
                enabled_by=switch.enabled_by if switch else None,
                enabled_at=_iso(switch.enabled_at) if switch else None,
                unverified=bool(entry and not entry.verified),
                setup=self._service_setup(entry, snap) if entry else None,
                key_fields=[{**field.model_dump(include={"name", "label", "secret"}), "help": _localized_dict(display.key_help.get(field.name))} for field in entry.key_fields] if entry and entry.key_fields else None,
            )
        return view

    def service_view(self, service_id, user_id, administrator):
        snap = self._snapshot(user_id, service_id=service_id, administrator=administrator)
        return self._view(service_id, user_id, administrator, snap)

    def suggestible_entries(self, user_id):
        from deerflow.mcp.service_connections import account_active

        if self.reason or not user_id:
            return ()
        with self.store.transaction() as session:
            if not account_active(session, user_id):
                return ()
            snap = self._snapshot(user_id, company=False, session=session)
            return tuple(
                entry for entry in self._offered.values() if entry.kinds.personal == "sign-in" and not snap.by_service.get(entry.id) and self._service_status(entry.id, snap) == "on" and self._sign_in_state(entry, snap) in (None, "open")
            )

    def names_switched_on(self):
        """The services people can connect or use here now, as the pack orders them."""
        snap = self._snapshot(company=False)
        return tuple(entry.name for identifier, entry in self._offered.items() if self._service_status(identifier, snap) == "on")

    def feature(self, user_id, administrator):
        snap = self._snapshot(user_id, company=administrator)
        faulty = set()
        for identifier, rows in snap.by_service.items():
            entry = self._offered.get(identifier)
            can_sign_in = self._setup_state(entry, snap) not in _BLOCKED_SETUP and self._sign_in_state(entry, snap) in (None, "open")
            for row in rows:
                state, reason = self._state(row, snap)
                stops = state == "connected" and self._other_app(row, entry, snap).get("app_removed")
                if (state == "needs-reconnect" or stops) and (administrator or (reason != "secret-unreadable" and can_sign_in)):
                    faulty.add(identifier)
        if administrator:
            for identifier, entry in self._offered.items():
                switch = snap.switches.get(identifier)
                lost = identifier in snap.provider_used and self._app_reason(entry, "provider", snap) == "app-unavailable"
                if switch and switch.enabled and (lost or self._setup_state(entry, snap) == "refused" or self._sign_in_state(entry, snap) == "ended"):
                    faulty.add(identifier)
        return {
            "enabled": self.reason is None,
            "reason": self.reason,
            "verification": self.verification,
            "attention": len(faulty),
            # A row whose service left the catalogue is never faulty, so each has a name.
            "attention_services": sorted(self._offered[identifier].name for identifier in faulty),
        }

    def services(self):
        snap = self._snapshot(operator=True)
        names = self.read_extensions().get("mcpServers", {})
        result = []
        for identifier in sorted(self._valid.keys() | snap.by_service.keys()):
            entry, switch = self._valid.get(identifier), snap.switches.get(identifier)
            client = snap.clients.get(entry.client_key) if entry else None
            rows = snap.by_service.get(identifier, ())
            result.append(
                {
                    "service_id": identifier,
                    "name": entry.name if entry else identifier,
                    "in_catalogue": entry is not None,
                    "status": self._service_status(identifier, snap),
                    "kinds": entry.kinds.model_dump() if entry else {"personal": None, "company": None},
                    "client_key": entry.client_key if entry else None,
                    "client": entry.client if entry else None,
                    "enabled": bool(switch and switch.enabled),
                    "enabled_by": switch.enabled_by if switch else None,
                    "enabled_at": _iso(switch.enabled_at) if switch else None,
                    "setup": self._setup_state(entry, snap),
                    "set_by": client.set_by if client else None,
                    "set_at": _iso(client.set_at) if client else None,
                    "connections": {"company": sum(row.scope == "company" for row in rows), "personal": sum(row.scope == "personal" for row in rows), "needs_reconnect": sum(self._state(row, snap)[0] == "needs-reconnect" for row in rows)},
                    "name_taken_by": next((name for name in (identifier, "my_" + identifier) if name in names), None) if entry else None,
                }
            )
        return {"services": result, "pack": self._pack_identity(self.catalog)}

    def status(self):
        return {**self._status(self._snapshot(operator=True)), "pack": self._pack_identity(self.catalog), **self._sign_in_service(self.catalog)}

    def _sign_in_service(self, catalogue):
        words, in_use = {}, {}
        if self.store.sessions is not None and (apps := self.store.provider_apps()):
            with self.store.transaction() as session:
                words = {row.app: (row.state, _iso(row.state_at)) for row in session.scalars(select(ProviderAppRow).where(ProviderAppRow.state_at.is_not(None)))}
                in_use = {app: self.store.app_for_sign_in(session, self._siblings[app][0], session.get(ConnectionClientRow, app)) for app in apps}
        slack = {}
        if self.store.sessions is not None:
            from app.channels.slack_app_state import operator_facts

            slack = operator_facts(self.store.sessions)
        report = sign_in_service_report(catalogue, self.sign_in_settings, words, in_use, channels=self._channels_of(catalogue), slack=slack)
        return {"sign_in_service": report} if report else {}

    def _status(self, snap):
        switch_counts = dict.fromkeys(("on", "off", "being_set_up", "unreadable", "refused"), 0)
        for identifier, entry in self._valid.items():
            state, setup = self._service_status(identifier, snap), self._setup_state(entry, snap)
            switch_counts["on" if state in {"on", "being-set-up"} else "off"] += 1
            switch_counts["being_set_up"] += int(state == "being-set-up")
            if setup in {"unreadable", "refused"}:
                switch_counts[setup] += 1
        connections = {"company": 0, "personal": 0}
        by_state = dict.fromkeys(("connected", "needs_reconnect", "switched_off", "no_longer_offered"), 0)
        attention = []
        for identifier, rows in snap.by_service.items():
            for row in rows:
                state, reason = self._state(row, snap)
                connections[row.scope] += 1
                # ``app_unavailable`` and ``private_not_allowed`` are there only where they count something.
                by_state[state.replace("-", "_")] = by_state.get(state.replace("-", "_"), 0) + 1
                if state != "connected":
                    service_state = self._service_status(identifier, snap)
                    attention.append(
                        {
                            "connection": row.id,
                            "service_id": identifier,
                            "scope": row.scope,
                            "owner": row.owner_user_id,
                            "state": row.state,
                            "state_reason": reason,
                            "state_since": _iso(row.state_since),
                            "last_ok_at": _iso(row.last_ok_at),
                            "last_error_at": _iso(row.last_error_at),
                            "service_state": {"being-set-up": "on", "unverified": "no-longer-offered"}.get(service_state, service_state),
                        }
                    )
        attention.sort(key=lambda item: (item["state_since"], item["connection"]))
        values = Counter(snap.client_keys.values())
        for states in snap.connection_keys.values():
            values.update(states)
        return {
            "sign_in": "ready" if self.reason is None else "unavailable",
            "reason": self.reason,
            "return_address": self.return_address,
            "secret": self.secret,
            "services": switch_counts,
            "connections": connections,
            "by_state": by_state,
            "values": {name: values[name] if self.store.cipher else None for name in ("current", "previous", "unreadable")},
            "attention": attention[:200],
        }

    def switching(self, session, service_id, asked, scope, administrator, *, synth=None):
        """What to remember for an attempt that is to switch its service on; None for every other attempt."""
        # A person's own account switches a service on only from the "Connect" of a synth.
        wished = asked and (synth_start.SYNTH_START_READY if synth is not None else scope == "company")
        if not (first_page.FIRST_PAGE_READY and wished and administrator):
            return None
        row = session.get(ConnectionServiceRow, service_id, with_for_update=True)
        if row is not None and row.enabled:
            return None
        return Switching(row.enabled_at if row else None)

    def refuse_taken_name(self, service_id):
        """An entry of the operator's own under the same name, or its `my_` form, forbids enabling the service."""
        names = self.read_extensions().get("mcpServers", {})
        taken = next((name for name in (service_id, "my_" + service_id) if name in names), None)
        if taken:
            raise ConnectionRefusal(
                "name-taken",
                f'A connection added by address is already called {taken}. Remove it under "Add by address", or add it again under another name, then try again.',
                name=taken,
                operator_message=f'name-taken: the company connection "{taken}" added by address uses the name of this service; remove it or add it again under another name in Settings > Connections > Add by address, then run enable again',
            )

    def switch_on_with_connection(self, session, service_id, actor, switching):
        """Switch a service on in the transaction that stores its connection, unless the switch moved since the attempt began."""
        row = session.get(ConnectionServiceRow, service_id, with_for_update=True)
        if row is not None and row.enabled:
            return
        self.refuse_taken_name(service_id)
        # The condition is in the write itself: where there was no row yet, there was nothing to lock.
        self._switch_on(session, service_id, actor, datetime.now(UTC), ConnectionServiceRow.enabled_at == switching.seen)
        row = session.get(ConnectionServiceRow, service_id, with_for_update=True, populate_existing=True)
        if not row.enabled:
            raise ConnectionRefusal("service-off", "This service was switched off in the meantime, so nothing was connected.")

    def _switch_on(self, session, service_id, actor, now, *only):
        values = {"enabled": True, "enabled_by": actor, "enabled_at": now}
        statement = _insert(session, ConnectionServiceRow).values(service_id=service_id, **values)
        statement = statement.on_conflict_do_update(index_elements=["service_id"], set_=values, where=and_(ConnectionServiceRow.enabled.is_(False), *only))
        return session.scalar(statement.returning(ConnectionServiceRow.service_id)) is not None

    def set_enabled(self, service_id, enabled, actor, *, operator=False):
        if not operator and self.reason in {"no-secret", "no-database"}:
            raise unavailable(self.reason)
        if self.store.sessions is None:
            raise unavailable("no-database")
        entry = self._offered.get(service_id)
        with self.store.transaction(write=True) as session:
            count = session.scalar(select(func.count()).select_from(ServiceConnectionRow).where(ServiceConnectionRow.service_id == service_id))
            if entry is None:
                if not operator:
                    raise _unknown(service_id)
                if service_id in self._valid:
                    if enabled:
                        raise ConnectionRefusal(
                            "service-unknown",
                            "This service is not on the list of services.",
                            status=404,
                            operator_message=f"unverified: {service_id} has no tested day in this installation's list of services and is not offered",
                        )
                elif not count:
                    raise _unknown(service_id)
                elif enabled:
                    raise ConnectionRefusal(
                        "no-longer-offered",
                        "This service is not available right now.",
                        operator_message=f"no-longer-offered: {service_id} is not in this installation's list of services; its connections are kept and not used",
                    )
            now = datetime.now(UTC)
            if enabled:
                self.refuse_taken_name(service_id)
                changed = self._switch_on(session, service_id, actor, now)
            else:
                statement = update(ConnectionServiceRow).where(ConnectionServiceRow.service_id == service_id, ConnectionServiceRow.enabled.is_(True)).values(enabled=False, enabled_by=actor, enabled_at=now)
                changed = session.scalar(statement.returning(ConnectionServiceRow.service_id)) is not None
            snap = self._snapshot(actor, service_id=service_id, administrator=not operator, session=session)
            if operator:
                verdict = "enabled" if enabled else "disabled"
                return {"service_id": service_id, "verdict": verdict if changed else "already_" + verdict, "setup": self._setup_state(entry, snap), "connections": count if changed else 0}
            return self._view(service_id, actor, True, snap)

    def _client_services(self, client_key, operator):
        entries = self._siblings.get(client_key, ())
        if not entries or not operator and not any(self._offered.get(entry.id) for entry in entries):
            raise _unknown(client_key, client=True)
        return entries

    def _affected(self, session, entries, client_id, *only):
        """How many connections were made with the company's own app of this ID."""
        return session.scalar(
            select(func.count())
            .select_from(ServiceConnectionRow)
            .where(
                ServiceConnectionRow.service_id.in_([entry.id for entry in entries]),
                ServiceConnectionRow.client_id == client_id,
                ServiceConnectionRow.client_origin == "own",
                ServiceConnectionRow.method == "sign-in",
                *only,
            )
        )

    def set_client(self, client_key, client_id, client_secret, actor, *, operator=False):
        if self.reason:
            raise unavailable(self.reason)
        entries = self._client_services(client_key, operator)
        if entries[0].client != "provided":
            error = _unknown(client_key, client=True)
            if entries[0].client == "registered":
                error.operator_message = f"{client_key} registers itself automatically; it has no client to set"
            raise error
        if not isinstance(client_id, str) or not client_id.isprintable() or len(client_id) > 255 or client_secret is not None and (not isinstance(client_secret, str) or not client_secret.isprintable() or len(client_secret) > 1000):
            raise ConnectionRefusal(
                "invalid-input", "The client ID and the client secret must each be one line of printable characters.", status=422, operator_message="the client ID and the client secret must each be one line of printable characters"
            )
        variable = f"connection-client:{client_key}:secret"
        hosts = client_hosts(entries[0])
        with self.store.transaction(write=True) as session:
            repo = ServiceConnectionRepository(session)
            repo.hold_client(client_key)
            now = datetime.now(UTC)
            created = False
            if client_secret is not None:
                encrypted = self.store.cipher.wrap(variable, client_secret)
                insert = (
                    _insert(session, ConnectionClientRow)
                    .values(client_key=client_key, client_id=client_id, client_secret_enc=encrypted, issued_hosts=hosts, source="provided", redirect_uri=self.return_address, set_by=actor, set_at=now, refused_at=None)
                    .on_conflict_do_nothing(index_elements=["client_key"])
                )
                created = session.scalar(insert.returning(ConnectionClientRow.client_key)) is not None
            row = session.scalar(select(ConnectionClientRow).where(ConnectionClientRow.client_key == client_key).with_for_update())
            opened = self.store.inspect_client(row) if row else None
            moved = row is not None and hosts_changed(row.issued_hosts, hosts)
            if client_secret is None and (not row or row.client_id != client_id or not opened or moved):
                cause = {}
                if row and row.client_id == client_id:
                    if not opened:
                        cause = {"cause": "secret-unreadable"}
                    elif moved:
                        cause = {"cause": "service-moved"}
                raise ConnectionRefusal(
                    "setup-needed",
                    f"{entries[0].name} is not set up on this installation right now. An administrator can set it up in Settings, Connections.",
                    operator_message=f"setup-needed: standard input is empty and {client_key} has no stored secret that can be read for this client ID; give the secret on standard input",
                    **cause,
                )
            affected = self._affected(session, entries, row.client_id) if row.client_id != client_id else 0
            same = not moved and row.client_id == client_id and row.redirect_uri == self.return_address and not row.refused_at and opened is not None and (client_secret is None or opened.key == client_secret)
            verdict = "set" if created else "unchanged" if same else "replaced"
            if not created and (not operator or not same or opened.under_previous):
                row.client_id, row.redirect_uri, row.set_by, row.set_at, row.refused_at = client_id, self.return_address, actor, now, None
                row.client_secret_enc = self.store.cipher.wrap(variable, client_secret if client_secret is not None else opened.key)
                if client_secret is not None:
                    row.issued_hosts = hosts
            # Whoever saves the company's own app wants it used, also after a switch to the provider's.
            switched = self.store.app_for_sign_in(session, entries[0], None if created else row) == "provider"
            if (chosen := repo.provider_app(client_key)) and chosen.in_use == "provider":
                repo.choose_app(client_key, "own", actor, now)
            if operator:
                return {"client_key": client_key, "services": [e.id for e in entries], "client_id": client_id, "verdict": verdict, "connections": affected, **({"in_use": "own"} if switched else {})}
            return {"client_key": client_key, "client_id": client_id, "source": "provided", "set_by": row.set_by, "set_at": _iso(row.set_at), "redirect_uri": row.redirect_uri}

    def clear_client(self, client_key, *, kept=False, operator=False):
        """Remove the company's own app. ``kept``: only as an old one, beside the provider's app in use."""
        if self.reason in {"no-secret", "no-database"}:
            raise unavailable(self.reason)
        entries = self._client_services(client_key, operator)
        with self.store.transaction(write=True) as session:
            repo = ServiceConnectionRepository(session)
            repo.hold_client(client_key)
            if kept and (own := session.get(ConnectionClientRow, client_key)) and self.store.app_for_sign_in(session, entries[0], own) == "own":
                vendor = self.catalog.client_display(client_key).vendor or entries[0].name
                raise ConnectionRefusal("app-in-use", f"People sign in with your own {vendor} app, so it was not removed.")
            row = session.execute(delete(ConnectionClientRow).where(ConnectionClientRow.client_key == client_key).returning(ConnectionClientRow.client_id, ConnectionClientRow.source)).first()
            affected = self._affected(session, entries, row.client_id) if row and row.source == "provided" else 0
            # Beside the provider's app the page promises an end within the hour. Otherwise access goes on until it renews.
            if affected and not operator and self.store.provider_app_state(session, entries[0]):
                repo.end_client_access([entry.id for entry in entries], row.client_id, datetime.now(UTC))
        if operator:
            return {"client_key": client_key, "services": [e.id for e in entries], "verdict": "cleared" if row else "already_clear", "connections": affected}
        return None

    def set_private_accounts(self, client_key, allowed, actor):
        """Whether private accounts may use the provider's app. Holds at once, for every service of the client."""
        if self.reason in {"no-secret", "no-database"}:
            raise unavailable(self.reason)
        entries = self._client_services(client_key, False)
        if self.store.work_account_claim(entries[0]) is None:
            raise ConnectionRefusal("app-not-offered", f"{entries[0].name} does not tell private accounts apart on this installation.")
        with self.store.transaction(write=True) as session:
            if not lock_company_administrator(session, actor):
                raise ConnectionRefusal("not-administrator", "Only an administrator can do this.", status=403)
            ServiceConnectionRepository(session).allow_private_accounts(client_key, allowed, actor, datetime.now(UTC))
            return {"client_key": client_key, "private_accounts": self._private_accounts(session, counted=True)[client_key]}

    @staticmethod
    def _pack_identity(catalogue):
        report = catalogue.report
        return {"source": report.source, "state": report.state, "revision": report.revision, "digest": report.digest}

    def _pack_orphans(self, catalogue, snap):
        entries = catalogue.valid_entries()
        entry_ids = {entry.id for entry in entries}
        client_keys = {entry.client_key for entry in entries}
        previous = {entry.client_key: entry.id for entry in self.catalog.valid_entries()}
        old_clients = {previous.get(key, key) for key in snap.clients.keys() - client_keys}
        identifiers = (snap.switches.keys() | snap.by_service.keys()) - entry_ids
        return [
            {
                "service_id": identifier,
                "connections": {scope: sum(row.scope == scope for row in snap.by_service.get(identifier, ())) for scope in ("company", "personal")},
                "enabled": bool(identifier in snap.switches and snap.switches[identifier].enabled),
                "client": identifier in old_clients,
            }
            for identifier in sorted(identifiers | old_clients)
        ]

    def _pack_moved(self, catalogue, snap):
        moved = []
        for entry in sorted(catalogue.valid_entries(), key=lambda item: item.id):
            # A connection whose app this catalogue does not have is kept and has not moved.
            made_with = {origin: connection_hosts(used) for origin in ("own", "provider") if (used := catalogue.with_origin(entry, origin)) is not None}
            connections = sum(row.issued_hosts is not None and row.client_origin in made_with and hosts_changed(row.issued_hosts, made_with[row.client_origin]) for row in snap.by_service.get(entry.id, ()))
            saved = snap.clients.get(entry.client_key)
            client = bool(entry.client == "provided" and saved and saved.issued_hosts is not None and hosts_changed(saved.issued_hosts, client_hosts(entry)))
            if connections or client:
                moved.append({"service_id": entry.id, "connections": connections, "client": client})
        return moved

    def _theme_counts(self):
        if self.store.sessions is None:
            return Counter()
        with self.store.transaction() as session:
            if not inspect(session.connection()).has_table(UserPreferenceRow.__tablename__):
                return Counter()
            values = session.scalars(select(UserPreferenceRow.value).where(UserPreferenceRow.key == "theme_id"))
            return Counter(value for value in values if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value))

    def _channels_of(self, catalogue):
        """The chat apps of the installed pack, or of a candidate."""
        return self.channels if catalogue is self.catalog else load_channels(catalogue.report.source, self.channel_verification, self.chat_app_missing)

    def channel_report(self, catalogue):
        from deerflow.persistence.channel_connections import ChannelConnectionRow
        from deerflow.persistence.channel_runtime_configs.model import ChannelRuntimeConfigRow

        snapshot = self._channels_of(catalogue)
        active = set()
        if self.store.sessions is not None:
            with self.store.transaction() as session:
                schema = inspect(session.connection())
                if schema.has_table(ChannelRuntimeConfigRow.__tablename__):
                    active.update(session.scalars(select(ChannelRuntimeConfigRow.provider).where(ChannelRuntimeConfigRow.disconnected.is_(False))))
                if schema.has_table(ChannelConnectionRow.__tablename__):
                    active.update(session.scalars(select(ChannelConnectionRow.provider).where(ChannelConnectionRow.status == "connected")))
        effective = snapshot.offered if snapshot.state != "none" else self.fallback_apps
        lost = sorted(active.intersection(SHARED).difference(effective)) if snapshot.state != "none" or self.channels.state != "none" else []
        return dict(
            state=snapshot.state,
            offered=snapshot.offered,
            awaiting=[name for name, day in snapshot.days.items() if name != "telegram" and not day],
            pictures=len(snapshot.pictures),
            guides=list(snapshot.guides),
            problems=snapshot.problems,
            lost=lost,
            verdict="attention" if snapshot.problems or lost else "clean",
        )

    def pack(self, catalogue=None):
        if catalogue is None:
            catalogue = self.catalog
        report = catalogue.report
        from deerflow.config.identity_pack import read_identity

        identity, attention = read_identity(report.source).report(getattr(self.store, "product_name", None), self.tenant_path, environ=os.environ)
        channels = self.channel_report(catalogue)
        providers = self.model_providers if catalogue is self.catalog else load_providers(report.source, self.model_providers.verification)
        searches = self.searches if catalogue is self.catalog else load_searches(report.source, self.searches.verification)
        prompts = self.prompts if catalogue is self.catalog else read_prompts(report.source)
        counts = self._theme_counts()
        themes = self.themes.report(counts) if catalogue is self.catalog else load_themes(report.source).report(counts, self.themes)
        snap = self._snapshot(operator=True)
        orphans = self._pack_orphans(catalogue, snap)
        moved = self._pack_moved(catalogue, snap)
        descriptions = catalogue.description_changes(self.catalog)
        reviews = catalogue.review_changes(self.catalog)
        names = self.read_extensions().get("mcpServers", {})
        choices = [{"id": entry.id, "sorted": entry.actions.sorted} for entry in sorted(catalogue.valid_entries(), key=lambda item: item.id) if entry.actions]
        return {
            **self._pack_identity(catalogue),
            **self._sign_in_service(catalogue),
            **({"choices": choices} if choices else {}),
            "offered": [{"id": entry.id, "verified": entry.verified} for entry in sorted(catalogue.entries(), key=lambda item: item.id)],
            "awaiting": sorted(entry.id for entry in catalogue.valid_entries() if not entry.verified),
            "left_out": [{"file": file, "field": field} for file, field in report.left_out],
            "problems": list(report.problems),
            "pictures": {
                "usable": len(report.pictures),
                "problems": [line for line in report.problems if line.startswith("product pack: connections/pictures/") or ": display.picture:" in line],
            },
            "orphans": orphans,
            "moved": moved,
            **({"description_changes": descriptions} if descriptions else {}),
            **({"review_changes": reviews} if reviews else {}),
            "name_taken": [{"service_id": entry.id, "by": name} for entry in sorted(catalogue.valid_entries(), key=lambda item: item.id) for name in (entry.id, "my_" + entry.id) if name in names],
            "themes": themes,
            "channels": channels,
            "identity_lines": identity,
            "model_providers": list(providers.lines()),
            "searches": list(searches.lines()),
            "prompts": prompts.lines(),
            "verdict": "attention"
            if report.state == "unreadable"
            or catalogue.description_faults
            or catalogue.review_faults
            or attention
            or providers.problems
            or searches.problems
            or prompts.invalid
            or channels["verdict"] == "attention"
            or themes["verdict"] == "attention"
            or report.left_out
            or moved
            or any(sum(row["connections"].values()) for row in orphans)
            else "clean",
        }

    def startup(self):
        for catalogue in (self.model_providers, self.searches):
            if notice := catalogue.verification_notice():
                logger.info("connections: %s", notice)
            for problem in catalogue.problems:
                logger.warning("connections: %s", problem)
        for line in self.channels.lines():
            logger.info("connections: %s", line)
        logger.info("connections: %s", pack_summary(self.catalog))
        for problem in self.catalog.report.problems:
            logger.warning("connections: %s", problem)
        for line in self._sign_in_service(self.catalog).get("sign_in_service", {}).get("lines", ()):
            logger.info("connections: %s", line)
        logger.info("connections: %s", self.themes.summary())
        for line in self.themes.problems:
            logger.warning("connections: %s", line)
        bound_connections, bound_clients = self.store.bind_legacy_credentials()
        changed = self.store.sweep()
        self.started = True
        if bound_connections or bound_clients:
            logger.info("connections: bound %s and %s to their services' hosts", _count(bound_connections, "connection"), _count(bound_clients, "client"))
        if changed:
            logger.info("connections: rewrapped %d value(s) under HARTMESH_PROVIDER_KEYS_SECRET", changed)
        unverified = ", ".join(entry.id for entry in self._valid.values() if not entry.verified)
        if self.verification:
            logger.info("connections: VERIFICATION MODE (HARTMESH_CONNECTION_VERIFY=on): UNVERIFIED ENTRIES ARE OFFERED: %s; this installation must not serve a customer", unverified)
        elif unverified:
            logger.info("connections: not offered until tested: %s", unverified)
        snap = self._snapshot(operator=True)
        orphans = self._pack_orphans(self.catalog, snap)
        if orphans:
            connections = sum(sum(row["connections"].values()) for row in orphans)
            switches = sum(row["service_id"] in snap.switches for row in orphans)
            clients = sum(row["client"] for row in orphans)
            logger.warning(
                "connections: %s, %d %s and %s are kept for services the pack does not hold (%s); nothing uses them until it does",
                _count(connections, "connection"),
                switches,
                "switch" if switches == 1 else "switches",
                _count(clients, "client"),
                ", ".join(row["service_id"] for row in orphans),
            )
        for moved in self._pack_moved(self.catalog, snap):
            count = moved["connections"]
            affected = _count(count, "connection") if count else "its client"
            if count and moved["client"]:
                affected += " and its client"
            plural = count + int(moved["client"]) > 1
            logger.warning(
                "connections: %s: %s %s made for a host this entry no longer has; %s reconnecting",
                moved["service_id"],
                affected,
                "were" if plural else "was",
                "they need" if plural else "it needs",
            )
        status = self._status(snap)
        total = sum(status["connections"].values())
        count = _count(total, "connection")
        if self.reason == "no-secret":
            bad = "is not set" if self.secret == "absent" else "is shorter than 32 characters"
            summary = f"not started, nothing can be connected (HARTMESH_PROVIDER_KEYS_SECRET {bad}); {count} kept"
        elif self.reason == "no-database":
            summary = "not started (the database is neither PostgreSQL nor SQLite)"
        elif self.reason == "no-public-host":
            summary = f"on, no sign-in (HARTMESH_PUBLIC_HOST is not a public host name); {count}"
        else:
            needs = status["by_state"]["needs_reconnect"]
            summary = f"on, return address {self.return_address}; {_count(status['services']['on'], 'service')} on, {status['services']['being_set_up']} being set up; {count}, {needs} {'needs' if needs == 1 else 'need'} reconnecting"
        if status["values"]["unreadable"]:
            clients = sum(state == "unreadable" for state in snap.client_keys.values())
            connections = sum("unreadable" in states for states in snap.connection_keys.values())
            summary += f"; {_count(connections, 'connection')} and {_count(clients, 'client')} unreadable under this secret"
        logger.info("connections: %s", summary)


def _localized_dict(value):
    return value.model_dump() if value is not None else None


def _count(n, noun):
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def build_service(config, *, environ=None, sessions=None, catalog=None, read_extensions=None, existing_only=False):
    env = os.environ if environ is None else environ
    try:
        cipher = connections_cipher(env)
        secret = "set" if cipher else "absent"
    except WrappingKeyInvalid:
        cipher, secret = None, "invalid"
    owned_engine = None
    database = getattr(config, "database", None)
    if getattr(database, "backend", None) in {"sqlite", "postgres"} and sessions is None:
        url = database.app_sync_sqlalchemy_url
        if existing_only and database.backend == "sqlite":
            # SQLite's rw URI also closes the removal race between this check
            # and the command actually opening its database connection.
            path = Path(database.app_sqlite_path).resolve()
            if not path.is_file():
                raise ConnectionRefusal("sign-in-unavailable", "The connections database is unavailable.", status=503, operator_message="the database cannot be reached: the configured SQLite file does not exist")
            url = f"sqlite:///{path.as_uri()}?mode=rw&uri=true"
            owned_engine = create_engine(url, connect_args={"timeout": 30}, json_serializer=dumps_json_safe)

            @event.listens_for(owned_engine, "connect")
            def enforce_foreign_keys(dbapi_connection, _record):
                dbapi_connection.execute("PRAGMA foreign_keys=ON").close()

            sessions = sessionmaker(owned_engine, expire_on_commit=False)
        else:
            sessions = get_sync_sessionmaker(url)
    settings = getattr(config, "connection_sign_in", None)
    verification = getattr(settings, "verification", False) is True
    from deerflow.config.product_identity import identity_for

    identity = identity_for(config)
    return ConnectionService(
        ConnectionStore(sessions, cipher, catalog or configured_service_catalog(config, verification=verification)),
        verification=verification,
        return_address=return_address(getattr(settings, "public_base_url", None)),
        secret=secret,
        read_extensions=read_extensions or _raw_extensions,
        owned_engine=owned_engine,
        product_name=identity["name"],
        provider_name=(identity.get("provider") or {}).get("name"),
        tenant_path=getattr(getattr(config, "tenant_bundle", None), "path", None),
        fallback_apps=getattr(getattr(config, "channel_connections", None), "_fallback_apps", frozenset()),
        channel_verification=getattr(getattr(config, "product_pack", None), "channel_verification", False) is True,
        model_verification=getattr(getattr(config, "product_pack", None), "model_verification", False) is True,
        sign_in_settings=SignInServiceSettings.from_environ(env),
        chat_app_missing=missing_for_chat_app(config, env),
    )
