"""Version 1 catalogue descriptions. Matching conveys no permission and performs no I/O."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, NamedTuple

from deerflow.mcp.recovery_fields import Recovery, Retry, Status
from deerflow.mcp.tool_answer import answer_part

_NAME = re.compile(r"[a-zA-Z0-9_-]{1,128}")
_SCALARS = {"string": str, "integer": int, "boolean": bool, "number": float}
_TYPES = {**_SCALARS, "object": dict, "array": list}
_MISSING = object()


class DescriptionError(ValueError):
    """Safe diagnostic. Never interpolate unexpected keys or input values."""

    def __init__(self, field: str, reason: str):
        self.field = field or "file"
        self.reason = reason
        super().__init__(self.field, self.reason)


@dataclass(frozen=True)
class DescriptionFault:
    tool: str
    field: str
    reason: str


class Delivery(NamedTuple):
    name: str
    metadata: tuple[str, ...]
    content: str | None
    encoding: str | None
    item: str | None
    revision: str | None
    contract: str | None


@dataclass(frozen=True)
class Field:
    type: str
    role: str
    unit: str | None
    required: bool
    nullable: bool
    default: Any = field(repr=False)
    fields: Mapping[str, Field]
    items: Field | None
    can_send: bool
    delivery: Delivery | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Reference:
    tool: str
    source: str
    target: str
    recipients: tuple[str, ...]
    value: Any = field(repr=False)


@dataclass(frozen=True)
class Operation:
    effect: str
    fields: Mapping[str, Field]
    lookup: Reference | None
    trust: str
    receipts: frozenset[str] = field(repr=False)
    selector: str | None = None
    selector_value: Any = field(default=None, repr=False)
    recovery: Recovery | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Tool:
    selector: str | None
    variants: Mapping[tuple[type, Any], Operation] = field(repr=False)


@dataclass(frozen=True)
class ServiceDescriptions:
    service_id: str
    tools: Mapping[str, Tool] = field(repr=False)
    faults: tuple[DescriptionFault, ...]
    coverage: str
    trust: str
    _invalid: frozenset[str] = field(repr=False)


@dataclass(frozen=True)
class Lookup:
    tool: str
    arguments: Mapping[str, Any] = field(repr=False)
    recipients: tuple[str, ...]


@dataclass(frozen=True)
class Classification:
    status: str
    reason: str
    field: str = ""
    effect: str | None = None
    trust: str = "outside"
    operation: Operation | None = None
    lookup: Lookup | None = None


def _path(parent: str, child: str) -> str:
    return f"{parent}.{child}" if parent else child


def _check(condition: bool, path: str, reason: str = "invalid") -> None:
    if not condition:
        raise DescriptionError(path, reason)


def _keys(data: Any, path: str, required: str, optional: str = "") -> None:
    _check(type(data) is dict, path, "expected-object")
    for key in required.split():
        _check(key in data, _path(path, key), "missing-field")
    _check(not data.keys() - (required + " " + optional).split(), path, "unknown-field")


def _name(value: Any, path: str) -> str:
    _check(type(value) is str and bool(_NAME.fullmatch(value)), path, "invalid-name")
    return value


def _scalar(value: Any, path: str) -> None:
    _check(type(value) in _SCALARS.values() and (type(value) is not float or math.isfinite(value)), path, "expected-scalar")


def _validate_json(value: Any, depth: int = 0) -> None:
    if depth > 48:
        raise ValueError
    if type(value) is list:
        for item in value:
            _validate_json(item, depth + 1)
    elif type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError
            _validate_json(item, depth + 1)
    elif value is not None:
        _scalar(value, "value")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _receipts(data: dict, path: str) -> frozenset[str]:
    receipts = data.get("receipts")
    if data.get("trust") != "fixed":
        _check("receipts" not in data, path, "unexpected-receipts")
        return frozenset()
    _check(type(receipts) is list and bool(receipts), path, "missing-receipts")
    accepted = set()
    for i, receipt in enumerate(receipts):
        location = f"{path}[{i}]"
        _keys(receipt, location, "content", "structuredContent")
        _check(type(receipt["content"]) is list, location + ".content")
        try:
            _validate_json(receipt)
            for block in receipt["content"]:
                answer_part(block)
            accepted.add(_canonical(receipt))
        except (ValueError, TypeError, OverflowError, AttributeError):
            raise DescriptionError(location, "invalid-receipt") from None
    return frozenset(accepted)


def _fields(data: Any, path: str, depth: int = 0) -> Mapping[str, Field]:
    _check(type(data) is dict, path, "expected-object")
    return MappingProxyType({_name(name, f"{path}[{i}]"): _field(value, f"{path}[{i}]", depth) for i, (name, value) in enumerate(data.items())})


def _delivery(data: dict, fields: Mapping[str, Field], path: str) -> Delivery:
    _keys(data, path, "name metadata", "content encoding item revision contract")
    _check("content" in data or "item" in data, path)
    _check(("encoding" in data) == ("content" in data) and data.get("encoding", "base64") == "base64", path + ".encoding")
    _check(("revision" in data) == ("contract" in data), path + ".contract")
    if "contract" in data:
        _check("item" in data, path + ".item")
        _name(data["contract"], path + ".contract")
    _check(type(data["metadata"]) is list, path + ".metadata")
    metadata = tuple(_name(key, path + ".metadata") for key in data["metadata"])
    sources = {key: _name(data[key], path + "." + key) for key in ("name", "content", "item", "revision") if key in data}
    names = [*metadata, *sources.values()]
    _check(len(set(names)) == len(names) and set(names) == fields.keys(), path, "field-conflict")
    for key, name in sources.items():
        spec = fields[name]
        role = "reference" if key in ("item", "revision") else "data"
        _check(spec.type == "string" and spec.role == role and not spec.nullable and spec.default is _MISSING, path + "." + key)
        if "item" in data and "content" in data and key != "name":
            _check(not spec.required, path + "." + key)
    _check(fields[data["name"]].required, path + ".name")
    _check(all(fields[k].type in _SCALARS and fields[k].role in ("data", "reference") for k in metadata), path + ".metadata")
    return Delivery(data["name"], tuple(sorted(metadata)), data.get("content"), data.get("encoding"), data.get("item"), data.get("revision"), data.get("contract"))


def _field(data: dict, path: str, depth: int, *, item: bool = False) -> Field:
    _check(depth < 12, path, "too-deep")
    _keys(data, path, "type role", "nullable unit fields items delivery" + ("" if item else " required default"))
    kind, role = data["type"], data["role"]
    _check(type(kind) is str and kind in _TYPES, path + ".type")
    _check(role in ("data", "text", "reference", "recipient", "amount", "notify", "attachment"), path + ".role")
    for name in ("required", "nullable"):
        _check(type(data.get(name, False)) is bool, path + "." + name)
    required, nullable = data.get("required", True), data.get("nullable", False)
    _check(("unit" in data) == (role == "amount"), path + ".unit")
    if role == "amount":
        _name(data["unit"], path + ".unit")
        _check(kind in ("number", "integer"), path + ".type")
    if role == "notify":
        _check(kind == "boolean", path + ".type")
    if role in ("reference", "recipient"):
        _check(kind in ("string", "integer"), path + ".type")
    if role == "text":
        _check(kind == "string", path + ".type")
    _check(("fields" in data) == (kind == "object"), path + ".fields")
    _check(("items" in data) == (kind == "array"), path + ".items")
    fields = _fields(data.get("fields", {}), path + ".fields", depth + 1)
    items = _field(data["items"], path + ".items", depth + 1, item=True) if kind == "array" else None
    sends = role in ("recipient", "notify") or any(child.can_send for child in fields.values()) or bool(items and items.can_send)
    default = data.get("default", _MISSING)
    if default is not _MISSING:
        _check(not required and (default == [] or kind in _SCALARS) and _matches(kind, default), path + ".default")
        if default == []:
            default = ()
    delivery = None
    if "delivery" in data:
        _check(kind == "object" and role == "attachment" and not nullable, path + ".delivery")
        delivery = _delivery(data["delivery"], fields, path + ".delivery")
    spec = Field(kind, role, data.get("unit"), required, nullable, default, fields, items, sends, delivery)
    if default is not _MISSING:
        _inspect(spec, _MISSING, path + ".default", [])
    return spec


def _reference(data: dict, fields: Mapping[str, Field], path: str) -> Reference:
    _keys(data, path, "tool from to recipients", "value")
    for key in ("tool", "from", "to"):
        _name(data[key], path + "." + key)
    source = fields.get(data["from"])
    _check(source is not None and source.role == "reference" and source.required and not source.nullable, path + ".from")
    parts = data["recipients"]
    _check(type(parts) is list and 1 <= len(parts) <= 12, path + ".recipients")
    if "value" in data:
        _scalar(data["value"], path + ".value")
    return Reference(data["tool"], data["from"], data["to"], tuple(_name(part, path + ".recipients") for part in parts), data.get("value", _MISSING))


def _leaves(fields: Mapping[str, Field], prefix: str = ""):
    for key, spec in fields.items():
        path = _path(prefix, key)
        while spec.items:
            spec = spec.items
        if spec.type == "object":
            yield from _leaves(spec.fields, path)
        else:
            yield path, spec


def _paths(data: dict, key: str, role: str, leaves: dict[str, Field], path: str) -> tuple[str, ...]:
    if key not in data:
        return ()
    location = path + "." + key
    paths = data[key]
    _check(type(paths) is list and 1 <= len(paths) <= 32, location)
    for name in paths:
        _check(type(name) is str and name in leaves, location)
        spec = leaves[name]
        _check(spec.role == role and spec.type == "string" and not spec.nullable and spec.default is _MISSING, location)
    _check(len(set(paths)) == len(paths), location)
    if role == "recipient":
        _check(set(paths) == {name for name, spec in leaves.items() if spec.role == role}, location, "incomplete-targets")
    return tuple(paths)


def _status(data: dict, path: str) -> Status:
    _keys(data, path, "tool field echo success failure")
    for key in ("tool", "field", "echo"):
        _name(data[key], path + "." + key)
    for key in ("success", "failure"):
        body = data[key]
        location = path + "." + key
        _check(type(body) is dict and 1 <= len(body) <= 16 and data["echo"] not in body, location)
        for name, value in body.items():
            _name(name, location)
            _scalar(value, location)
    success, failure = _canonical(data["success"]), _canonical(data["failure"])
    _check(success != failure, path, "conflicting-results")
    return Status(data["tool"], data["field"], data["echo"], success, failure)


def _recovery(data: dict, fields: Mapping[str, Field], path: str) -> Recovery:
    _keys(data, path, "effect", "work targets retry status")
    effect = _name(data["effect"], path + ".effect")
    leaves = dict(_leaves(fields))
    work = _paths(data, "work", "reference", leaves, path)
    targets = _paths(data, "targets", "recipient", leaves, path)
    retry = None
    if "retry" in data:
        entry = data["retry"]
        _keys(entry, path + ".retry", "field seconds")
        name = _name(entry["field"], path + ".retry.field")
        spec = fields.get(name)
        _check(spec is not None and spec.type == "string" and spec.role == "data" and not spec.required and not spec.nullable and spec.default is _MISSING, path + ".retry.field")
        seconds = entry["seconds"]
        _check(type(seconds) is int and 1 <= seconds <= 31_536_000, path + ".retry.seconds")
        retry = Retry(name, seconds)
    status = _status(data["status"], path + ".status") if "status" in data else None
    return Recovery(effect, work, targets, retry, status)


def _operation(data: dict, path: str, selector: str | None) -> Operation:
    _keys(data, path, "effect fields" + (" value" if selector else ""), "trust receipts lookup recovery")
    effect, trust = data["effect"], data.get("trust", "outside")
    _check(effect in ("lookup", "add", "change", "send"), _path(path, "effect"))
    _check(trust in ("outside", "internal", "fixed"), _path(path, "trust"))
    fields = _fields(data["fields"], _path(path, "fields"))
    _check(selector not in fields, _path(path, "fields"), "selector-conflict")
    lookup = _reference(data["lookup"], fields, _path(path, "lookup")) if "lookup" in data else None
    if any(f.can_send for f in fields.values()):
        _check(effect != "lookup" and (effect != "change" or lookup is not None), _path(path, "effect"), "recipient-conflict")
    recovery = None
    if "recovery" in data:
        _check(effect != "lookup", _path(path, "recovery"))
        recovery = _recovery(data["recovery"], fields, _path(path, "recovery"))
    return Operation(effect, fields, lookup, trust, _receipts(data, _path(path, "receipts")), selector, data.get("value"), recovery)


def _tool(data: dict) -> Tool:
    if type(data) is not dict or "selector" not in data:
        return Tool(None, MappingProxyType({(type(None), None): _operation(data, "", None)}))
    _keys(data, "tool", "selector variants")
    selector = _name(data["selector"], "selector")
    variants = data["variants"]
    _check(type(variants) is list and bool(variants), "variants")
    operations = {}
    for i, variant in enumerate(variants):
        path = f"variants[{i}]"
        operation = _operation(variant, path, selector)
        value = variant["value"]
        _scalar(value, path + ".value")
        key = type(value), value
        _check(key not in operations, path + ".value", "duplicate-selector")
        operations[key] = operation
    return Tool(selector, MappingProxyType(operations))


def _field_rule(spec: Field):
    children = {name: _field_rule(child) for name, child in spec.fields.items()}
    # Defaults and selectors cannot be null, so null uniquely represents absence.
    default = None if spec.default is _MISSING else spec.default
    rule = [spec.type, spec.role, spec.unit, spec.required, spec.nullable, default, children, _field_rule(spec.items) if spec.items else None]
    if spec.delivery:
        rule.append(spec.delivery)
    return rule


def _operation_rule(op: Operation):
    ref = op.lookup
    lookup = [ref.tool, ref.source, ref.target, ref.recipients, None if ref.value is _MISSING else ref.value] if ref else None
    rule = [op.effect, {name: _field_rule(spec) for name, spec in op.fields.items()}, lookup]
    if op.recovery:
        rule.append(op.recovery)
    return rule


def _validate_status_tools(tool: Tool, tools: dict[str, Tool]) -> None:
    for index, operation in enumerate(tool.variants.values()):
        if not operation.recovery or not operation.recovery.status:
            continue
        status = operation.recovery.status
        target = tools.get(status.tool)
        path = _path(f"variants[{index}]" if tool.selector else "", "recovery.status")
        _check(target is not None and target.selector is None, path, "missing-lookup")
        lookup = target.variants[type(None), None]
        _check(lookup.effect == "lookup" and lookup.lookup is None and lookup.fields.keys() == {status.field}, path, "incompatible-lookup")
        spec = lookup.fields[status.field]
        _check(spec.type == "string" and spec.role == "reference" and spec.required and not spec.nullable, path, "incompatible-lookup")


def parse_descriptions(value: Any, service_id: str) -> ServiceDescriptions:
    """Read one strictly decoded file. Isolate invalid definitions by original tool name."""
    _keys(value, "", "version service_id tools")
    _check(type(value["version"]) is int and value["version"] == 1, "version", "unsupported-version")
    _check(value["service_id"] == service_id and bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", service_id)), "service_id", "wrong-service")
    _check(type(value["tools"]) is dict, "tools", "expected-object")
    tools, faults, invalid = {}, [], set()
    coverage, trusts = {}, {}
    for index, (name, raw) in enumerate(value["tools"].items()):
        safe = f"tools[{index}]"
        try:
            safe = _name(name, "name")
            tool = _tool(raw)
        except DescriptionError as exc:
            faults.append(DescriptionFault(safe, exc.field, exc.reason))
            invalid.add(name)
            continue
        tools[name] = tool
    # Only independent lookup operations can be status targets. They cannot have recovery rules.
    for name, tool in list(tools.items()):
        try:
            _validate_status_tools(tool, tools)
        except DescriptionError as exc:
            faults.append(DescriptionFault(name, exc.field, exc.reason))
            invalid.add(name)
            del tools[name]
            continue
        rules, trusted = {}, {}
        for (_, value), operation in tool.variants.items():
            key = _canonical(value)
            rules[key] = _operation_rule(operation)
            if operation.trust != "outside":
                trusted[key] = [rules[key], operation.trust, sorted(operation.receipts)]
        coverage[name] = [tool.selector, rules]
        if trusted:
            trusts[name] = [tool.selector, trusted]
    return ServiceDescriptions(service_id, MappingProxyType(tools), tuple(faults), _digest(coverage), _digest(trusts), frozenset(invalid))


def _matches(kind: str, value: Any) -> bool:
    if kind == "number":
        return type(value) is int or type(value) is float and math.isfinite(value)
    return type(value) is _TYPES[kind]


def _inspect(spec: Field, value: Any, path: str, unresolved: list[str]) -> bool:
    """Validate every descendant even after a sending field has been found."""
    if value is _MISSING:
        _check(not spec.required, path, "missing-field")
        value = [] if spec.default == () else spec.default
    if value is _MISSING or value is None and spec.nullable:
        if spec.can_send:
            unresolved.append(path)
        return False
    _check(_matches(spec.type, value), path, "wrong-type")
    if spec.type == "object":
        sends = _inspect_fields(spec.fields, value, path, unresolved)
        if delivery := spec.delivery:
            _check(bool(value[delivery.name]), path, "missing-name")
            _check((delivery.content in value) != (delivery.item in value), path, "ambiguous-source")
            _check(delivery.revision not in value or delivery.item in value, path, "missing-item")
        return sends
    if spec.items:
        sends = False
        for index, item in enumerate(value):
            sends |= _inspect(spec.items, item, f"{path}[{index}]", unresolved)
        return sends
    if spec.role in ("reference", "recipient"):
        _check(value != "", path, "empty-reference")
    return spec.role == "recipient" or spec.role == "notify" and value is True


def _inspect_fields(fields: Mapping[str, Field], args: dict, path: str, unresolved: list[str], selector: str | None = None) -> bool:
    _check(all(type(k) is str and (k in fields or k == selector) for k in args), path or "arguments", "unknown-field")
    sends = False
    for name, spec in fields.items():
        sends |= _inspect(spec, args.get(name, _MISSING), _path(path, name), unresolved)
    return sends


def _select(tool: Tool, arguments: dict) -> Operation | None:
    value = None
    if tool.selector:
        _check(tool.selector in arguments, tool.selector, "missing-selector")
        value = arguments[tool.selector]
        _check(type(value) in _SCALARS.values() and any(t is type(value) for t, _ in tool.variants), tool.selector, "selector-type")
        _scalar(value, tool.selector)
    return tool.variants.get((type(value), value))


def _lookup(descriptions: ServiceDescriptions, operation: Operation, ref: Reference, arguments: dict, *, sends: bool) -> Classification:
    mapped = {ref.target: arguments[ref.source]}
    target = descriptions.tools.get(ref.tool)
    reason = "missing-lookup"
    if target:
        if target.selector and ref.value is not _MISSING and target.selector != ref.target:
            mapped[target.selector] = ref.value
        reason = "incompatible-lookup"
        if (ref.value is _MISSING) == (target.selector is None) and ref.target != target.selector:
            try:
                candidate = _select(target, mapped)
                if candidate and candidate.lookup:
                    reason = "dependent-lookup"
                elif candidate and candidate.effect == "lookup":
                    _inspect_fields(candidate.fields, mapped, "", [], target.selector)
                    reason = "lookup-required"
            except DescriptionError:
                pass
    return Classification("lookup", reason, ref.source, "send" if sends else operation.effect, operation=operation, lookup=Lookup(ref.tool, MappingProxyType(mapped), ref.recipients))


def classify(descriptions: ServiceDescriptions | None, tool_name: str, arguments: Any, *, faulty: bool = False) -> Classification:
    """Classify a single final call. Lookup evidence remains outstanding even for a valid mapping."""
    if faulty or descriptions and tool_name in descriptions._invalid:
        return Classification("faulty", "invalid-description")
    if not descriptions or tool_name not in descriptions.tools:
        return Classification("undescribed", "unknown-tool")
    tool = descriptions.tools[tool_name]
    unresolved = []
    try:
        _check(type(arguments) is dict, "arguments", "expected-object")
        operation = _select(tool, arguments)
        if operation is None:
            return Classification("undescribed", "unknown-selector")
        sends = _inspect_fields(operation.fields, arguments, "", unresolved, tool.selector)
    except DescriptionError as exc:
        return Classification("malformed", exc.reason, exc.field)
    if operation.lookup:
        return _lookup(descriptions, operation, operation.lookup, arguments, sends=sends)
    if unresolved:
        return Classification("malformed", "unknown-recipients", unresolved[0])
    return Classification("matched", "described", effect="send" if sends else operation.effect, trust=operation.trust, operation=operation)


def trusts_result(classification: Classification, result: Any, *, error: bool = False) -> bool:
    """Compare a complete parsed success before shortening. Never interpret a reply as proof of success."""
    if error or classification.status != "matched" or not classification.operation or classification.trust == "outside":
        return False
    try:
        _validate_json(result)
        if type(result) is not dict or type(result.get("content")) is not list or result.keys() - {"content", "structuredContent"}:
            return False
        return classification.trust == "internal" or _canonical(result) in classification.operation.receipts
    except (ValueError, TypeError, OverflowError):
        return False
