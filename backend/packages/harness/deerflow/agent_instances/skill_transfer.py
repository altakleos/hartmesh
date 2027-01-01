"""Copy captured public files inside one admitted container, outside the user's shell."""

import os
import re
import selectors
import struct
import subprocess
import time
from pathlib import PurePosixPath

from deerflow.agent_instances.public_skills import PublicSkillCapture

_BATCH = 9 << 20  # One maximum-size file plus framing, below the 16 MiB control limit.
_launch = subprocess.Popen


class TransferError(Exception):
    """No verified readback. Do not retry an uncertain transfer on another path."""


class CopyRejected(TransferError):
    """A completed local refusal leaves the peer's workspace usable."""


def batches(capture: PublicSkillCapture):
    """Frame paths and bytes separately. Only trusted input determines readback lengths."""
    if not re.fullmatch("[0-9a-f]{64}", capture.revision) or len(capture.files) > 4096:
        raise TransferError
    size = 0
    for path, data in capture.files:
        name = PurePosixPath(path)
        size += len(data)
        if not name.parts or name.is_absolute() or ".." in name.parts or str(name) != path or "\x00" in path or len(path.encode()) > 4096 or len(data) > 8 << 20 or size > 64 << 20:
            raise TransferError
    revision = capture.revision.encode("ascii")
    payload = bytearray(revision)
    expected = bytearray(b"READBACK")
    for path, data in capture.files:
        name = path.encode()
        if len(payload) + 8 + len(name) + len(data) > _BATCH:
            yield payload, expected
            payload = bytearray(revision)
            expected = bytearray(b"READBACK")
        payload.extend(struct.pack("!II", len(name), len(data)))
        payload.extend(name)
        payload.extend(data)
        expected.extend(struct.pack("!I", len(data)))
        expected.extend(data)
    if len(payload) > len(revision):
        yield payload, expected


# A short-lived program supplied by the host, also for images predating this
# transfer. No temporary script, imported user package, or persistent marker.
_COPY = r"""
import errno, fcntl, os, stat, struct, sys, time
from contextlib import contextmanager
from itertools import groupby

def require(ok):
    if not ok:
        raise ValueError()

data = sys.stdin.buffer.read((9 << 20) + 1)
require(64 < len(data) <= 9 << 20)
home = "/mnt/spaces/home"
packages = home + "/.agent-skill-packages"
root = packages + "/" + data[:64].decode("ascii")
entries = []
offset = 64
while offset < len(data):
    length, size = struct.unpack_from("!II", data, offset)
    offset += 8
    path = data[offset:offset+length].decode("utf-8")
    offset += length
    require(offset + size <= len(data))
    parent, name = (root + "/" + path).rsplit("/", 1)
    entries.append((parent, name, memoryview(data)[offset:offset+size]))
    offset += size

@contextmanager
def folder(path, create=False):
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_PATH
    fd = os.open("/", flags)
    try:
        for index, part in enumerate(path.split("/")[1:]):
            require(part not in ("", ".", ".."))
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create or index < home.count("/"):
                    raise
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)

def read_once(fd, name, size):
    entry = os.stat(name, dir_fd=fd, follow_symlinks=False)
    require(stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1)
    file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(file, "rb") as stream:
        info = os.fstat(file)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink <= 1)
        result = stream.read(size + 1)
        current = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if not os.path.samestat(info, current):
            return None
        require(current.st_nlink == 1)
        return result

def read(fd, name, size):
    # Multiple peers can replace this inode. Bound churn by time, independent
    # of the configured number of writers. Only return a stable read.
    deadline = time.monotonic() + 5
    while True:
        result = read_once(fd, name, size)
        if result is not None:
            return result
        require(time.monotonic() < deadline)

# One reserved sibling of revision directories. The directory lock survives
# a rename and is automatically released even when the helper is killed.
tmp = ".copy-pending"
backup = ".copy-previous"

@contextmanager
def staging():
    with folder(packages, create=True) as base:
        stage = os.open(".", os.O_DIRECTORY | os.O_RDONLY, dir_fd=base)
        try:
            deadline = time.monotonic() + 30
            while True:
                try:
                    fcntl.flock(stage, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    require(time.monotonic() < deadline)
                    time.sleep(0.01)
            with folder(packages) as current:
                require(os.path.samestat(os.fstat(current), os.fstat(stage)))
            try:
                pending = os.stat(tmp, dir_fd=stage, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                require(stat.S_ISREG(pending.st_mode) and pending.st_nlink == 1)
                os.unlink(tmp, dir_fd=stage)
            try:
                old = os.stat(backup, dir_fd=stage, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                require(stat.S_ISREG(old.st_mode))
                os.unlink(backup, dir_fd=stage)
            yield stage
        finally:
            os.close(stage)

def publish(stage, fd, parent, name, content):
    try:
        if read(fd, name, len(content)) == content:
            return
    except FileNotFoundError:
        pass
    # Never truncate an existing inode: a concurrent reader may still have
    # it open, or a second path may have been linked to it since the read.
    out = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=stage)
    created = os.fstat(out)
    try:
        with os.fdopen(out, "wb") as stream:
            require(stream.write(content) == len(content))
            stream.flush()
            info = os.fstat(out)
            with folder(parent) as current:
                require(os.path.samestat(os.fstat(current), os.fstat(fd)))
                require(info.st_nlink == 1 and os.path.samestat(info, os.stat(tmp, dir_fd=stage, follow_symlinks=False)))
                # A second writer can exchange the staging name after stat.
                # Keep the old inode until the installed name has been checked.
                previous = None
                try:
                    previous = os.stat(name, dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                if previous is not None:
                    require(stat.S_ISREG(previous.st_mode) and previous.st_nlink == 1)
                    os.link(name, backup, src_dir_fd=fd, dst_dir_fd=stage, follow_symlinks=False)
                    require(os.path.samestat(previous, os.stat(backup, dir_fd=stage, follow_symlinks=False)))
                try:
                    os.replace(tmp, name, src_dir_fd=stage, dst_dir_fd=fd)
                    installed = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    if not os.path.samestat(info, installed):
                        if previous is not None:
                            require(os.path.samestat(previous, os.stat(backup, dir_fd=stage, follow_symlinks=False)))
                            os.replace(backup, name, src_dir_fd=stage, dst_dir_fd=fd)
                            previous = None
                        elif os.path.samestat(installed, os.stat(name, dir_fd=fd, follow_symlinks=False)):
                            os.unlink(name, dir_fd=fd)
                        raise ValueError()
                finally:
                    if previous is not None and os.path.samestat(previous, os.stat(backup, dir_fd=stage, follow_symlinks=False)):
                        os.unlink(backup, dir_fd=stage)
    except BaseException:
        try:
            if os.path.samestat(created, os.stat(tmp, dir_fd=stage, follow_symlinks=False)):
                os.unlink(tmp, dir_fd=stage)
        except FileNotFoundError:
            pass
        raise

try:
    with staging() as stage:
        for parent, group in groupby(entries, key=lambda entry: entry[0]):
            with folder(parent, create=True) as fd:
                for _, name, content in group:
                    publish(stage, fd, parent, name, content)

    # Resolve each path anew. Send the actual file bytes for comparison on the host.
    sys.stdout.buffer.write(b"READBACK")
    for parent, name, content in entries:
        with folder(parent) as fd:
            actual = read(fd, name, len(content))
            require(len(actual) == len(content))
            with folder(parent) as current:
                require(os.path.samestat(os.fstat(current), os.fstat(fd)))
            sys.stdout.buffer.write(struct.pack("!I", len(actual)))
            sys.stdout.buffer.write(actual)
except ValueError:
    sys.exit(73)
except OSError as exc:
    if exc.errno in (errno.ENOSPC, errno.EDQUOT, errno.ELOOP, errno.ENOTDIR, errno.EACCES):
        sys.exit(73)
    raise
"""


def install(container_id: str, batch) -> None:
    if not re.fullmatch("[0-9a-f]{64}", container_id):
        raise TransferError
    payload, expected = map(memoryview, batch)
    command = ["docker", "exec", "-i", container_id, "python3", "-I", "-S", "-c", _COPY]
    deadline = time.monotonic() + 605
    try:
        with _launch(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process, selectors.DefaultSelector() as poll:
            try:
                for pipe, event in ((process.stdin, selectors.EVENT_WRITE), (process.stdout, selectors.EVENT_READ)):
                    os.set_blocking(pipe.fileno(), False)
                    poll.register(pipe, event)
                while poll.get_map():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not (ready := poll.select(remaining)):
                        raise TransferError
                    for key, event in ready:
                        if event == selectors.EVENT_WRITE:
                            payload = payload[os.write(key.fd, payload[:65536]) :]
                            if payload:
                                continue
                        else:
                            chunk = os.read(key.fd, 65536)
                            if chunk:
                                if expected[: len(chunk)] != chunk:
                                    raise TransferError
                                expected = expected[len(chunk) :]
                                continue
                        poll.unregister(key.fd)
                        key.fileobj.close()
                status = process.wait(timeout=deadline - time.monotonic())
                if status == 73:
                    raise CopyRejected
                if expected or status:
                    raise TransferError
            except BaseException:
                process.kill()
                raise
    except (OSError, subprocess.SubprocessError) as exc:
        raise TransferError from exc
