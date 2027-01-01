"""Installation-only, authenticated account comparison for controlled calls.

A catalogue or a decoded label cannot attest to a receiver identity. An
installed adapter supplies both a local verifier and a durable qualification
revision. No live service is registered here.
"""

import hmac
import json
from dataclasses import dataclass
from uuid import uuid4


@dataclass(frozen=True, repr=False)
class Contract:
    service: str
    destination: str
    scheme: str
    revision: str


@dataclass(frozen=True, repr=False)
class Identity:
    context: object
    organisation: str
    account: str


@dataclass(frozen=True, repr=False)
class Current:
    connection: str
    period: str
    sign_in: str
    account: str
    service: str


def _valid(*values):
    return all(type(value) is str and value and value == value.strip() and value.isprintable() and len(value) <= 2048 for value in values)


@dataclass(frozen=True, repr=False)
class Source:
    secret: bytes
    qualify: object
    supports: object
    attest: object

    def _seal(self, *values):
        return hmac.digest(self.secret, json.dumps(values, separators=(",", ":")).encode(), "sha256").hex()


def _contract(store, entry, scope, method):
    try:
        return _selected(store, entry, scope, method)
    except Exception:
        return None


def _selected(store, entry, scope, method):
    source = getattr(store, "identity_source", None)
    if type(source) is not Source or type(source.secret) is not bytes or len(source.secret) < 32:
        return None
    contract = source.qualify(entry.id)
    if type(contract) is not Contract or not _valid(contract.service, contract.destination, contract.scheme, contract.revision):
        return None
    live = store.catalog.entry(entry.id, "own")
    if not live or live.id != entry.id or live.mcp_url != entry.mcp_url or (contract.service, contract.destination) != (entry.id, entry.mcp_url):
        return None
    if scope not in ("personal", "company") or getattr(live.kinds, scope) != method or getattr(entry.kinds, scope) != method or source.supports(contract) is not True:
        return None
    return contract


def _namespace(source, contract, connection, scope, owner):
    return source._seal("scope", connection, scope, owner, contract.service, contract.destination, contract.scheme, contract.revision)


def current(store, entry, row):
    """Verify the live row in a caller-owned transaction. Missing proof grants nothing."""
    if row is None or row.state != "connected" or row.service_id != entry.id or row.credential_version != row.version:
        return None
    proof = row.account_binding
    if type(proof) is not dict or not _valid(row.id, row.credential_sign_in) or set(proof) != {"namespace", "account", "period", "seal"} or not _valid(*proof.values()):
        return None
    contract = _contract(store, entry, row.scope, row.method)
    if not contract:
        return None
    source = store.identity_source
    namespace = _namespace(source, contract, row.id, row.scope, row.owner_user_id)
    tag = source._seal(namespace, row.credential_sign_in, row.client_origin, row.method, proof["account"], proof["period"])
    if namespace != proof["namespace"] or tag != proof["seal"]:
        return None
    return Current(row.id, proof["period"], row.credential_sign_in, proof["account"], row.service_id)


class _Exchange:
    def __init__(self, store, entry, scope, contract, account, lease):
        self.lease = lease
        self.store, self.entry, self.scope, self.contract, self.account = store, entry, scope, contract, account
        self.used = False
        self.source = store.identity_source
        self.comparison = "unknown"

    def matches(self, *scope):
        return self.scope == scope

    def _consume(self):
        if self.used:
            raise ValueError("Exchange already used")
        self.used = True
        return self.contract is not None and self.source is getattr(self.store, "identity_source", None) and self.contract == _contract(self.store, self.entry, self.scope[1], self.scope[3])

    def install(self, previous, row_id, sign_in):
        if self.lease is not None:
            raise ValueError("Unexpected renewal")
        if previous is None:
            self.comparison = "new"
        if not self._consume() or not self.account:
            return None
        _, scope, owner, method, origin = self.scope
        source = self.store.identity_source
        namespace = _namespace(source, self.contract, row_id, scope, owner)
        account = source._seal(namespace, self.account)
        old = current(self.store, self.entry, previous)
        if old and old.connection == row_id:
            self.comparison = "same" if old.account == account else "different"
        period = old.period if self.comparison == "same" else uuid4().hex
        seal = source._seal(namespace, sign_in, origin, method, account, period)
        return dict(namespace=namespace, account=account, period=period, seal=seal)

    def renew(self, previous):
        if not self.lease or self.lease != previous.refresh_lease_owner:
            raise ValueError("Unexpected credential exchange")
        if not self._consume():
            return None
        old = current(self.store, self.entry, previous)
        if not old:
            return None
        if self.account is not None and self.store.identity_source._seal(previous.account_binding["namespace"], self.account) != old.account:
            return None
        return previous.account_binding


@dataclass(frozen=True, repr=False)
class _Context:
    scope: tuple
    exchange: str
    nonce: str


def bind_exchange(store, entry, *, scope, owner, origin, method, material, exchange, renewing=False):
    """Consume evidence locally during the actual credential exchange.

    The adapter must return the very context it was passed. A claim from
    another operation cannot be attached later. Keep only a scoped digest.
    """
    if type(getattr(store, "identity_source", None)) is not Source:
        return None
    key = (entry.id, scope, owner, method, origin)
    lease = exchange if renewing else None
    try:
        contract = _contract(store, entry, scope, method)
        if not contract:
            return None
        if not _valid(exchange) or origin not in ("own", "provider") or (not _valid(owner) if scope == "personal" else owner is not None):
            return _Exchange(store, entry, key, contract, False, lease)
        context = _Context(key, exchange, uuid4().hex)
        source = store.identity_source
        result = source.attest(contract, context, material)
        account = None if result is None else False
        if type(result) is Identity and result.context is context and _valid(result.organisation, result.account):
            account = source._seal("receiver", result.organisation, result.account)
        return _Exchange(store, entry, key, contract, account, lease)
    except Exception:
        # An unavailable adapter gives the ordinary connection no new authority.
        return _Exchange(store, entry, key, None, False, lease)


def check_sender(db, host, auth):
    """Serialize final admission with credential writes on the same SQL primary."""
    from sqlalchemy import select

    from deerflow.persistence.service_connections.model import ServiceConnectionRow

    store, entry = host.account_context()
    t = ServiceConnectionRow.__table__.c
    query = select(t.id, t.service_id, t.scope, t.owner_user_id, t.method, t.client_origin, t.state, t.version, t.connected_at, t.credential_sign_in, t.credential_version, t.account_binding)
    row = db.execute(query.where(t.id == auth.route.connection).with_for_update()).one_or_none()
    verified = current(store, entry, row)
    if not verified or (verified.sign_in, verified.account, verified.service) != (auth.credential_sign_in, auth.route.account, auth.route.service):
        raise ValueError("Sender unavailable")
    if entry.mcp_url != auth.route.destination or row.connected_at.isoformat() != auth.sign_in or (row.scope == "company") != host.company:
        raise ValueError("Sender unavailable")
    if row.scope == "personal" and row.owner_user_id != auth.owner:
        raise ValueError("Sender unavailable")
    return verified
