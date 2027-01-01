"""Private conditional edits. Only controlled, synchronous adapters can opt in."""

import json
import time
from collections.abc import Callable
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass, replace

from deerflow.mcp import input_reviews
from deerflow.mcp.action_questions import _synchronous
from deerflow.mcp.action_review import Reviews, _age, _close, _id, _limit, _require, _settle
from deerflow.mcp.action_store import _local_transaction
from deerflow.mcp.attempts import Evidence
from deerflow.mcp.call_checkpoint import authorized_request, rules_for
from deerflow.mcp.draft_files import Authority, _live
from deerflow.mcp.item_conditions import Mapping
from deerflow.mcp.protected_calls import _Call
from deerflow.mcp.service_connections import StoredConnectionDefinition
from deerflow.mcp.tool_descriptions import Classification, _canonical, _digest, _validate_json, classify, trusts_result
from deerflow.mcp.wire import header_arguments, replaying
from deerflow.runtime.result_history import active_history

_PENDING = {"ready", "service", "review", "wait", "checking"}


@dataclass(frozen=True, repr=False)
class Intent:
    """Original work selection from the host, independent of proposed arguments."""

    owner: str
    reference: str | int
    instance: str
    allocation: str
    deliver: bool


@dataclass(frozen=True, repr=False)
class ReadRequest:
    authority: Authority
    contract: str
    tool: str
    payload: bytes
    identity: str


@dataclass(frozen=True, repr=False)
class ReadReply:
    request: ReadRequest
    result: dict


@dataclass(frozen=True, repr=False)
class Support:
    """Installed with the send callback, never reconstructed from provider data.

    Certifies a complete, read-only snapshot and an atomic version check
    covering identity, assignment and notifications on *every* write leg.
    verify checks local proof of the authenticated response to a fresh request.
    """

    owner: str
    contract: str
    conditions: frozenset[str]
    read: Callable
    verify: Callable
    send: Callable


@dataclass(frozen=True, repr=False)
class _Plan:
    support: Support
    request: ReadRequest
    mapping: Mapping
    match: Classification
    read: Classification
    intent: Intent | None
    schema: dict
    binding: str
    seconds: int
    status: object


def _text(value):
    return type(value) is str and 0 < len(value) <= 1024 and value.strip() == value and value.isprintable()


def _people(values):
    _require(type(values) is list and len(values) <= 256 and all(_text(v) for v in values) and len(set(values)) == len(values))
    return values


def _schema(schema, op):
    """Only flat, closed mappings and at most one vector of addresses."""
    _require(type(schema) is dict and not schema.keys() - {"type", "properties", "required", "additionalProperties"} and schema["type"] == "object")
    properties = schema["properties"]
    expected = {key: spec.type for key, spec in op.fields.items()}
    required = {key for key, spec in op.fields.items() if spec.required}
    if op.selector:
        expected[op.selector] = {str: "string", bool: "boolean", float: "number", int: "integer"}[type(op.selector_value)]
        required.add(op.selector)
    _require(type(properties) is dict and properties.keys() == expected.keys() and type(schema.get("additionalProperties", False)) is bool)
    mandatory = schema.get("required", [])
    _require(type(mandatory) is list and set(mandatory) <= required and len(set(mandatory)) == len(mandatory))
    for name, kind in expected.items():
        field = properties[name]
        if kind == "array":
            _require(field == {"type": "array", "items": {"type": "string"}})
        else:
            _require(type(field) is dict and not field.keys() - {"type", "x-mcp-header"} and field["type"] == kind)


def _snapshot(plan, response, args):
    _require(type(response) is ReadReply and response.request == plan.request)
    result = response.result
    _validate_json(result)
    _require(type(result) is dict and len(_canonical(result)) <= 65536)
    result = json.loads(_canonical(result))
    _require(plan.support.verify(plan.request, _digest(result)) is True)
    _require(result.keys() == {"content", "structuredContent"} and result["content"] == [])
    row = result["structuredContent"]
    mapping, lookup = plan.mapping, plan.match.lookup
    for key in lookup.recipients[:-1]:
        _require(type(row) is dict and row.keys() == {key})
        row = row[key]
    recipients = lookup.recipients[-1]
    _require(type(row) is dict and row.keys() == {mapping.reference, mapping.instance, mapping.allocation, mapping.revision, recipients, *mapping.terms})
    intent = plan.intent
    _require(_canonical(row[mapping.reference]) == _canonical(intent.reference))
    _require(row[mapping.instance] == intent.instance and row[mapping.allocation] == intent.allocation)
    _require(_text(row[mapping.revision]))
    for key in mapping.terms:
        value = row[key]
        _require(_text(value) or type(value) in (int, float, bool))
    previous = _people(row[recipients])
    audience = sorted(set(previous + _people(args.get(mapping.replacement, []))))
    preview = dict(previous=row, audience=audience, effect="send" if audience else "change", revision=row[mapping.revision])
    return preview, not trusts_result(plan.read, result)


class ItemReviews(Reviews):
    """The ordinary review owner with one authenticated read before each decision or handoff."""

    conditional = True

    def _plan(self, a, args, identity, *, status=False):
        auth, person = self._access(a, delegate=True)
        route = auth.route
        self.calls._transport(route)
        support = self.adapter.items
        _require(type(support) is Support and support.owner == auth.binding and auth.credential_sign_in)
        _require(_synchronous(support.read) and _synchronous(support.verify) and self.adapter._send is support.send)
        _require(replaying.get() is None and type(args) is dict)
        _validate_json(args)
        _require(len(_canonical(args)) <= 65536)
        definition, request, schema = self.host.checkpoint()
        _validate_json(schema)
        with authorized_request(definition, request):
            rules = rules_for(request)
            _require(rules and rules.descriptions and not rules.faulty)
            desc = rules.descriptions
        catalog = definition.store_for_use().catalog
        mapping = catalog.item_versions.get(route.service, {}).get(route.tool)
        _require(type(mapping) is Mapping and mapping.destination == route.destination and support.contract == mapping.contract)
        _require((mapping.tool, mapping.coverage, mapping.trust) == (route.tool, desc.coverage, desc.trust))
        _require(support.conditions == mapping.slots and not args.keys() & mapping.slots and mapping.write_schema == _digest(schema))
        _require(_canonical(header_arguments(schema, args)) == _canonical(args))
        match = classify(desc, route.tool, args)
        _require(match.status == "lookup" and match.reason == "lookup-required" and match.operation.effect == "change")
        op, lookup = match.operation, match.lookup
        _schema(schema, op)
        _require(_canonical(op.selector_value) == mapping.selector)
        if mapping.replacement in args:
            _people(args[mapping.replacement])
        read_schema = self.host.read_schema(auth, lookup.tool)
        _validate_json(read_schema)
        _require(mapping.read_schema == _digest(read_schema))
        raw = dict(lookup.arguments)
        final = header_arguments(read_schema, raw)
        _require(_canonical(raw) == _canonical(final))
        read = classify(desc, lookup.tool, final)
        _require(read.status == "matched" and read.effect == "lookup")
        _schema(read_schema, read.operation)
        meaning = [desc.coverage, desc.trust, schema]
        action = _digest([meaning, args, args])
        _live(self.host, auth, args, action)
        if isinstance(definition, StoredConnectionDefinition):
            from deerflow.mcp.service_credentials import _read

            access = _read(definition, lookup.tool, auth.actor, connection=self.store.transaction())
            _require(access.id == route.connection and access.credential_sign_in == auth.credential_sign_in)
        _require(self.host.allow_lookup(auth, person, lookup.tool, deepcopy(final)) is True)
        intent = None
        if not status:
            intent = self.host.intent(auth)
            _require(type(intent) is Intent and intent.owner == auth.binding and type(intent.deliver) is bool)
            _require(_text(intent.instance) and _text(intent.allocation))
            _require(_canonical(intent.reference) == _canonical(args[op.lookup.source]))
        rule = op.recovery
        seconds = 0
        scope = None
        if rule:
            scope = self.host.qualify(route, desc.coverage, op)
            _require(_text(scope))
            if rule.retry:
                _require(rule.retry.field not in args)
                seconds = rule.retry.seconds
        binding = self.store.seal([auth.binding, action, scope, mapping.contract, mapping.condition, final, self.host.company])
        request = ReadRequest(auth, mapping.contract, lookup.tool, _canonical(final).encode(), identity)
        return _Plan(support, request, mapping, match, read, intent, schema, binding, seconds, rule.status if rule else None)

    def _allow(self, plan, preview):
        auth = plan.request.authority
        _require(self.host.allow_result(auth, self.host.person(), deepcopy(preview)) is True)

    def _policy(self, auth, preview, args):
        policy = self.host.item_policy(auth, preview["effect"], tuple(preview["audience"]), deepcopy(args))
        _require(policy in ("ask", "allow"))
        return policy

    def _prepared(self, a, original, unclaimed):
        _require("item" in a and not a.get("draft"))
        item = a["item"]
        args = a["args"]
        # Only a retry needs the original selection to remain current.
        # Its assessment checks this again, including at handoff.
        plan = self._plan(a, args, item["read"], status=a["state"] in ("submitted", "unknown"))
        _require(plan.binding == item["binding"])
        if plan.intent:
            _require(asdict(plan.intent) == item["intent"])
        preview = item["preview"]
        self._allow(plan, preview)
        auth = plan.request.authority
        mapping = plan.mapping
        payload = args | {mapping.condition: preview["revision"]}
        if plan.seconds:
            payload[plan.match.operation.recovery.retry.field] = a["chain"]
        _require(_canonical(header_arguments(plan.schema, payload)) == _canonical(payload))
        match = replace(plan.match, status="matched", reason="resolved", effect=preview["effect"])
        digest = self.store.seal([plan.binding, preview, item["intent"], item["outside"], payload])
        # Compare the edited object independently of recipients, revision,
        # allocation or wording. Unqualified comparisons remain conservative.
        namespace = _digest(["item", auth.route.service, auth.route.destination])
        work = _digest([namespace, auth.route.account, item["intent"]["reference"]])
        proof = Evidence("edit", auth.route.account, namespace, (work,))
        return _Call(auth.binding, digest, proof, _canonical(payload).encode(), plan.seconds, plan.status, auth.route, digest, match)

    def _approved(self, a, actor, call):
        person = a["approver"]
        auth = self.host.authorize()
        lookup = call.match.lookup
        return super()._approved(a, actor, call) and self.host.allow_lookup(auth, person, lookup.tool, dict(lookup.arguments)) is True and self.host.allow_result(auth, person, deepcopy(a["item"]["preview"])) is True

    def _call_reasons(self, a, call):
        auth = self.host.authorize()
        _require(auth.binding == call.owner)
        intent = self.host.intent(auth)
        _require(type(intent) is Intent and self.store.seal(asdict(intent)) == self.store.seal(a["item"]["intent"]))
        return ("approval",) if self._policy(auth, a["item"]["preview"], a["args"]) == "ask" else ()

    def _apply(self, db, a, args, plan, reply, initial):
        current = self._plan(a, args, plan.request.identity)
        _require(current == plan and _canonical(asdict(current.intent)) == _canonical(asdict(plan.intent)))
        preview, outside = _snapshot(plan, reply, args)
        self._allow(plan, preview)
        self._policy(plan.request.authority, preview, args)
        item = dict(binding=plan.binding, preview=preview, outside=outside, intent=asdict(plan.intent))
        if not initial:
            old = a["item"]
            _require(old["binding"] == plan.binding and self.store.seal(old["intent"]) == self.store.seal(item["intent"]))
            _require(input_reviews._seal(self.store, a) == a.get("input_binding"))
            if old["preview"]["revision"] == preview["revision"]:
                _require(a["state"] != "checking" and self.store.seal(old["preview"]) == self.store.seal(preview) and outside == old["outside"])
                return
            _require(a["state"] in _PENDING)
            if a["chain"] in db["attempts"]:
                _settle(db, a, "failure")
            if a["number"]:
                # An answer, including refusal, belongs to the old round.
                # Replacing it cannot authorize another initial submission.
                a["asked"] = True
            a.update(valid=_limit(a), chain=_id(), state="ready", choice=None, question=None, number=0, decision=None, approver=None)
            for key in ("exchange", "protected", "lost", "can_check"):
                a.pop(key, None)
        item["read"] = plan.request.identity
        if outside and plan.intent.deliver:
            h = active_history()
            run = h.run if h and _text(h.run) and len(h.run) <= 256 else plan.request.authority.binding
            item["source"] = [run, plan.request.identity, _digest([plan.request.authority.route.connection]), plan.request.tool]
        a["item"] = item
        a["conditional"] = True
        if not initial:
            self._call(a, new=True)

    @contextmanager
    def _checked(self, key, *, initial=None, proposed=None, delegate=False, retry=False):
        # Compare the complete local action after the read. A competing
        # worker can change the proposal, answer it or cancel it at any time.
        _require(_local_transaction.get() is None)
        plan = reply = None
        with self._write() as db:
            a = db["actions"].get(key)
            _require(a)
            auth, person = self._access(a, delegate=delegate)
            _age(db, a)
            state = a["state"]
            limit = a["valid"] if state == "issued" else _limit(a)
            if initial and state == initial:
                args, valid, draft = proposed
                _require(type(valid) in (int, float) and time.time() < valid < 253402300800 and draft is None and time.time() < limit)
            elif not initial and (state in _PENDING or (retry and state == "unknown" and a.get("lost") and not a.get("checked"))):
                _require("item" in a)
                args = a["args"]
            else:
                # A lease can expire on the next clock sample. Never let
                # this branch become a new reservation without its own read.
                token = a["lease"]["token"] if state == "active" else None
                yield db
                if token:
                    _require(a.get("lease", {}).get("token") == token)
                return
            snapshot = self.store.seal(a)
            try:
                plan = self._plan(a, args, _id())
            except Exception:
                pass
        if plan:
            try:
                reply = plan.support.read(plan.request)
            except Exception:
                pass
        denied = False
        with self._write() as db:
            a = db["actions"].get(key)
            _require(a and self.store.seal(a) == snapshot)
            _require((auth, person) == self._access(a, delegate=delegate))
            _age(db, a)
            _require(a["state"] == state and time.time() < limit)
            try:
                _require(plan and reply)
                self._apply(db, a, args, plan, reply, initial)
            except Exception:
                denied = True
                if person != auth.actor:
                    raise ValueError("Action unavailable") from None
                if state in _PENDING:
                    _close(db, a, "failed")
                elif state == "unknown":
                    a["lost"] = False
            if not denied:
                yield db
        _require(not denied)

    def send(self, key, *, retry=False):
        state = super().send(key, retry=retry)
        if state == "checking":
            return self.view(key)["state"]
        return state
