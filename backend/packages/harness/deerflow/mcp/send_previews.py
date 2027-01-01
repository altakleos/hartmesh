"""Exact private projections of qualified, normalized calls. No stored summaries."""

import json
from dataclasses import asdict, dataclass, replace

from deerflow.mcp.action_review import _require
from deerflow.mcp.call_checkpoint import authorized_request, rules_for
from deerflow.mcp.recovery_fields import values
from deerflow.mcp.tool_descriptions import _canonical, _digest, _leaves, classify


@dataclass(frozen=True, repr=False)
class Delivery:
    """Installed local mapping. The receiver independently attests each envelope."""

    contract: str
    version: int
    coverage: str
    form: str
    roles: dict[str, str]
    text: str
    subject: str | None


def envelope(host, certify, call, original):
    definition, request, schema = host.checkpoint()
    args = json.loads(call.payload)
    with authorized_request(definition, request):
        rules = rules_for(request)
        _require(rules and rules.descriptions and request.name == call.route.tool)
        coverage, trust = rules.descriptions.coverage, rules.descriptions.trust
        match = classify(rules.descriptions, request.name, args, faulty=rules.faulty)
    _require(match.status == "matched" and match.effect == "send" and not match.lookup)
    op = match.operation
    rule = host.delivery(call.route, coverage, op)
    _require(type(rule) is Delivery and type(rule.contract) is str and rule.contract.strip() and rule.coverage == coverage)
    _require(type(rule.version) is int and rule.version > 0)
    _require(rule.form in ("separate", "whole", "shared") and type(rule.roles) is dict)
    targets = {path for path, spec in _leaves(op.fields) if spec.role == "recipient"}
    _require(targets and targets == rule.roles.keys())
    _require(op.fields[rule.text].role == "text" and type(args[rule.text]) is str)
    if rule.subject is not None:
        _require(rule.subject != rule.text and op.fields[rule.subject].role == "text" and type(args[rule.subject]) is str)

    expected = []
    for path, role in rule.roles.items():
        _require(role in ("to", "cc", "bcc"))
        expected.extend((role, address) for address in values(args, (path,)))
    _require(0 < len(expected) <= 256)
    sender, record = certify(call.route, rule, call.payload)
    _require(type(sender) is str and 0 < len(sender) <= 1024 and sender == sender.strip() and sender.isprintable())
    _require(type(record) is list and len(record) == len(expected))
    recipients = []
    for (role, address), (kind, destination, unknown) in zip(expected, record, strict=True):
        _require((role, address) == (kind, destination) and address.strip() and type(unknown) is bool)
        recipients.append(dict(role=role, address=address, unverified_members=unknown))
    if any(entry["unverified_members"] for entry in recipients) or not op.recovery or set(op.recovery.targets) != targets:
        call = replace(call, proof=replace(call.proof, targets=()))
    if call.seconds:
        del args[op.recovery.retry.field]
    files = [] if not original else [dict(name=name, key=file.key, version=file.version, contract=file.contract) for name, file in zip(original.names, original.files, strict=True)]
    identity = _digest([asdict(rule), coverage, trust, schema, op.selector, op.selector_value])
    return call, identity, rule, dict(arguments=args, files=files), recipients, sender


def _expand(common, row):
    args = common["arguments"] | row["addresses"]
    if "words" in common:
        words = common["words"]
        args[common["text"]] = words[0] + "".join(left + right for left, right in zip(row["differences"], words[1:], strict=True))
    return dict(arguments=args, files=common["files"])


def _combine(rule, rows, layout):
    primary = [path for path, role in rule.roles.items() if role == "to"]
    _require(primary and all("." not in name for name in primary))
    head = rows[0]["preview"]
    args = head["arguments"].copy()
    for name in primary:
        del args[name]
    common = dict(arguments=args, files=head["files"])
    if layout is not None:
        labels, words, fields = layout["labels"], layout["words"], layout["values"]
        _require(type(labels) is list and type(words) is list and type(fields) is list and len(rows) == len(fields))
        _require(0 < len(labels) <= 32 and len(words) == len(labels) + 1 and all(type(s) is str for s in labels + words))
        _require(all(s.strip() for s in labels) and len(set(labels)) == len(labels))
        common.update(text=rule.text, labels=labels, words=words)
        del args[rule.text]
    terms = []
    for i, row in enumerate(rows):
        source = row["preview"]
        term = dict(addresses={name: source["arguments"][name] for name in primary})
        if layout is not None:
            _require(type(fields[i]) is list and all(type(s) is str for s in fields[i]))
            term["differences"] = fields[i]
        _require(_canonical(_expand(common, term)) == _canonical(source))
        terms.append(term)
    return common, terms


def combine(rule, rows, host):
    if len(rows) < 2 or any(not row["preview"] for row in rows):
        return None
    try:
        layout = getattr(host, "presentation", lambda: None)()
        common, terms = _combine(rule, rows, layout)
    except Exception:
        return None
    for row, term in zip(rows, terms, strict=True):
        del row["preview"]
        row.update(term)
    return common


def preview(view, member):
    for row in view["rows"]:
        if row["id"] == member:
            return _expand(view["common"], row) if view["common"] else row["preview"]
    raise ValueError("Preview unavailable")


def search(view, query):
    """Filter a local authorized view. Never read or write the chosen set."""
    matches = []
    for row in view["rows"]:
        body = preview(view, row["id"])
        if body:
            terms = [body["arguments"][view["text"]]]
            for entry in row["recipients"]:
                terms.extend((entry["address"], entry["name"] or ""))
            if any(query.casefold() in term.casefold() for term in terms):
                matches.append(row["id"])
    return matches
