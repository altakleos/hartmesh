"""Server-only instruction provenance. Separate from operational service reads."""

from __future__ import annotations

import hashlib
import re
from contextlib import contextmanager
from contextvars import ContextVar
from threading import RLock

MAX_ITEMS = 1024
MAX_LINKS = 256
_KINDS = {"name", "hint", "definition"}
_FINGERPRINT = re.compile("[0-9a-f]{64}")
_SCOPED = re.compile("[0-9a-f]{64}:[0-9a-f]{64}")


def stored_rows(table, limit, indices=None):
    """Writers persist distinct rows. Ambiguous references affect only their users."""
    if type(table) is not list:
        return [], True
    if indices is None:
        indices = range(min(len(table), limit))
    selected = {i for i in indices[:limit] if type(i) is int}
    rows = []
    seen = set()
    repeated = set()
    for i, row in enumerate(table[:limit]):
        if not isinstance(row, (list, tuple)) or len(row) not in (2, 4) or not all(type(v) is str for v in row):
            continue
        identity = tuple(row)
        if identity in seen:
            repeated.add(identity)
        seen.add(identity)
        if i in selected:
            rows.append(row)
    gap = len(table) > limit or len(rows) != len(indices) or any(tuple(row) in repeated for row in rows)
    return rows, gap


def linked_rows(table, link, limit):
    """An intact mask still identifies evidence when its gap flag is missing."""
    bits = link[0] if type(link) is list and link else link
    if type(bits) is not str or not re.fullmatch("0x(?:0|[1-9a-f][0-9a-f]*)", bits):
        raise ValueError
    digits = (limit + 3) // 4
    mask = int(bits[max(2, len(bits) - digits) :], 16)
    rows, gap = stored_rows(table, limit, [i for i in range(mask.bit_length()) if mask & (1 << i)])
    return rows, gap or len(bits) > digits + 2 or type(link) is not list or len(link) != 2 or link[1] is not False


class Instructions:
    """Each retained message points into a bounded set of exact contributions."""

    def __init__(self):
        self.items = set()
        self.unknown = False
        self.observed = False
        self.search: tuple[bytes, list[tuple[bytes, str | None]]] | None = None
        self.links = {}
        self.lock = RLock()

    def covered(self, catalogue):
        """Re-evaluate the effective versions against the *current* pack."""
        with self.lock:
            return not self.unknown and not self.unmatched(catalogue)

    def unmatched(self, catalogue):
        from deerflow.mcp.tool_reviews import approved_ids

        with self.lock:
            remaining = {(kind, identifier.rsplit(":", 1)[-1]) for kind, identifier in self.items}
        if remaining:
            for approved in approved_ids(catalogue):
                remaining.discard(approved)
                if not remaining:
                    break
        return remaining

    def add(self, values, gap=False, key=None):
        with self.lock:
            seen = set()
            for pair in values:
                if type(pair) not in (list, tuple) or len(pair) != 2 or type(pair[0]) is not str:
                    gap = True
                    continue
                kind, digest = pair
                item = (kind, digest)
                if kind not in _KINDS or not isinstance(digest, str) or not (_FINGERPRINT.fullmatch(digest) or (kind == "definition" and _SCOPED.fullmatch(digest))) or (len(self.items) >= MAX_ITEMS and item not in self.items):
                    gap = True
                    continue
                self.items.add(item)
                seen.add(item)
            if key is not None:
                if key not in self.links and len(self.links) >= MAX_LINKS:
                    del self.links[next(iter(self.links))]
                    gap = True
                before, missing = self.links.get(key, (frozenset(), False))
                self.links[key] = (before.union(seen), missing or gap)
            self.unknown |= gap

    def derive(self, key, source=None):
        source = source or self
        with source.lock:
            self.add(source.items, source.unknown, key)

    def transfer(self, source, old, new):
        self.add(*source.links.get(old, ((), True)), key=new)

    def restore(self, stored, key, *, source=None):
        try:
            source = source or key
            rows, gap = linked_rows(stored["items"], stored["links"][source], MAX_ITEMS)
            # Earlier writers could lose producer instructions even in a
            # summary with valid fingerprints and a clear gap bit.
            self.add(rows, gap or source != key or stored.get("producer") is not True, key)
        except Exception:
            self.add((), True, key)

    def dump(self):
        with self.lock:
            table = sorted(self.items)
            masks = {item: 1 << i for i, item in enumerate(table)}
            return {"producer": True, "items": [list(item) for item in table], "links": {key: [hex(sum(masks[item] for item in items)), gap] for key, (items, gap) in self.links.items()}}


_active: ContextVar[Instructions | None] = ContextVar("instruction_history", default=None)
_pending: ContextVar[Instructions | None] = ContextVar("instruction_delivery", default=None)


@contextmanager
def tracking(ledger):
    token = _active.set(ledger)
    try:
        yield
    finally:
        _active.reset(token)


@contextmanager
def delivery():
    pending = Instructions()
    token = _pending.set(pending)
    try:
        yield pending
    finally:
        _pending.reset(token)


def saved(target, content):
    """The full output is recorded before its preview replaces it."""
    pending = _pending.get()
    if pending is None:
        target.add((), True)
        return
    with pending.lock:
        target.add(pending.items, pending.unknown)
        if pending.search:
            original, candidates = pending.search
            if isinstance(content, str) and _digest(content) == original:
                target.add(("definition", identity) for _, identity in candidates)
            else:
                target.add((), True)


def delivered(key, message):
    target = _active.get()
    pending = _pending.get()
    if target and pending:
        target.derive(key, pending)
        if pending.search:
            original, candidates = pending.search
            try:
                changed = not isinstance(message.content, str) or _digest(message.content) != original
                expected = {block for block, _ in candidates}
                visible = expected.intersection(_blocks(message.text)) if changed else expected
                target.add([("definition", identity) for block, identity in candidates if block in visible], changed, key)
            except Exception:
                target.add((), True, key)


@contextmanager
def helper(child=None):
    parent = _pending.get()
    child = child or Instructions()

    def forward():
        if parent:
            with child.lock:
                parent.add(child.items, child.unknown)

    with tracking(child), delivery():
        yield forward


def _observe(target, tool, kind):
    from deerflow.tools.mcp_metadata import is_mcp_tool

    if is_mcp_tool(tool):
        from deerflow.mcp.tool_reviews import instruction_id

        target.add([(kind, instruction_id(tool, kind))])


def _digest(text):
    return hashlib.sha256(text.encode()).digest()


def _blocks(content):
    """Complete top-level objects from tool_search's indent=2 JSON array.

    A nested object has deeper indentation and strings cannot introduce raw
    newlines. A budgeted head and tail can each retain whole definitions.
    """
    start = None
    for match in re.finditer(r"^  ([{}])", content, re.MULTILINE):
        if match[1] == "{":
            start = match.start()
        elif start is not None:
            yield _digest(content[start : match.end()])
            start = None


def search_results(tools, content):
    """Keep private fingerprints until the final tool message is known."""
    from deerflow.mcp.tool_reviews import instruction_id
    from deerflow.tools.mcp_metadata import is_mcp_tool

    pending = _pending.get()
    if pending:
        try:
            candidates = []
            for block, tool in zip(_blocks(content), tools, strict=True):
                if is_mcp_tool(tool):
                    if len(candidates) >= MAX_ITEMS:
                        pending.unknown = True
                        break
                    candidates.append((block, instruction_id(tool, "definition")))
            if candidates:
                pending.search = (_digest(content), candidates)
        except Exception:
            pending.unknown = True


def model_request(request):
    """Only the filtered binding and the names in the actual system prompt."""
    ledger = _active.get()
    if ledger is None:
        return
    try:
        ledger.observed = True
        system = "\n".join([getattr(request.system_message, "text", ""), *(msg.text for msg in request.messages if getattr(msg, "type", None) == "system")])
        names = set(system.splitlines())
        for tool in request.tools:
            _observe(ledger, tool, "definition")
            if "<mcp_routing_hints>" in system and getattr(tool, "name", None) and f"`{tool.name}`" in system:
                _observe(ledger, tool, "hint")
            # The search function closes over the authorized catalogue. User and
            # service metadata cannot introduce an entry or certify its identity.
            deferred = getattr(getattr(tool, "func", None), "_deferred_tools", ())
            for candidate in deferred:
                if candidate.name in names:
                    _observe(ledger, candidate, "name")
                if f"`{candidate.name}`" in system and "<mcp_routing_hints>" in system:
                    _observe(ledger, candidate, "hint")
    except Exception:
        ledger.unknown = True
