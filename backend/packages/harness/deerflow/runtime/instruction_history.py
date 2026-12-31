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
        from deerflow.mcp.tool_reviews import approved_ids

        with self.lock:
            if self.unknown:
                return False
            remaining = self.items.copy()
        if remaining:
            for approved in approved_ids(catalogue):
                remaining.discard(approved)
                if not remaining:
                    break
        return not remaining

    def add(self, values, gap=False, key=None):
        with self.lock:
            seen = set()
            for kind, digest in values:
                item = (kind, digest)
                if kind not in _KINDS or not isinstance(digest, str) or not _FINGERPRINT.fullmatch(digest) or (len(self.items) >= MAX_ITEMS and item not in self.items):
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

    def restore(self, stored, key):
        try:
            table = stored["items"]
            bits, gap = stored["links"][key]
            if len(table) > MAX_ITEMS or len(bits) > MAX_ITEMS // 4 + 2 or type(gap) is not bool:
                raise ValueError
            mask = int(bits, 16)
            if mask < 0 or mask.bit_length() > len(table):
                raise ValueError
            self.add([item for i, item in enumerate(table) if mask & (1 << i)], gap, key)
        except Exception:
            self.add((), True, key)

    def dump(self):
        with self.lock:
            table = sorted(self.items)
            masks = {item: 1 << i for i, item in enumerate(table)}
            return {"items": [list(item) for item in table], "links": {key: [hex(sum(masks[item] for item in items)), gap] for key, (items, gap) in self.links.items()}}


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
        ids = getattr(tool, "_instruction_ids", None) or {}
        target.add([(kind, ids.get(kind))])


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
