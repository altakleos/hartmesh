"""Exact optional reviews of original service definitions. No permission decisions."""

from __future__ import annotations

import hashlib
import json
import math
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from deerflow.mcp.service_catalog import TOOL_NAME, ServiceEntry

MAX_TOOLS = 2048
MAX_BYTES = 4 * 1024**2
MAX_VERSION = 256 * 1024
MAX_APPROVALS = 32


def review_number(text):
    """Do not let distinct decimal values collapse to the same Python number."""
    value = float(text)
    try:
        if math.isfinite(value) and Decimal(text) == Decimal(str(value)):
            return value
    except InvalidOperation:
        pass
    raise ValueError("Unsupported number")


def ambiguous_listing(body):
    from deerflow.mcp.service_pack import _invalid_constant, _unique_object

    try:
        json.loads(body, object_pairs_hook=_unique_object, parse_float=review_number, parse_constant=_invalid_constant)
    except (ValueError, RecursionError):
        return True
    return False


@dataclass(frozen=True, repr=False)
class ToolReview:
    approved: dict[str, dict]
    use: str | None = None


def _encode(value):
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except (ValueError, TypeError, RecursionError):
        raise ValueError("Invalid review data") from None


def _digest(value):
    return hashlib.sha256(_encode(value)).hexdigest()


def service_identity(entry: ServiceEntry) -> str:
    """Bind the service contract, excluding local labels, grants and presentation."""
    fields = entry.model_dump(mode="json", exclude={"name", "description", "display", "account_label", "verified", "omitted", "tools", "actions"})
    for key in fields.get("key_fields") or ():
        key.pop("label", None)
    return _digest(fields)


def _name(value):
    return isinstance(value, str) and len(value) <= 128 and TOOL_NAME.fullmatch(value)


def version(definition: dict) -> str:
    if not isinstance(definition, dict) or not _name(definition.get("name")) or not isinstance(definition.get("inputSchema"), dict) or definition["inputSchema"].get("type") != "object":
        raise ValueError("Invalid tool")
    data = _encode(definition)
    if len(data) > MAX_VERSION:
        raise ValueError("Tool too large")
    if "description" in definition and not isinstance(definition["description"], str):
        raise ValueError("Invalid description")
    if "outputSchema" in definition and not isinstance(definition["outputSchema"], dict):
        raise ValueError("Invalid output schema")
    return hashlib.sha256(data).hexdigest()


# Only follow edges defined by JSON Schema. Keys under properties are field names.
_MAPS = {"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"}
_ARRAYS = {"prefixItems", "allOf", "anyOf", "oneOf"}
_SINGLES = {"items", "additionalProperties", "additionalItems", "contains", "propertyNames", "if", "then", "else", "not", "unevaluatedProperties", "unevaluatedItems", "contentSchema"}


def _schema(node):
    if not isinstance(node, dict):
        return node
    result = {}
    for key, value in node.items():
        if key == "description" and isinstance(value, str):
            continue
        if key in _MAPS and isinstance(value, dict):
            value = {name: _schema(child) for name, child in value.items()}
        elif key in _ARRAYS and isinstance(value, list):
            value = [_schema(child) for child in value]
        elif key in _SINGLES:
            value = _schema(value)
        result[key] = value
    return result


def _structure(tool):
    return _encode({key: _schema(value) if key in {"inputSchema", "outputSchema"} else value for key, value in tool.items() if key != "description" or not isinstance(value, str)})


def wording_only(before: dict, after: dict) -> bool:
    try:
        return _structure(before) == _structure(after)
    except (RecursionError, ValueError):
        return False


def _review(name, record):
    if not _name(name) or not isinstance(record, dict) or record.keys() - {"approved", "use"}:
        raise ValueError
    definitions = record.get("approved")
    if not isinstance(definitions, list) or not 1 <= len(definitions) <= MAX_APPROVALS:
        raise ValueError
    approved = {}
    for definition in definitions:
        key = version(definition)
        if key in approved or definition["name"] != name:
            raise ValueError
        approved[key] = definition
    if "use" in record and (not isinstance(record["use"], str) or record["use"] not in approved):
        raise ValueError
    return ToolReview(approved, record.get("use"))


def parse_reviews(data: dict, entry: ServiceEntry) -> tuple[dict[str, ToolReview], list[int]]:
    if (
        not isinstance(data, dict)
        or data.keys() != {"version", "service", "identity", "tools"}
        or type(data["version"]) is not int
        or data["version"] != 1
        or data["service"] != entry.id
        or data["identity"] != service_identity(entry)
        or not isinstance(data["tools"], dict)
        or len(data["tools"]) > MAX_TOOLS
    ):
        raise ValueError("Invalid tool review file or changed service identity")
    reviews = {}
    faults = []
    for index, (name, item) in enumerate(data["tools"].items(), 1):
        try:
            reviews[name] = _review(name, item)
        except ValueError:
            faults.append(index)
    return reviews, faults


def review_changes(current, previous):
    lines = []
    for service in sorted(current.keys() | previous.keys()):
        old = previous.get(service, {})
        new = current.get(service, {})
        before = {key for review in old.values() for key in review.approved}
        after = {key for review in new.values() for key in review.approved}
        changed = sum(getattr(old.get(name), "use", None) != getattr(new.get(name), "use", None) for name in old.keys() | new.keys())
        if before != after or changed:
            lines.append(f"{service}: tool reviews: {len(after - before)} added, {len(before - after)} withdrawn, {changed} wording selections changed")
    return lines


@dataclass(repr=False)
class Listing:
    """Bound retained raw data across pages, including fields dropped by the SDK."""

    tools: list[dict] = field(default_factory=list)
    size: int = 2

    def extend(self, page):
        if self.size > MAX_BYTES:
            return False
        if not page:
            return True
        if len(self.tools) + len(page) <= MAX_TOOLS:
            try:
                self.size += len(_encode(page)) - 2 + int(bool(self.tools))
            except ValueError:
                self.size = MAX_BYTES + 1
            if self.size <= MAX_BYTES:
                self.tools.extend(page)
                return True
        self.size = MAX_BYTES + 1
        self.tools.clear()
        return False


@dataclass(repr=False)
class _Capture:
    tools: list[dict] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    digest: str = ""
    seen: int = 0
    complete: bool = False


_capture: ContextVar[_Capture | None] = ContextVar("tool_review_capture", default=None)


@contextmanager
def capture_listing():
    """Require one complete authorized listing in this scope."""
    capture = _Capture()
    token = _capture.set(capture)
    try:
        yield capture
        if not capture.complete or capture.seen != 1:
            raise ValueError("No complete listing")
    finally:
        _capture.reset(token)


def _ids(identity, name, fingerprint):
    return {
        "name": _digest([identity, name]),
        # Routing hints contain a service name and local keywords only.
        "hint": _digest([identity, name, "routing"]),
        "definition": _digest([identity, name, fingerprint]),
    }


def delivered_id(identity, name, fingerprint):
    return _digest(["delivered", identity, name, fingerprint])


def instruction_id(tool, kind):
    ids = getattr(tool, "_instruction_ids", None) or {}
    if kind == "definition" and "visible" in ids:
        if ids["visible"] != _digest([tool.description, tool.args_schema]):
            return None
    return ids.get(kind)


def approved_ids(catalogue):
    for service, reviews in catalogue.reviews.items():
        entry = catalogue.entry(service, "own")
        if entry is None:
            continue
        identity = service_identity(entry)
        for name, review in reviews.items():
            for fingerprint in review.approved:
                yield from _ids(identity, name, fingerprint).items()
                yield "definition", delivered_id(identity, name, fingerprint)


def covers(catalogue, kind, identifier):
    return (kind, identifier) in approved_ids(catalogue)


def _ordered(live, approved):
    """Copy approved prose while retaining the service's property order."""
    if isinstance(live, dict):
        keys = [key for key in live if key in approved] + [key for key in approved if key not in live]
        return {key: _ordered(live.get(key), approved[key]) for key in keys}
    if isinstance(live, list):
        return [_ordered(a, b) for a, b in zip(live, approved, strict=True)]
    return approved


@dataclass(repr=False)
class Presentation:
    ids: dict[str, str]
    replacement: dict | None

    def apply(self, tool):
        if self.replacement:
            tool.description = self.replacement.get("description", "")
            tool.args_schema = self.replacement["inputSchema"]
        tool._instruction_ids = self.ids


def presentations(catalogue, entry, listing, complete, allowed):
    """Compare once per successful authorized listing, before model conversion."""
    import logging
    from collections import Counter

    reviews = catalogue.reviews.get(entry.id, {})
    identity = service_identity(entry)
    result = {}
    changed = replaced = 0
    names = Counter(item["name"] for item in listing if isinstance(item, dict) and _name(item.get("name")))
    valid = complete and len(names) == len(listing) <= MAX_TOOLS
    for item in listing:
        try:
            current = version(item)
            name = item["name"]
            if names[name] != 1:
                valid = False
                continue
            review = reviews.get(name)
            selected = review.approved.get(review.use) if review and review.use else None
            replacement = None
            if complete and selected and current != review.use and wording_only(item, selected):
                replacement = _ordered(item, selected)
                replaced += 1
            if review and (current not in review.approved or (review.use and review.use != current)):
                changed += 1
            if complete:
                result[name] = Presentation(_ids(identity, name, review.use if replacement else current), replacement)
        except (ValueError, RecursionError):
            valid = False
    if reviews and (changed or replaced or len(result) != len(listing) or reviews.keys() != result.keys()):
        logging.getLogger(__name__).warning(
            "connections: %s: tool reviews: %d changed, %d replaced, %d new, %d absent, %d unreviewable", entry.id, changed, replaced, len(result.keys() - reviews.keys()), len(reviews.keys() - result.keys()), len(listing) - len(result)
        )
    capture = _capture.get()
    if capture is not None:
        capture.seen += 1
        if capture.seen == 1 and valid and catalogue.verification:
            capture.names = list(names)
            capture.digest = _digest(listing)
            capture.tools.extend(item for item in listing if allowed is None or item["name"] in allowed)
            capture.complete = True
    return result
