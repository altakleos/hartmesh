"""Private preparation for a host which already holds the relevant admissions.

No tools or routes call this module. Run the synchronous methods on a file worker.
The host supplies live access checks, never arguments received from a model.
"""

import hashlib
import json
import os
from base64 import b64decode, b64encode
from copy import deepcopy
from dataclasses import asdict, dataclass, field

from deerflow.mcp.attachment_fields import extract
from deerflow.mcp.call_checkpoint import Dispatch, authorized_request, rules_for
from deerflow.mcp.service_questions import catalogue_account
from deerflow.mcp.tool_descriptions import _canonical, _digest, _validate_json
from deerflow.mcp.wire import header_arguments, replaying
from deerflow.runtime.result_history import Contribution
from deerflow.sandbox import file_material as material


@dataclass(frozen=True, repr=False)
class Route:
    service: str
    destination: str
    connection: str
    account: str
    tool: str


@dataclass(frozen=True, repr=False)
class Authority:
    owner: str
    actor: str
    work: str
    sign_in: str
    route: Route
    credential_sign_in: str | None = None

    @property
    def binding(self):
        for value in (self.owner, self.actor, self.work, self.sign_in, *asdict(self.route).values()):
            if type(value) is not str or not value:
                raise ValueError
        fields = asdict(self)
        if self.credential_sign_in is None:
            fields.pop("credential_sign_in")
        elif type(self.credential_sign_in) is not str or not self.credential_sign_in:
            raise ValueError
        return _digest(fields)


@dataclass(frozen=True, repr=False)
class Revision:
    """Attested by an independent host adapter for this operation and account."""

    route: Route
    contract: str
    item: str
    version: str
    content: bytes
    source: Contribution


@dataclass(frozen=True, repr=False)
class Saved:
    binding: str
    key: str
    version: str
    contract: str | None
    content: bytes
    source: Contribution
    _captured: bool = field(init=False, default=False, compare=False)

    @classmethod
    def _capture(cls, *parts):
        saved = cls(*parts)
        object.__setattr__(saved, "_captured", True)
        return saved

    def encode(self):
        return [self.key, self.version, self.contract, b64encode(self.content).decode("ascii"), material.pack(self.source)]

    @classmethod
    def decode(cls, binding, row):
        key, version, contract, data, source = row
        return cls(binding, key, version, contract, b64decode(data, validate=True), material.unpack(source))


@dataclass(frozen=True, repr=False)
class Review:
    files: tuple[Saved, ...]
    names: tuple[str, ...]
    changes: tuple[str, ...]
    comparison: str


def _version(location, stamp):
    return _digest([location.key(), stamp]) if stamp else None


def _arguments(host, authority, arguments):
    """Resolve the original catalogue call after final wire normalization."""
    definition, request, schema = host.checkpoint()
    route = authority.route
    data = definition.service_connection
    if definition.url != route.destination or not definition.enabled:
        raise ValueError
    if data["service_id"] != route.service or data["connection_id"] != route.connection or request.name != route.tool or catalogue_account.get() != (route.connection, authority.sign_in):
        raise ValueError
    _validate_json(arguments)
    _validate_json(schema)
    schema = deepcopy(schema)
    arguments = deepcopy(arguments)
    outgoing = header_arguments(schema, arguments)
    with authorized_request(definition, request):
        rules = rules_for(request)
        if not rules or not rules.descriptions:
            raise ValueError
        dispatch = Dispatch(authority.binding, request.name, rules)
        dispatch.outgoing(request.name, outgoing)
        match = dispatch.match
        if not match or match.status != "matched" or match.effect != "send":
            raise ValueError
        parts = extract(match.operation, outgoing)
        meaning = [rules.descriptions.coverage, rules.descriptions.trust, schema]
        encoded = _canonical(outgoing).encode()
        for contract in {part.contract for part in parts if part.kind == "revision"}:
            checked, proposed = deepcopy(schema), deepcopy(outgoing)
            if host.qualified(route, contract, rules.descriptions.coverage, checked, proposed) is not True:
                raise ValueError
            if _canonical(checked) != _canonical(schema) or _canonical(proposed).encode() != encoded:
                raise ValueError
        return parts, _digest([meaning, arguments, outgoing]), encoded


def _live(host, authority, arguments, action):
    """Re-read the same grant and pack after adapter waits, without renewing credentials."""
    from deerflow.mcp.service_connections import StoredConnectionDefinition
    from deerflow.mcp.service_credentials import _read, _selected_sign_in

    definition, request, schema = host.checkpoint()
    if isinstance(definition, StoredConnectionDefinition):
        from deerflow.mcp.action_store import _local_transaction

        active = _local_transaction.get()
        if active is not None and not authority.credential_sign_in:
            raise ValueError
        access = _read(definition, authority.route.tool, authority.actor, connection=active[1] if active else None)
        if (access.id, access.connected_at.isoformat()) != (authority.route.connection, authority.sign_in):
            raise ValueError
        if authority.credential_sign_in is not None and not authority.credential_sign_in == access.credential_sign_in == _selected_sign_in.get():
            raise ValueError
    with authorized_request(definition, request):
        rules = rules_for(request)
        if not rules or not rules.descriptions or request.name != authority.route.tool or definition.url != authority.route.destination:
            raise ValueError
        meaning = [rules.descriptions.coverage, rules.descriptions.trust, schema]
        if _digest([meaning, arguments, header_arguments(schema, arguments)]) != action:
            raise ValueError


def _agree(files, parts, binding):
    if not files or len(files) != len(parts):
        raise ValueError
    for saved, part in zip(files, parts, strict=True):
        if saved.binding != binding:
            raise ValueError
        if part.kind == "inline" and saved.contract is None and saved.content == part.content:
            continue
        if part.kind == "revision" and saved.contract and (part.contract, part.item, part.revision) == (saved.contract, saved.key, saved.version):
            continue
        raise ValueError


class Drafts:
    def __init__(self, vault, host):
        self.vault = vault
        self.host = host

    def local(self, key):
        """Read from a server-selected admitted location at first use."""
        authority = self.host.authorize()
        location = self.host.local(key)
        with material.reading(location) as verify, location.opened() as fd:
            stamp = material._stamp(fd)
            with os.fdopen(os.dup(fd), "rb") as stream:
                data = stream.read(material.MAX_CHECK + 1)
            source = verify(data)
            if len(data) != stamp[-1] or material._stamp(fd) != stamp or material.before(location) != stamp:
                raise ValueError
        return Saved._capture(authority.binding, key, _version(location, stamp), None, data, source)

    def remote(self, contract, item, version):
        authority = self.host.authorize()
        if not all(type(value) is str and value for value in (contract, item, version)):
            raise ValueError
        revision = self.host.revision(authority.route, contract, item, version)
        if not isinstance(revision, Revision) or (revision.route, revision.contract, revision.item, revision.version) != (authority.route, contract, item, version):
            raise ValueError
        if type(revision.content) is not bytes or len(revision.content) > material.MAX_CHECK:
            raise ValueError
        return Saved._capture(authority.binding, item, version, contract, revision.content, revision.source)

    def prepare(self, revision, arguments, files, deadline):
        files = tuple(files)
        if any(type(saved) is not Saved or not saved._captured for saved in files):
            raise ValueError("File unavailable")
        authority = self.host.authorize()
        parts, action, _ = _arguments(self.host, authority, arguments)
        _agree(files, parts, authority.binding)
        if type(revision) is not str or not revision or sum(len(file.content) for file in files) > 5 * material.MAX_CHECK:
            raise ValueError
        body = _canonical([revision, action, arguments, [file.encode() for file in files]]).encode()
        with self.host.admission(authority, files):
            self._compare(authority, files)
            _live(self.host, authority, arguments, action)
            return self.vault.create(authority.binding, deadline, body)

    def _compare(self, authority, files):
        current = [None] * len(files)
        for i, file in enumerate(files):
            if file.contract:
                live = self.remote(file.contract, file.key, file.version)
                if live.binding != file.binding or live.content != file.content:
                    raise ValueError
                current[i] = self.host.latest(authority.route, file.key)
        for i, file in enumerate(files):
            if file.contract is None:
                location = self.host.local(file.key)
                current[i] = _version(location, material.before(location))
        if self.host.authorize() != authority:
            raise ValueError
        return current

    def _check(self, handle, proposed=None, original=None, *, attempt=None):
        authority = self.host.authorize()
        custody = _digest([authority.binding, attempt]) if attempt else authority.binding
        body = self.vault.read(custody, handle)
        revision, action, arguments, rows = json.loads(body)
        files = tuple(Saved.decode(authority.binding, row) for row in rows)
        parts, fingerprint, outgoing = _arguments(self.host, authority, arguments if proposed is None else proposed)
        if action != fingerprint:
            raise ValueError
        _agree(files, parts, authority.binding)
        with self.host.admission(authority, files):
            current = self._compare(authority, files)
            _live(self.host, authority, arguments, action)
            changes = tuple("unavailable" if not version else "same" if version == file.version else "changed" for version, file in zip(current, files, strict=True))
            comparison = _digest([handle, revision, action, current, hashlib.sha256(body).hexdigest()])
            view = Review(files, tuple(part.name for part in parts), changes, comparison)
            if proposed is None:
                if self.vault.read(custody, handle) != body:
                    raise ValueError
                return view
            if "unavailable" in view.changes or (original is not None and original != view) or ("changed" in view.changes and original is None):
                raise ValueError
            self.vault.take(authority.binding, handle, body)
            return outgoing

    def review(self, handle):
        return self._check(handle)

    def take(self, handle, arguments, *, original=None):
        """Consume once under separate host permission. Never open a file after this point."""
        if type(arguments) is not dict or replaying.get() is not None:
            raise ValueError
        return self._check(handle, arguments, original)

    def retire(self, handle):
        return self.vault.revise(self.host.authorize().binding, handle)
