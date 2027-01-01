"""A local installation and controlled catalogue with independent persistence."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy.orm import Session

from deerflow.mcp.account_continuity import Contract, Identity, Source, bind_exchange, current
from deerflow.mcp.action_questions import Adapter
from deerflow.mcp.service_questions import catalogue_account
from deerflow.persistence.service_connections.model import ServiceConnectionRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from support.action_receiver import SECRET

NOW = datetime(2026, 2, 1, tzinfo=UTC)


def _attest(contract, context, material):
    if material is not None:
        return Identity(context, *material)


class Accounts:
    def __init__(self, case, *, personal=False, method="sign-in", other=False, existing=None, provisioned=False):
        self.case = case
        if other:
            self.args = case.change()
        host = case.host
        self.scope = "personal" if personal else "company"
        self.owner = "actor" if personal else None
        self.method = method
        host.company = not personal
        self.entry = SimpleNamespace(id=host.route.service, mcp_url=host.route.destination, kinds=SimpleNamespace(**{self.scope: method}))
        self.contract = Contract(self.entry.id, self.entry.mcp_url, "unit", uuid4().hex)
        catalog = SimpleNamespace(entry=lambda service, origin: self.entry if service == self.entry.id else None)
        self.store = SimpleNamespace(identity_source=Source(SECRET, self.qualification, self.support, _attest), catalog=catalog)
        self.connection = None
        self.checkpoint = host.checkpoint
        host.checkpoint = self.bound_definition
        host.account_context = lambda: (self.store, self.entry)
        host.require = lambda selected: None
        host.authorize = self.authorize
        if existing:
            self.connection, self.contract = existing
            self.reopen()
        else:
            if not provisioned:
                ServiceConnectionRow.__table__.create(case.engine, checkfirst=False)
            self.save()

    def bound_definition(self):
        definition, request, schema = self.checkpoint()
        definition.service_connection["connection_id"] = self.connection
        request.name = self.case.host.route.tool
        return definition, request, schema

    def qualification(self, service):
        return self.contract

    def support(self, contract):
        return contract.service == self.entry.id

    def authorize(self):
        h = self.case.host
        if not h.allowed:
            raise ValueError
        h.require(self.current())
        return h.authority

    def current(self):
        with Session(self.case.engine) as db:
            return current(self.store, self.entry, db.get(ServiceConnectionRow, self.connection))

    def exchange(self, material):
        return bind_exchange(self.store, self.entry, scope=self.scope, owner=self.owner, origin="own", method=self.method, material=material, exchange=uuid4().hex)

    def save(self, account="a", org="one", *, actor="manager", label="label", known=True):
        engine = self.case.engine
        event = self.exchange((org, account) if known else None)
        with Session(engine) as db, db.begin():
            self.connection, _ = ServiceConnectionRepository(db).save_connection(
                service_id=self.entry.id,
                scope=self.scope,
                owner_user_id=self.owner,
                method=self.method,
                client_id="local" if self.method == "sign-in" else None,
                connected_by=self.owner or actor,
                connected_at=NOW,
                account_label=label,
                scopes_granted=[],
                access_expires_at=None,
                wrap_for_id=lambda row_id: ("local-only", None),
                first_choice="with" if self.scope == "company" else None,
                binding=event,
            )
        self.reopen()
        return event.comparison if event else "unknown"

    def reopen(self):
        h = self.case.host
        with Session(self.case.engine) as db:
            row = db.get(ServiceConnectionRow, self.connection)
            value = current(self.store, self.entry, row)
            h.route = replace(h.route, account=value.account if value else "unverified", connection=row.id)
            h.authority = replace(h.authority, route=h.route, owner=self.owner or "company", sign_in=row.connected_at.isoformat(), credential_sign_in=row.credential_sign_in)
            catalogue_account.set((row.id, h.authority.sign_in))
        self.case.adapter = Adapter(h.route, self.case.receiver.send, self.case.receiver.declare)
        self.case.reopen()

    def tool(self, name):
        host = self.case.host
        if name not in host.raw["tools"]:
            host.raw["tools"][name] = deepcopy(host.raw["tools"]["send"])
        host.route = replace(host.route, tool=name)
        self.reopen()
