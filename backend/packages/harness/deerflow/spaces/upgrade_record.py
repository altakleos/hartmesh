"""The durable record of one Home's move of its earlier files, kept in its private area.

A Home without a record, or with one whose phase is not ``complete``, has not been
moved. A new Home gets a complete record before it is bound, so it never waits.
A record that cannot be read is never taken for a missing one: starting over
would list the result of a move as if it were the files to move.
"""

import errno
import json
import os
import stat
import uuid
from datetime import UTC, datetime

from deerflow.spaces.filesystem import FileConflict, SpaceFull, UnsafeSpacePath, _path

NAME = "synth-upgrade-move.json"
BEFORE_UPGRADE = "before-upgrade"
MOVING, PLACING, COMPLETE = "moving", "placing", "complete"
MACHINERY = ".agent-skill-packages"
FOLDERS = ("library", "conversations", "assignments")
# A name is at most 255 bytes and appears three times; this holds far more than a folder listing does.
MAX_BYTES = 64 << 20


class RecordUnreadable(OSError):
    """The record is there and says nothing that can be acted on."""


def now() -> str:
    return datetime.now(UTC).isoformat()


def landed(entries) -> dict[str, str]:
    return {name: f"{BEFORE_UPGRADE}/{name}" for name in entries}


def new(entries, *, phase=MOVING) -> dict:
    return {"phase": phase, "entries": list(entries), "landed": landed(entries), "started_at": now(), "completed_at": None}


def complete() -> dict:
    """The record of a Home that never held anything to move."""
    moment = now()
    return {"phase": COMPLETE, "entries": [], "landed": {}, "started_at": moment, "completed_at": moment}


def _valid(value) -> bool:
    if not isinstance(value, dict) or set(value) != {"phase", "entries", "landed", "started_at", "completed_at"} or value["phase"] not in (MOVING, PLACING, COMPLETE):
        return False
    entries = value["entries"]
    if not isinstance(entries, list) or len(set(entries)) != len(entries) or value["landed"] != landed(entries) or not isinstance(value["started_at"], str):
        return False
    try:
        named = all("/" not in _path(name) for name in entries)
    except UnsafeSpacePath:
        return False
    return named and MACHINERY not in entries and isinstance(value["completed_at"], str) is (value["phase"] == COMPLETE)


def read(filesystem) -> dict | None:
    """The record, or None when there is none. Anything else is unreadable, never absent."""
    try:
        descriptor = os.open(NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=filesystem._control_fd)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise RecordUnreadable(exc.errno or errno.EIO, "The record of the move cannot be opened") from exc
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.geteuid() or metadata.st_nlink != 1 or metadata.st_size > MAX_BYTES:
            raise RecordUnreadable(errno.EINVAL, "The record of the move is not the host's own")
        content = b""
        while chunk := os.read(descriptor, 1 << 20):
            content += chunk
            if len(content) > MAX_BYTES:
                raise RecordUnreadable(errno.EINVAL, "The record of the move is too long")
    finally:
        os.close(descriptor)
    try:
        value = json.loads(content)
        valid = _valid(value)
    except (ValueError, TypeError, RecursionError):
        valid = False
    if not valid:
        raise RecordUnreadable(errno.EINVAL, "The record of the move is malformed")
    return value


def write(filesystem, record, *, first=False) -> None:
    """Make the record durable before the step that relies on it."""
    if not _valid(record):
        raise ValueError("A record of the move must be complete and consistent")
    content = json.dumps(record, ensure_ascii=False).encode("utf-8")
    control, stage, descriptor = filesystem._control_fd, "stage-" + uuid.uuid4().hex, None
    try:
        descriptor = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=control)
        view = memoryview(content)
        while view:
            view = view[os.write(descriptor, view) :]
        os.fsync(descriptor)
        if first:
            filesystem._rename_no_replace(control, stage, control, NAME)
        else:
            os.replace(stage, NAME, src_dir_fd=control, dst_dir_fd=control)
        os.fsync(control)
    except OSError as exc:
        if exc.errno in (errno.ENOSPC, errno.EDQUOT):
            raise SpaceFull("The filesystem has no room; nothing was published") from exc
        raise
    finally:
        if descriptor is not None:
            os.close(descriptor)
        try:
            os.unlink(stage, dir_fd=control)
        except FileNotFoundError:
            pass


def bind(filesystem) -> None:
    """Record that a newly bound Home has nothing to move."""
    if read(filesystem) is None:
        try:
            write(filesystem, complete(), first=True)
        except FileConflict:
            read(filesystem)


def staging(entries) -> str:
    """The folder the entries are gathered in. It is computed from them, so a rerun finds the same one."""
    number, name = 1, ".before-upgrade-moving"
    while name in entries:
        number += 1
        name = f".before-upgrade-moving-{number}"
    return name


def resolve(record, path) -> str:
    """Where a path stored before the move lies now: its first part is looked up in the record.

    ``library`` and ``assignments`` are the places of what came afterwards, and nothing
    stored tells an older path under those names from a newer one.
    """
    head, slash, rest = path.partition("/")
    if record is None or head in ("library", "assignments") or head not in record["landed"]:
        return path
    return record["landed"][head] + slash + rest


def moved(record, path) -> bool:
    """Whether a stored path names one of the earlier files."""
    return resolve(record, path) != path
