"""Join evidence to the bytes actually delivered after a file was selected."""

import hashlib
import json
import os
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import uuid4

from deerflow.runtime.result_history import Contribution, Read, Transfer, active_history
from deerflow.sandbox import file_material as files
from deerflow.sandbox.file_records import MAX_RECORDS, MAX_TOTAL


def receive(message, origins):
    from deerflow.runtime.tool_sources import _sink

    history = active_history()
    sink = history.receive if history is not None else _sink.get()
    if sink and origins:
        sink(message, tuple(Transfer(uuid4().hex, origin) for origin in origins))


def reading_image(runtime, path):
    return files.reading(files.locate(runtime, path))


def _key(runtime, path, metadata):
    context = runtime.context or {}
    payload = ["viewed-image-v1", context.get("user_id"), context.get("thread_id"), path, metadata]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def saved_image(runtime, path, metadata, origin):
    """Save proof for a subsequent verified blob. The receipt conveys no pixels."""
    history = active_history()
    if history is None:
        return
    try:
        if not metadata.get("blob_ref"):
            origin = files.GAP
        key = _key(runtime, path, metadata)
        record = [[list(row) for row in sorted(origin.reads)], origin.unknown]
        with history.lock:
            if key in history.files and history.files[key] != record:
                # Indistinguishable receipts need not share the same origin.
                record = [[], True]
            history.files[key] = record
            while len(history.files) > MAX_RECORDS or len(json.dumps(history.files)) > MAX_TOTAL:
                del history.files[next(iter(history.files))]
    except Exception:
        return


def metadata_only(runtime, path, metadata, carrier):
    """A validated path and media type are independent of the omitted bytes."""
    history = active_history()
    if history is not None:
        try:
            with history.lock:
                if _key(runtime, path, metadata) in history.files:
                    return
        except Exception:
            pass
    receive(carrier, [files.GAP])


@dataclass
class _Image:
    runtime: object
    stack: ExitStack
    origin: Contribution = files.GAP
    verify: Callable[[bytes], Contribution] | None = None


_current = ContextVar("image_delivery", default=None)


@contextmanager
def image(runtime, path, metadata):
    current = _Image(runtime, ExitStack())
    history = active_history()
    if history is not None:
        try:
            with history.lock:
                rows, unknown = history.files[_key(runtime, path, metadata)]
                current.origin = Contribution(frozenset(Read(*row) for row in rows), unknown)
        except Exception:
            current.origin = files.GAP
    token = _current.set(current)
    try:
        with current.stack:
            yield current
    finally:
        _current.reset(token)


def watch_live(path):
    """A failed blob lookup cannot vouch for a fresh read, even on equal hashes."""
    current = _current.get()
    if current is not None:
        current.origin = files.GAP
        current.verify = current.stack.enter_context(reading_image(current.runtime, path))


def encoded(data):
    current = _current.get()
    if current is not None and current.verify is not None:
        current.origin = current.verify(data)


def outline(runtime, path, extract):
    from deerflow.utils.file_outline import _outline_observer

    origin = files.GAP

    @contextmanager
    def observe(markdown, stream):
        nonlocal origin
        # The preview may reopen the document after a headingless first pass.
        origin = files.GAP
        try:
            location = files.locate(runtime, "/mnt/user-data/uploads/" + markdown.name)
            stamp = files.before(location)
            fd = stream.fileno()
            verified = stamp and stamp == files._stamp(fd)
        except Exception:
            verified = False
        yield
        if verified:
            try:
                data = os.pread(fd, stamp[-1], 0)
                if files._stamp(fd) == stamp:
                    origin = files.lookup(location, stamp, data)
            except Exception:
                origin = files.GAP

    token = _outline_observer.set(observe)
    try:
        headings, preview = extract(path)
        return headings, preview, origin
    finally:
        _outline_observer.reset(token)
