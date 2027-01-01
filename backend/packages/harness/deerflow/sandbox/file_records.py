"""Small private index in the storage owner's existing control directory."""

import json
import os
import stat
from contextlib import contextmanager

MAX_TOTAL = 65536
MAX_RECORDS = 64


@contextmanager
def private(location):
    fd = os.open(location.root.parent / "control", os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        st = os.fstat(fd)
        if (st.st_dev, st.st_ino) != (location.expected[0], location.control) or st.st_mode & 0o077:
            raise ValueError
        yield fd
    finally:
        os.close(fd)


def records(directory):
    try:
        fd = os.open(".material", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return {}
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError
        return json.loads(file.read(MAX_TOTAL + 1))


def publish(location, record):
    import fcntl

    with private(location) as directory:
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        entries = records(directory)
        key = location.key()
        entries.pop(key, None)
        entries[key] = record
        while len(entries) > MAX_RECORDS or len(json.dumps(entries)) > MAX_TOTAL:
            del entries[next(iter(entries))]
        name = ".material.next"
        try:
            os.unlink(name, dir_fd=directory)
        except FileNotFoundError:
            pass
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        with os.fdopen(fd, "wb") as file:
            file.write(json.dumps(entries).encode())
            file.flush()
            os.fsync(file.fileno())
        os.replace(name, ".material", src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)


@contextmanager
def publication(location, *, reading=False):
    """Observe one write or atomic installation, never trusting a later equal copy."""
    import ctypes
    import struct

    fd = None

    def unchanged():
        try:
            try:
                raw = os.read(fd, 65536)
            except BlockingIOError:
                return reading
            if len(raw) > 64000:
                return False
            offset = 0
            flags = []
            while offset < len(raw):
                _, mask, _, length = struct.unpack_from("iIII", raw, offset)
                offset += 16
                if mask & (0x400 | 0x800 | 0x4000 | 0x8000):
                    return False
                if raw[offset : offset + length].rstrip(b"\0") == leaf:
                    flags.append(mask)
                offset += length
            try:
                os.read(fd, 512)
                return False
            except BlockingIOError:
                pass
            # MOVE_TO alone is a single atomic install. Link publication can
            # generate CREATE and ATTRIB. Ordinary writes must close once.
            if reading:
                return not flags
            if flags in ([128], [128, 8], [256], [256, 4]):
                return True
            return bool(flags and flags[-1] == 8 and flags.count(8) == 1 and 2 in flags and flags.count(256) <= 1 and set(flags) <= {2, 8, 256})
        except Exception:
            return False

    try:

        def check():
            return False

        try:
            leaf = os.fsencode(os.path.basename(location.name))
            libc = ctypes.CDLL(None)
            fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
            if fd >= 0:

                def watch(directory):
                    if libc.inotify_add_watch(fd, os.fsencode(f"/proc/self/fd/{directory}"), 0x01000C00) < 0:
                        raise ValueError

                with location.opened(parent_only=True, watch=watch) as parent:
                    if libc.inotify_add_watch(fd, os.fsencode(f"/proc/self/fd/{parent}"), 0x01000FCE) >= 0:
                        check = unchanged
        except Exception:
            pass
        yield check
    finally:
        if fd is not None and fd >= 0:
            os.close(fd)
