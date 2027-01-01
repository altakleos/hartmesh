"""Optional provider declarations for a narrow class of conditional edits."""

import re
from dataclasses import dataclass

from deerflow.mcp.tool_descriptions import _MISSING, _canonical, _check, _digest, _keys, _name, _scalar, _validate_json


@dataclass(frozen=True, repr=False)
class Mapping:
    contract: str
    tool: str
    coverage: str
    trust: str
    destination: str
    selector: str
    read_schema: str
    write_schema: str
    condition: str
    slots: frozenset[str]
    reference: str
    instance: str
    allocation: str
    revision: str
    terms: tuple[str, ...]
    replacement: str | None


def _mapping(entry, descriptions, name, raw):
    _name(name, "tool")
    _keys(raw, "", "contract coverage trust read_schema write_schema condition reference instance allocation revision terms", "value replacement")
    _validate_json(raw)
    for key in ("contract", "condition", "reference", "instance", "allocation", "revision"):
        _name(raw[key], key)
    for key in ("read_schema", "write_schema"):
        _check(type(raw[key]) is str and re.fullmatch("[0-9a-f]{64}", raw[key]), key)
    _check(raw["coverage"] == descriptions.coverage and raw["trust"] == descriptions.trust, "coverage")
    tool = descriptions.tools.get(name)
    _check(tool and bool(tool.selector) == ("value" in raw), "tool")
    value = raw.get("value")
    if tool.selector:
        _scalar(value, "value")
    op = tool.variants.get((type(value), value))
    _check(op and op.effect == "change" and op.lookup and op.lookup.tool != name, "tool")
    ref = op.lookup
    read = descriptions.tools.get(ref.tool)
    _check(read and bool(read.selector) == (ref.value is not _MISSING), "lookup")
    variant = ref.value if read.selector else None
    lookup = read.variants.get((type(variant), variant))
    _check(lookup and lookup.effect == "lookup" and not lookup.lookup and lookup.fields.keys() == {ref.target}, "lookup")
    target = lookup.fields[ref.target]
    _check(target.role == "reference" and target.required and not target.nullable and target.type == op.fields[ref.source].type, "lookup")
    terms = raw["terms"]
    _check(type(terms) is list and 1 <= len(terms) <= 32, "terms")
    names = [_name(key, "terms") for key in terms] + [raw[k] for k in ("reference", "instance", "allocation", "revision")] + [ref.recipients[-1]]
    _check(len(set(names)) == len(names), "terms")
    replacement = None
    if "replacement" in raw:
        replacement = _name(raw["replacement"], "replacement")
        _check(replacement in op.fields, "replacement")
    retry = op.recovery.retry.field if op.recovery and op.recovery.retry else None
    slots = set()
    for key, spec in op.fields.items():
        _check(not spec.nullable and spec.default is _MISSING, "fields")
        if key == replacement:
            _check(spec.role == "data" and spec.items and spec.items.role == "recipient" and spec.items.type == "string" and not spec.items.nullable, "replacement")
        elif key == retry:
            continue
        elif not spec.required:
            _check(spec.role == "reference" and spec.type == "string", "condition")
            slots.add(key)
        else:
            _check(key == ref.source or (spec.type not in ("array", "object") and spec.role in ("text", "amount", "data")), "fields")
    _check(raw["condition"] in slots, "condition")
    # The adapter independently pins every declaration except the choice among
    # its equivalent slots. The actual slot is part of the saved preparation.
    contract = _digest([entry.id, entry.mcp_url, name, {k: v for k, v in raw.items() if k != "condition"}])
    return Mapping(
        contract=contract,
        tool=name,
        coverage=descriptions.coverage,
        trust=descriptions.trust,
        destination=entry.mcp_url,
        selector=_canonical(value),
        slots=frozenset(slots),
        terms=tuple(terms),
        replacement=replacement,
        **{key: raw[key] for key in ("read_schema", "write_schema", "condition", "reference", "instance", "allocation", "revision")},
    )


def parse_conditions(data, entry, descriptions):
    _keys(data, "", "version service_id destination tools")
    _check(type(data["version"]) is int and data["version"] == 1, "version")
    _check(entry and data["service_id"] == entry.id and data["destination"] == entry.mcp_url and descriptions, "service_id")
    _check(type(data["tools"]) is dict and 1 <= len(data["tools"]) <= 128, "tools")
    mappings, invalid = {}, []
    for index, (name, raw) in enumerate(data["tools"].items()):
        try:
            mappings[name] = _mapping(entry, descriptions, name, raw)
        except ValueError:
            invalid.append(index)
    return mappings, invalid
