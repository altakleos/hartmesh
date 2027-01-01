"""Private checkpoint evidence. No message fields are accepted as evidence."""

import hashlib
import json
from contextlib import contextmanager
from contextvars import ContextVar
from threading import RLock
from typing import NamedTuple

from deerflow.runtime import instruction_history

LIMIT = 96
MAX_LINKS = instruction_history.MAX_LINKS
KEY = "_result_history_v1"


class Read(NamedTuple):
    run: str
    dispatch: str
    connection: str
    tool: str


def valid_read(row):
    return isinstance(row, (list, Read)) and len(row) == 4 and all(type(v) is str and 1 <= len(v) <= 256 for v in row)


class Contribution(NamedTuple):
    reads: frozenset[Read]
    unknown: bool
    instructions: frozenset[tuple[str, str]] = frozenset()
    instruction_gap: bool = False

    def merge(self, other):
        return Contribution(self.reads | other.reads, self.unknown or other.unknown, self.instructions | other.instructions, self.instruction_gap or other.instruction_gap)


class Transfer(NamedTuple):
    dispatch_id: str
    material: Contribution
    outside: bool = True


def active_history():
    active = _active.get()
    return active[1] if active and isinstance(active[1], History) else None


def contribution():
    active = _active.get()
    if active and isinstance(active[1], History):
        history = active[1]
        with history.lock, history.instructions.lock:
            return Contribution(frozenset(history.reads), history.unknown or history.incomplete, frozenset(history.instructions.items), history.instructions.unknown)
    return Contribution(frozenset(), True, instruction_gap=True)


def history_for_work(work):
    active = _active.get()
    return active_history() if active and active[0] == work else None


def for_work(work):
    """Only the selected server context may vouch for an action's inputs."""
    if history_for_work(work) is not None:
        return contribution()
    return Contribution(frozenset(), True, instruction_gap=True)


def inherit(material=None):
    """Forward earlier evidence without changing the identity of a read."""
    from uuid import uuid4

    from deerflow.mcp.call_checkpoint import _emit

    # Unverified excerpts and provider errors may quote saved instructions.
    _emit(Transfer(uuid4().hex, material or Contribution(frozenset(), True, instruction_gap=True)))


def _key(kind, ident, body):
    raw = json.dumps([kind, ident, body], sort_keys=True, default=str, ensure_ascii=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def _message(message):
    if message.type == "human":
        return _key("notification", None, message.content) + "." + _key("id", message.id, None)
    return _key(message.type, message.id, message.content)


class History:
    """One graph invocation. Each message points at a subset of a shared read table."""

    def __init__(self, run, stored=None, messages=(), summary=None):
        self.run = run
        self.lock = RLock()
        self.reads = set()
        self.instructions = instruction_history.Instructions()
        self.unknown = False
        self.incomplete = False
        self.links = {}
        self.compacted = None
        self.files = {}
        try:
            # File lookups fail closed on missing records. A damaged index
            # cannot invalidate unrelated message links.
            files = stored.get("files") if stored else None
            if type(files) is dict:
                self.files = dict(files)
            table = stored.get("reads") if stored else []
            links = stored.get("links") if stored else {}
            self.incomplete = bool(stored and stored.get("incomplete")) or type(table) is not list or type(links) is not dict
            if type(table) is not list:
                table = []
            if type(links) is not dict:
                links = {}
            prior_sources = bool(table) or any(link != ["0x0", False] for link in links.values())
            instructions = (stored or {}).get("instructions") or {}
            instruction_links = instructions.get("links") if type(instructions) is dict else None
            if type(instruction_links) is not dict:
                instruction_links = {}
            # Either private link establishes a delivery. Index the two
            # independent parts of a human carrier so an edit cannot erase it.
            notices = {}
            for index in (links, instruction_links):
                for key in index:
                    if type(key) is str and "." in key:
                        for part in key.split(".", 1):
                            notices.setdefault(part, set()).add(key)
            for msg in messages:
                if getattr(msg, "type", None) in ("ai", "tool", "human"):
                    key = _message(msg)
                    sources = {key}
                    if msg.type == "human" and key not in links and key not in instruction_links:
                        body, ident = key.split(".")
                        # Identical text can occur in independent turns.
                        # Only a stable message ID can carry known evidence
                        # across a partial match. A body alone leaves a gap.
                        matches = notices.get(ident) if msg.id else None
                        if not matches and body not in notices and not self.incomplete:
                            # Ordinary user text has no server delivery.
                            continue
                        sources = matches or sources
                    required = msg.type != "ai" or self.incomplete or prior_sources or key in instruction_links
                    for source in sources:
                        self.instructions.restore(instructions, key, source=source)
                        self._restore(key, links, table, required, source=source)
            if summary:
                self.instructions.restore(instructions, _key("summary", None, summary))
                self._restore(_key("summary", None, summary), links, table, True)
        except Exception:
            self.unknown = True
            self.instructions.unknown = True

    def _restore(self, key, links, table, required, *, source=None):
        source = source or key
        if source not in links:
            if required:
                self._bind(key, (), True)
            return
        try:
            rows, gap = instruction_history.linked_rows(table, links[source], LIMIT)
        except (TypeError, ValueError):
            self._bind(key, (), True)
            return
        sources = frozenset(Read(*item) for item in rows if valid_read(item))
        gap = gap or source != key or len(sources) != len(rows)
        self.reads.update(sources)
        self.unknown |= gap
        self._bind(key, sources, gap)

    def _bind(self, key, sources, gap):
        if key not in self.links and len(self.links) >= MAX_LINKS:
            oldest = next(iter(self.links))
            del self.links[oldest]
            self.incomplete = True
            self.unknown = True
        previous, lost = self.links.get(key, (frozenset(), False))
        self.links[key] = (previous.union(sources), gap or lost)
        self.unknown |= gap

    def receive(self, message, events, *, original=None):
        with self.lock:
            try:
                key = _message(message)
                if original is not None:
                    # Upload expansion retains the original message ID. Bind
                    # each version separately and carry earlier deliveries
                    # forward only into the expanded message.
                    before = _message(original)
                    self._bind(before, (), self.incomplete)
                    self.instructions.add((), self.incomplete, before)
                    self._bind(key, *self.links[before])
                    self.instructions.transfer(self.instructions, before, key)
                sources = set()
                gap = False
                for event in events:
                    if isinstance(event, Transfer):
                        gap |= event.material.unknown
                        self.instructions.add(event.material.instructions, event.material.instruction_gap, key)
                        for prior in event.material.reads:
                            if prior not in self.reads and len(self.reads) >= LIMIT:
                                gap = True
                                continue
                            self.reads.add(prior)
                            sources.add(prior)
                        continue
                    if not event.outside:
                        continue
                    item = Read(self.run, event.dispatch_id, event.connection_ref, event.tool)
                    if any(not isinstance(v, str) or not v or len(v) > 256 for v in item) or (item not in self.reads and len(self.reads) >= LIMIT):
                        gap = True
                        continue
                    self.reads.add(item)
                    sources.add(item)
                self._bind(key, sources, gap)
                self.instructions.add((), key=key)
            except Exception:
                self.incomplete = True
                self.unknown = True
                self.instructions.unknown = True

    def answer(self, message):
        with self.lock:
            self._bind(_message(message), self.reads, self.unknown)
            if not self.instructions.observed and _message(message) not in self.instructions.links:
                self.instructions.unknown = True
            self.instructions.derive(_message(message))

    def compact(self, messages, previous, text):
        with self.lock:
            try:
                inputs = History(self.run, self.dump(), messages, previous)
                self.compacted = _key("summary", None, text)
                self.links.pop(self.compacted, None)
                self._bind(self.compacted, inputs.reads, inputs.unknown)
                self.instructions.links.pop(self.compacted, None)
                self.instructions.derive(self.compacted, inputs.instructions)
            except Exception:
                self.incomplete = self.unknown = True
                self.instructions.unknown = True

    def summarize(self, text):
        with self.lock:
            self._bind(_key("summary", None, text), self.reads, self.unknown)
            self.instructions.derive(_key("summary", None, text))

    def dump(self):
        with self.lock:
            table = sorted(self.reads)
            masks = {item: 1 << i for i, item in enumerate(table)}
            return {
                "files": dict(self.files),
                "incomplete": self.incomplete,
                "reads": [list(item) for item in table],
                "links": {key: [hex(sum(masks[item] for item in items)), gap] for key, (items, gap) in self.links.items()},
                "instructions": self.instructions.dump(),
            }


_active = ContextVar("result_history", default=None)


@contextmanager
def bind(thread_id, history):
    token = _active.set((thread_id, history))
    try:
        with instruction_history.tracking(getattr(history, "instructions", None)):
            yield
    finally:
        _active.reset(token)


@contextmanager
def helper_history():
    """Share the private file index, never the parent's message or checkpoint scope."""
    parent = active_history()
    child = None
    if parent is not None:
        child = History(parent.run)
        with parent.lock:
            child.lock = parent.lock
            child.files = parent.files
            child.reads.update(parent.reads)
            child.unknown = parent.unknown or parent.incomplete
            with parent.instructions.lock:
                child.instructions.add(parent.instructions.items, parent.instructions.unknown)
    with bind(object(), child):
        yield child


def _current(config):
    active = _active.get()
    if active and isinstance(config, dict):
        args = config.get("configurable") or {}
        if args.get("thread_id") == active[0] and not args.get("checkpoint_ns"):
            return active[1]
    return None


def record_writes(config, writes):
    h = _current(config)
    if not isinstance(h, History):
        return
    try:
        for channel, values in writes:
            if channel == "summary_text" and isinstance(values, str) and values and _key("summary", None, values) != h.compacted:
                h.summarize(values)
            if channel == "messages":
                batch = values if isinstance(values, (list, tuple)) else [values]
                if any(getattr(item, "type", None) == "remove" for item in batch):
                    # Compaction rewrites the retained tail, without generating answers.
                    continue
                for msg in batch:
                    if getattr(msg, "type", None) == "ai":
                        h.answer(msg)
    except Exception:
        h.unknown = True


def automatic_summary(state, result):
    active = _active.get()
    if active and isinstance(active[1], History):
        active[1].compact(result.messages_to_summarize, state.get("summary_text"), result.summary_text)


def checkpoint_for_write(config, checkpoint):
    h = _current(config)
    if h is None:
        return checkpoint
    try:
        if isinstance(h, History):
            summary = checkpoint.get("channel_values", {}).get("summary_text")
            if summary and _key("summary", None, summary) not in h.links:
                h.summarize(summary)
            data = h.dump()
        else:
            data = h.get(KEY)
        if data:
            return {**checkpoint, KEY: data}
    except Exception:
        return {**checkpoint, KEY: {"incomplete": True}}
    return checkpoint


def evidence(checkpoint_tuple):
    return (getattr(checkpoint_tuple, "checkpoint", None) or {}).get(KEY)


@contextmanager
def carry(thread_id, stored):
    with bind(thread_id, {KEY: stored}):
        yield


@contextmanager
def state_edit(config):
    if _active.get() is not None:
        yield
    else:
        with bind((config.get("configurable") or {}).get("thread_id"), {}):
            yield


def remember_parent(config, checkpoint_tuple):
    h = _current(config)
    if isinstance(h, dict) and KEY not in h:
        h[KEY] = evidence(checkpoint_tuple)
    return checkpoint_tuple


async def selected(run, accessor, config, messages):
    try:
        if messages is None:
            messages = (await accessor.aget(config)).values.get("messages", [])
        checkpoint = await accessor.aget_tuple(config)
        summary = checkpoint.checkpoint["channel_values"].get("summary_text")
        return History(run, evidence(checkpoint), messages, summary)
    except Exception:
        history = History(run)
        history.unknown = True
        history.instructions.unknown = True
        return history


def branch_evidence(stored, original, values):
    from deerflow.sandbox.file_material import retained_blob

    before = original.get("messages") or []
    after = values.get("messages") or []
    after = getattr(after, "value", after)
    source = History("branch", stored, before, original.get("summary_text"))
    target = History("branch")
    target.incomplete = source.incomplete
    for old, new in zip(before, after):
        if getattr(old, "id", None) != getattr(new, "id", None) or not hasattr(old, "type"):
            continue
        # Only a saved output can be restored in the new workspace. Never
        # transplant the original workspace's live file identities.
        key = retained_blob(old, new)
        if key is not None and key in source.files:
            target.files[key] = source.files[key]
        if link := source.links.get(_message(old)):
            target.reads.update(link[0])
            target._bind(_message(new), *link)
            target.instructions.transfer(source.instructions, _message(old), _message(new))
    summary = values.get("summary_text")
    if summary:
        link = source.links.get(_key("summary", None, original.get("summary_text")), (frozenset(), True))
        target.reads.update(link[0])
        target._bind(_key("summary", None, getattr(summary, "value", summary)), *link)
        target.instructions.transfer(source.instructions, _key("summary", None, original.get("summary_text")), _key("summary", None, getattr(summary, "value", summary)))
    return target.dump()


async def branch_sources(accessor, snapshot, values):
    try:
        checkpoint = await accessor.aget_tuple(snapshot.config)
        return branch_evidence(evidence(checkpoint), snapshot.values, values)
    except Exception:
        return {"incomplete": True}


def notification(history, origin, payload):
    if origin is None:
        return payload
    from uuid import uuid4

    from langchain_core.messages import HumanMessage

    try:
        messages = list(payload["messages"])
        message = messages[-1]
        if isinstance(message, dict):
            message = {**message, "id": message.get("id") or str(uuid4())}
            carrier = HumanMessage(id=message["id"], content=message["content"])
        else:
            carrier = message = message if message.id else message.model_copy(update={"id": str(uuid4())})
        messages[-1] = message
        history.receive(carrier, origin if isinstance(origin, tuple) else (origin,))
        return {**payload, "messages": messages}
    except Exception:
        history.unknown = True
        return payload
