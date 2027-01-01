"""Version checks within the current host admission, outside the sandbox."""

import hashlib
import json
import os
import stat
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from deerflow.runtime.instruction_history import MAX_ITEMS, Instructions, stored_rows
from deerflow.runtime.result_history import LIMIT, Contribution, Read, active_history, contribution, valid_read
from deerflow.sandbox.file_records import MAX_RECORDS, MAX_TOTAL, private, publication, publish, records

GAP = Contribution(frozenset(), True, instruction_gap=True)
MAX_CHECK = 1024 * 1024
_export = ContextVar("file_export", default=None)


@contextmanager
def library_copy(home, source):
    token = _export.set(dict(home=home, source=source))
    try:
        yield
    finally:
        _export.reset(token)


def exported(volume, identity, path, read):
    entry = _export.get()
    if entry is None or entry["home"] != identity or entry["source"] != path:
        return read()
    location = on_volume(volume, path)
    with reading(location) as verify:
        value = read()
        if isinstance(value[0], bytes) and len(value[0]) <= MAX_CHECK:
            entry.update(digest=hashlib.sha256(value[0]).digest(), origin=verify(value[0]))
    return value


@contextmanager
def saving_copy(volume, identity, path, data):
    entry = _export.get()
    if entry and entry["home"] == identity and len(data) <= MAX_CHECK and entry.get("digest") == hashlib.sha256(data).digest():
        with copying(on_volume(volume, path), data, entry["origin"]):
            yield
    else:
        yield


@dataclass(frozen=True)
class Location:
    root: Path
    name: str
    owner: str
    expected: tuple[int, int] | None = None

    control: int | None = None

    def key(self):
        return hashlib.sha256(json.dumps([self.owner, self.name]).encode()).hexdigest()

    @contextmanager
    def opened(self, *, parent_only=False, watch=None):
        parts = self.name.split("/")
        if any(p in {"", ".", ".."} for p in parts):
            raise ValueError
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(self.root, flags | os.O_DIRECTORY)
        try:
            base = os.fstat(fd)
            if self.expected and (base.st_dev, base.st_ino) != self.expected:
                raise ValueError
            for index, part in enumerate(parts):
                if watch:
                    watch(fd)
                if parent_only and index + 1 == len(parts):
                    break
                child = os.open(part, flags | (os.O_DIRECTORY if index + 1 < len(parts) else 0), dir_fd=fd)
                os.close(fd)
                fd = child
                if os.fstat(fd).st_dev != base.st_dev:
                    raise ValueError
            yield fd
        finally:
            os.close(fd)


def on_volume(volume, name):
    try:
        return Location(volume.data_path, name, volume.backing_handle, (volume.device, volume.root_inode), volume.control_inode)
    except Exception:
        return None


def locate(runtime, path):
    if active_history() is None:
        return None
    try:
        from deerflow.agent_instances.runtime import current_environment
        from deerflow.config.paths import get_paths
        from deerflow.sandbox.tools import _resolve_runtime_thread_id, _resolved_user_id

        env = current_environment()
        if env:
            provider = env.provider
            for record in provider.baseline._native_creation.residents.records():
                if record.attachment_id != env.attachment_id:
                    continue
                for root in record.roots:
                    if root.space_id == env.execution.instance.home_id and root.generation == env.execution.home_generation and path.startswith(root.destination + "/"):
                        return Location(Path(root.source), path[len(root.destination) + 1 :], root.backing_handle, (root.device, root.root_inode), root.control_inode)
            return None
        thread = _resolve_runtime_thread_id(runtime)
        user = _resolved_user_id(runtime)
        mounts = get_paths().mounts(thread, user_id=user)
        for base, dest, _ in mounts.binds:
            if path.startswith(dest + "/"):
                volume = mounts.company if dest == "/mnt/user-data/shared" else mounts.user
                name = str(Path(base).relative_to(volume.data_path)) + "/" + path[len(dest) + 1 :]
                return on_volume(volume, name) or Location(volume.data_path, name, volume.spec.filesystem_uuid, (volume.device, volume.root_inode))
    except Exception:
        return None
    return None


def _stamp(fd):
    st = os.fstat(fd)
    if st.st_nlink != 1 or not stat.S_ISREG(st.st_mode) or st.st_size > MAX_CHECK:
        raise ValueError
    return [st.st_dev, st.st_ino, st.st_ctime_ns, st.st_mtime_ns, st.st_size]


def before(location):
    if location is not None:
        try:
            with location.opened() as fd:
                return _stamp(fd)
        except Exception:
            return None


# Preserve the four-value record shape for older readers. Their direct
# append path decodes items as a set, so it cannot reproduce this pair.
# A single surviving marker cannot attest to the new producer's inputs.
_COVERAGE = [["producer", "v2"], ["producer", "v2"]]


def pack(origin):
    rows = [list(row) for row in sorted(origin.reads)[:LIMIT]]
    items = [list(item) for item in sorted(origin.instructions)[:MAX_ITEMS]]
    gap = origin.instruction_gap or len(items) < len(origin.instructions)
    return [rows, origin.unknown or len(rows) < len(origin.reads), items + [marker.copy() for marker in _COVERAGE], gap]


def index_record(origin):
    """Reserve 1 KiB for the key, revision and digest in either file index."""
    record = pack(origin)
    excess = len(json.dumps(record)) - (MAX_TOTAL - 1024)
    # Lose instruction completeness before discarding known outside reads.
    # Removing a row saves its JSON and, except for the last row, a separator.
    for index in (2, 0):
        rows = record[index]
        while rows and excess > 0:
            excess -= len(json.dumps(rows.pop())) + (2 if rows else 0)
            record[index + 1] = True
    return record


def unpack(record):
    rows, unknown, *review = record
    if type(rows) is not list:
        rows, unknown = [], True
    reads = frozenset(Read(*row) for row in rows[:LIMIT] if valid_read(row))
    instructions = Instructions()
    items = review[0] if review and type(review[0]) is list else []
    covered = items[-len(_COVERAGE) :] == _COVERAGE
    if covered:
        items = items[: -len(_COVERAGE)]
    items, missing = stored_rows(items, MAX_ITEMS)
    instructions.add(items, missing or not covered or len(review) != 2 or review[1] is not False)
    return Contribution(reads, unknown is not False or len(rows) != len(reads), frozenset(instructions.items), instructions.unknown)


def lookup(location, stamp, content):
    try:
        history = active_history()
        if not stamp or not isinstance(content, (str, bytes)) or len(content) > MAX_CHECK:
            return GAP
        if location.control is not None:
            with private(location) as directory:
                expected, digest, *record = records(directory)[location.key()]
        else:
            with history.lock:
                expected, digest, *record = history.files[location.key()]
        if expected != stamp or before(location) != expected or hashlib.sha256(content if isinstance(content, bytes) else content.encode()).hexdigest() != digest:
            return GAP
        return unpack(record)
    except Exception:
        return GAP


@contextmanager
def reading(location):
    if location is None:
        yield lambda content: GAP
        return
    with publication(location, reading=True) as stable:
        stamp = before(location)

        def verify(content):
            result = lookup(location, stamp, content)
            return result if stable() else GAP

        yield verify


@contextmanager
def copying(location, data, origin):
    with publication(location) as stable:
        yield
        if location is not None:
            capture(location, data, origin, None, stable=stable)


@contextmanager
def writing(location, content, *, prior=None, prefix=None, origin=None):
    history = active_history()
    if location is None or history is None:
        yield
        return
    key = location.key()
    with history.lock:
        history.files.pop(key, None)
    origin = origin or contribution()
    with publication(location) as stable:
        if prefix is not None and before(location) != prefix:
            prior = GAP
        yield
        capture(location, content, origin, history, prior, stable=stable)


def finish_copy(fd, location, digest, origin):
    try:
        stamp = _stamp(fd)
        data = os.pread(fd, stamp[-1], 0)
        if _stamp(fd) == stamp and hashlib.sha256(data).hexdigest() == digest:
            capture(location, data, origin, None, expected=stamp)
    except Exception:
        return


def capture(location, content, origin, history, prior=None, *, expected=None, stable=None):
    try:
        key = location.key()
        if content is None or len(content) > MAX_CHECK:
            return
        data = content if isinstance(content, bytes) else content.encode()
        with location.opened() as fd:
            stamp = _stamp(fd)
            if expected is not None and expected != stamp:
                return
            if len(data) != stamp[-1] or os.read(fd, len(data) + 1) != data or _stamp(fd) != stamp:
                return
        if before(location) != stamp or (stable and not stable()):
            return
        if prior is not None:
            origin = origin.merge(prior)
        record = [stamp, hashlib.sha256(data).hexdigest(), *index_record(origin)]
        if location.control is not None:
            publish(location, record)
            return
        if history is None:
            return
        with history.lock:
            history.files[key] = record
            while len(history.files) > MAX_RECORDS or len(json.dumps(history.files)) > MAX_TOTAL:
                del history.files[next(iter(history.files))]
    except Exception:
        return


def _blob_key(path, digest, receipt=None):
    return "blob:" + hashlib.sha256(json.dumps([path, digest, receipt]).encode()).hexdigest()


def retained_blob(old, new):
    """Use unchanged receipt fields only to select a private record."""
    from langchain_core.messages import ToolMessage

    if not isinstance(old, ToolMessage) or not isinstance(new, ToolMessage) or not old.id or old.id != new.id:
        return None
    from deerflow.agents.middlewares.tool_output_budget_middleware import TOOL_OUTPUT_BLOB_KEY

    payload = old.additional_kwargs.get(TOOL_OUTPUT_BLOB_KEY)
    if not isinstance(payload, dict) or payload != new.additional_kwargs.get(TOOL_OUTPUT_BLOB_KEY):
        return None
    path, ref = payload.get("virtual_path"), payload.get("ref")
    if isinstance(path, str) and isinstance(ref, dict) and isinstance(ref.get("sha256"), str):
        return _blob_key(path, ref["sha256"], old.id)
    return None


def remember_blob(path, digest, origin, *, receipt=None):
    try:
        history = active_history()
        if history is None:
            return
        with history.lock:
            key = _blob_key(path, digest, receipt)
            record = index_record(origin)
            if key in history.files and history.files[key] != record:
                record = [[], True]
            history.files[key] = record
            while len(history.files) > MAX_RECORDS or len(json.dumps(history.files)) > MAX_TOTAL:
                del history.files[next(iter(history.files))]
    except Exception:
        return


def restored(runtime, path, digest, *, receipt=None):
    try:
        history = active_history()
        if history is None:
            return None
        with history.lock:
            record = history.files[_blob_key(path, digest, receipt)]
        return locate(runtime, path), unpack(record)
    except Exception:
        return None


@contextmanager
def appending(location, content):
    prior = GAP
    complete = None
    stamp = None
    if location and active_history():
        try:
            with location.opened() as fd:
                stamp = _stamp(fd)
                old = os.read(fd, stamp[-1] + 1)
                prior = lookup(location, stamp, old)
                complete = old + content.encode()
        except Exception:
            pass
    with writing(location, complete, prior=prior, prefix=stamp):
        yield
