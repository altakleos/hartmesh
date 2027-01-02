"""Internal checked calls for single-submission adapters. No automatic registration."""

import json
from dataclasses import dataclass
from uuid import uuid4

from deerflow.mcp.attachment_fields import extract
from deerflow.mcp.attempts import Attempts, Evidence
from deerflow.mcp.call_checkpoint import Dispatch, authorized_request, rules_for
from deerflow.mcp.draft_files import Route, _agree, _arguments, _live
from deerflow.mcp.one_submission import OneSubmission, Unsupported
from deerflow.mcp.recovery_fields import values
from deerflow.mcp.tool_descriptions import Classification, _canonical, _digest, _validate_json
from deerflow.mcp.wire import header_arguments, replaying


@dataclass(frozen=True, repr=False)
class Receipt:
    route: Route
    handle: str
    call: str
    reference: str


@dataclass(frozen=True, repr=False)
class Records:
    """Identities attested by the adapter for the complete effect of this call."""

    route: Route
    digest: str
    work: tuple[str, ...]
    targets: tuple[str, ...]
    work_inputs: tuple[str, ...] = ()
    target_inputs: tuple[str, ...] = ()


def _ids(scope, kind, items):
    if type(items) is not tuple or len(items) > 256 or any(type(item) is not str or not item or len(item) > 1024 for item in items):
        return ()
    return tuple(sorted({_digest([scope, kind, item]) for item in items}))


def _evidence(host, route, rule, scope, call, args):
    if not scope:
        return Evidence(None, None, None)
    work = values(args, rule.work)
    targets = values(args, rule.targets)
    record = host.evidence(route, call, work, targets)
    account = _digest([scope, route.account])
    if not isinstance(record, Records) or (record.digest, record.route) != (call, route):
        return Evidence(rule.effect, account, scope)
    return Evidence(rule.effect, account, scope, _ids(scope, "work", record.work) if work and record.work_inputs == work else (), _ids(scope, "target", record.targets) if targets and record.target_inputs == targets else ())


def _match(definition, request, arguments):
    with authorized_request(definition, request):
        rules = rules_for(request)
        if not rules or not rules.descriptions:
            raise ValueError
        check = Dispatch("", request.name, rules)
        check.outgoing(request.name, arguments)
        match = check.match
        if not match or match.status != "matched" or match.effect == "lookup":
            raise ValueError
        return rules.descriptions.coverage, rules.descriptions.trust, match


@dataclass(frozen=True, repr=False)
class _Call:
    owner: str
    digest: str
    proof: Evidence
    payload: bytes
    seconds: int
    status: object
    route: Route
    definition: str
    match: Classification


class Calls:
    """Use only inside the original credential and host work admissions."""

    def __init__(self, store, host):
        self.book = Attempts(store)
        self.host = host

    def _transport(self, route):
        adapter = getattr(self.host, "transport", None)
        if type(adapter) is not OneSubmission or not adapter.supports(route) or (hasattr(self.host, "single") and not self.host.single(route)):
            raise Unsupported
        return adapter

    def _prepare(self, key, arguments, draft, original, *, new=False):
        if self.book.store is not None and getattr(self.host, "tool_trust", None) is not None:
            # The older attempt ledger cannot order a delegation with handoff.
            raise Unsupported
        if replaying.get() is not None or type(arguments) is not dict:
            raise Unsupported
        host = self.host
        auth = host.authorize()
        route = auth.route
        self._transport(route)
        definition, request, schema = host.checkpoint()
        _validate_json(arguments)
        _validate_json(schema)
        if definition.service_connection.get("service_id") != route.service or definition.service_connection.get("connection_id") != route.connection:
            raise ValueError
        arguments = json.loads(_canonical(arguments))
        args = header_arguments(schema, arguments)
        coverage, trust, match = _match(definition, request, args)
        operation = match.operation
        meaning = [coverage, trust, schema]
        action = _digest([meaning, arguments, args])
        _live(host, auth, arguments, action)
        rule = operation.recovery
        scope = host.qualify(route, coverage, operation) if rule else None
        if type(scope) is not str or not scope:
            scope = None
        fields = operation.fields
        from deerflow.mcp.attachment_fields import _paths

        mapped = any(any(_paths(spec, ())) for spec in fields.values())
        parts = extract(operation, args) if mapped else ()
        binding = None
        if parts or draft:
            _, prepared, _ = _arguments(host, auth, arguments)
            if not draft or operation.effect != "send":
                raise ValueError
            flow = host.open()
            raw = flow.vault.read(auth.binding if new else _digest([auth.binding, key]), draft)
            if json.loads(raw)[1] != prepared:
                raise ValueError
            view = flow._check(draft, attempt=None if new else key)
            _agree(view.files, parts, auth.binding)
            if "unavailable" in view.changes or (original is not None and view != original) or ("changed" in view.changes and original is None):
                raise ValueError
            binding = view.comparison
        call = _digest([action, binding, scope])
        proof = _evidence(host, route, rule, scope, call, args)
        seconds = 0
        if scope and rule.retry:
            field = rule.retry.field
            if field in args:
                raise ValueError
            args = header_arguments(schema, args | {field: key})
            if _match(definition, request, args) != (coverage, trust, match):
                raise ValueError
            if parts:
                _agree(view.files, extract(operation, args), auth.binding)
            seconds = rule.retry.seconds
        if host.authorize() != auth:
            raise ValueError
        _live(host, auth, arguments, action)
        return _Call(auth.binding, call, proof, _canonical(args).encode(), seconds, rule.status if scope else None, route, action, match)

    def propose(self, arguments, deadline, *, draft=None, original=None, approval=False):
        key = uuid4().hex
        call = self._prepare(key, arguments, draft, original, new=True)
        if draft:
            vault = self.host.open().vault
            raw = vault.read(call.owner, draft)
            deadline = min(deadline, vault.claim(call.owner, draft, _digest([call.owner, key]), raw))
        return self.book.propose(call.owner, call.digest, call.proof, deadline, approval=approval, key=key)

    def assess(self, handle, arguments, *, draft=None, original=None):
        call = self._prepare(handle, arguments, draft, original)
        return self.book.assess(handle, call.owner, call.digest, call.proof)

    def cancel(self, handle):
        self.book.cancel(handle, self.host.authorize().binding)

    def submit(self, handle, arguments, *, draft=None, original=None, decision=None, retry=False):
        call = self._prepare(handle, arguments, draft, original)
        payload = _digest([call.payload.decode(), call.proof.record()])

        def validate():
            self._transport(call.route)
            if self.host.authorize().binding != call.owner:
                raise ValueError

        if retry:
            if not call.seconds:
                raise ValueError
            claim = self.book.claim(handle, call.owner, call.digest)
            current = self._prepare(handle, arguments, draft, original)
            if current != call:
                raise ValueError
            self.book.retry(handle, call.owner, call.digest, claim, payload=payload, validate=validate)
        else:
            self.book.start(handle, call.owner, call.digest, call.proof, decision, call.seconds, payload=payload, validate=validate)
        departed = False

        def release():
            nonlocal departed

            def final():
                # Only local stores and already obtained attestations are allowed here.
                if self._prepare(handle, arguments, draft, original) != call:
                    raise ValueError

            self.book.depart(handle, call.owner, call.digest, retry, final)
            departed = True

        try:
            observed = self._transport(call.route).submit(call.route, call.payload, before_send=release)
        except Exception:
            if not departed:
                self.book.finish(handle, "unsent", retry=retry)
                raise
            observed = "unknown"
        outcome = observed if observed in ("lost", "success", "unsent", "question") else "unknown"
        self.book.finish(handle, outcome, retry=retry)
        return outcome

    def status(self, handle, arguments, *, draft=None, original=None):
        call = self._prepare(handle, arguments, draft, original)
        rule = call.status
        if not rule:
            return
        # A local attempt ID is only a service reference if the service received
        # it. An independent status contract may instead use a verified receipt.
        reference = handle if call.seconds else None
        if not reference and hasattr(self.host, "reference"):
            receipt = self.host.reference(call.route, handle, call.digest)
            if isinstance(receipt, Receipt) and (receipt.route, receipt.handle, receipt.call) == (call.route, handle, call.digest):
                reference = receipt.reference
        if type(reference) is not str or not reference or self.host.allow_status(call.route, rule.tool) is not True:
            return
        if not self.book.status(handle, call.owner, call.digest):
            return
        outcome = "unknown"
        try:
            if self.host.allow_status(call.route, rule.tool) is True and self.host.authorize().binding == call.owner:

                def validate_status():
                    if self._prepare(handle, arguments, draft, original) != call or self.host.allow_status(call.route, rule.tool) is not True:
                        raise ValueError

                result = self._transport(call.route).lookup(call.route, rule.tool, {rule.field: reference}, before_send=validate_status)
                outcome = rule.settle(reference, result)
        except Exception:
            pass
        self.book.settle(handle, outcome)
