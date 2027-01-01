"""Whole-folder steps of one receipted file operation.

A folder is never filled or taken apart where people and programs see it. A copy
is built in a private stage and published by one rename; a removal renames the
folder out of sight and then empties it. An interruption therefore leaves either
the folder as it was or the complete result, and a private remainder that
``purge`` takes away. Links are never followed and never copied.
"""

import errno
import os
import re
import stat

from deerflow.spaces import directory_creation
from deerflow.spaces.filesystem import FileConflict, FilesystemUnavailable, SpaceFull, UnsafeSpacePath

SOURCE_CHANGED = "The source changed during the copy"
_REMOVED, _COPIED = "removed-", "copied-"
_PRIVATE = re.compile(r"(?:removed|copied)-[0-9a-f]{32}")
# Storage spaces run on Linux only, but the harness must still import on Windows and macOS.
if hasattr(os, "O_PATH"):
    _DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    _ANY = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
_FULL = (errno.ENOSPC, errno.EDQUOT)
MAX_DEPTH = 256


class SourceChanged(FileConflict):
    """Something wrote to the source while it was copied; nothing was published."""


def stage_name(request, operation_id):
    """The private stage an operation builds a new folder in, or None for any other operation."""
    if not isinstance(request, dict):
        return None
    if request.get("action") == "mkdir":
        return directory_creation.STAGE
    return _COPIED + operation_id if request.get("action") == "copy" and request.get("tree") is True else None


def ensure_directories(filesystem, path):
    """Create each missing folder of *path*; an existing part must be a folder, never a link."""
    current, published = "", filesystem.published_action
    for part in path.split("/"):
        current = f"{current}/{part}" if current else part
        try:
            filesystem.mkdir(current)
        except FileConflict as exc:
            if isinstance(exc, SpaceFull):
                raise
            os.close(filesystem.open_directory(current))
    # An empty folder on the way is not the effect the operation promises.
    filesystem.published_action = published


def _revision(metadata):
    return metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns


def _copy_file(parent, name, expected, target, transfer, path):
    node = os.open(name, _ANY, dir_fd=parent)
    try:
        if _revision(os.fstat(node)) != _revision(expected):
            raise SourceChanged(SOURCE_CHANGED)
        source = os.open(f"/proc/self/fd/{node}", os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK | os.O_NOCTTY)
    finally:
        os.close(node)
    destination = None
    try:
        destination = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=target)
        proof = transfer.begin(path, source)
        size = 0
        while chunk := os.read(source, 1 << 20):
            size += len(chunk)
            if size > expected.st_size:
                raise SourceChanged(SOURCE_CHANGED)
            if proof:
                proof[0].update(chunk)
            view = memoryview(chunk)
            while view:
                view = view[os.write(destination, view) :]
        if size != expected.st_size or _revision(os.fstat(source)) != _revision(expected):
            raise SourceChanged(SOURCE_CHANGED)
        os.fchmod(destination, stat.S_IMODE(expected.st_mode) & 0o770 | 0o600)
        os.fsync(destination)
        if proof:
            transfer.staged(path, proof, source, destination)
    finally:
        os.close(source)
        if destination is not None:
            os.close(destination)


def _copy_directory(source, target, owner, depth, transfer, prefix=""):
    if depth > MAX_DEPTH:
        raise UnsafeSpacePath("The folder is nested too deeply")
    before = os.fstat(source)
    with os.scandir(source) as entries:
        names = sorted(entry.name for entry in entries)
    for name in names:
        if name.startswith(".upload-") and name.endswith(".part"):
            continue
        try:
            expected = os.stat(name, dir_fd=source, follow_symlinks=False)
            if stat.S_ISDIR(expected.st_mode):
                child = os.open(name, _DIRECTORY, dir_fd=source)
                try:
                    if _revision(os.fstat(child)) != _revision(expected):
                        raise SourceChanged(SOURCE_CHANGED)
                    os.mkdir(name, 0o700, dir_fd=target)
                    made = os.open(name, _DIRECTORY, dir_fd=target)
                    try:
                        _copy_directory(child, made, owner, depth + 1, transfer, prefix + name + "/")
                        os.fchmod(made, stat.S_IMODE(expected.st_mode) & 0o770 | 0o700)
                    finally:
                        os.close(made)
                finally:
                    os.close(child)
            elif stat.S_ISREG(expected.st_mode):
                _copy_file(source, name, expected, target, transfer, prefix + name)
        except (FileNotFoundError, NotADirectoryError):
            raise SourceChanged(SOURCE_CHANGED) from None
    if _revision(os.fstat(source)) != _revision(before):
        raise SourceChanged(SOURCE_CHANGED)
    os.fchown(target, owner.st_uid, owner.st_gid)
    os.fsync(target)


def copy(filesystem, source, destination, stage, identity, *, volume=None):
    """Publish a copy of the folder *source* at the free name *destination*."""
    try:
        origin = filesystem.open_directory(source)
    except UnsafeSpacePath:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), source) from None
    try:
        target = os.open(stage, _DIRECTORY, dir_fd=filesystem._control_fd)
        try:
            if os.fstat(target).st_ino != identity["inode"]:
                raise FilesystemUnavailable("Private directory stage changed before publication")
            from deerflow.sandbox.file_transfers import TreeCopy

            transfer = TreeCopy(filesystem, volume, source, destination)
            _copy_directory(origin, target, os.fstat(filesystem._data_fd), 0, transfer)
        except OSError as exc:
            if exc.errno in _FULL:
                raise SpaceFull("The filesystem has no room; nothing was published") from exc
            raise
        finally:
            os.close(target)
        parent = destination.rpartition("/")[0]
        if parent:
            ensure_directories(filesystem, parent)
        directory_creation.publish(filesystem, destination, identity, stage=stage)
        transfer.published()
    except BaseException:
        if filesystem.published_action is None:
            purge(filesystem, stage)
        raise
    finally:
        os.close(origin)


def remove(filesystem, path, operation_id, *, prune=None):
    """Remove an entry with everything in it; then the folder *prune* too, when that is empty."""
    parent, name = filesystem._parent(path)
    ticket = _REMOVED + operation_id
    try:
        if stat.S_ISDIR(os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode):
            filesystem.move_node(parent, name, filesystem._control_fd, ticket)
        else:
            os.unlink(name, dir_fd=parent)
        filesystem.published_action = "remove"
        os.fsync(parent)
        os.fsync(filesystem._control_fd)
    finally:
        os.close(parent)
    if prune is not None:
        remove_if_empty(filesystem, prune)
    purge(filesystem, ticket)


def remove_if_empty(filesystem, path):
    """Remove a folder that holds nothing; anything else is left as it is."""
    parent, name = filesystem._parent(path)
    try:
        os.rmdir(name, dir_fd=parent)
        os.fsync(parent)
    except OSError as exc:
        if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT, errno.ENOTDIR):
            raise
    finally:
        os.close(parent)


def purge(filesystem, name):
    """Empty and remove one private remainder. What it cannot remove now, the maintenance pass retries."""
    if _PRIVATE.fullmatch(name) is None:
        raise ValueError("Only a private remainder is purged")
    try:
        _purge(filesystem._control_fd, name)
        os.fsync(filesystem._control_fd)
    except OSError:
        return False
    return True


def purge_all(filesystem):
    """Remove what interrupted folder operations left in the private area."""
    for name in os.listdir(filesystem._control_fd):
        if _PRIVATE.fullmatch(name) is not None:
            purge(filesystem, name)


def _open_owned(parent, name):
    """Open a folder for emptying, giving its owner back the access it needs."""
    node = os.open(name, _ANY | os.O_DIRECTORY, dir_fd=parent)
    try:
        metadata = os.fstat(node)
        if metadata.st_mode & 0o700 != 0o700 and metadata.st_uid == os.geteuid():
            os.chmod(f"/proc/self/fd/{node}", stat.S_IMODE(metadata.st_mode) | 0o700)
        return os.open(f"/proc/self/fd/{node}", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    finally:
        os.close(node)


def _purge(parent, name):
    try:
        root = _open_owned(parent, name)
    except FileNotFoundError:
        return
    stack = [(root, parent, name)]
    try:
        while stack:
            fd, above, own = stack[-1]
            child = None
            with os.scandir(fd) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        child = entry.name
                        break
                    os.unlink(entry.name, dir_fd=fd)
            if child is not None:
                stack.append((_open_owned(fd, child), fd, child))
                continue
            os.close(fd)
            stack.pop()
            os.rmdir(own, dir_fd=above)
    finally:
        for fd, _above, _own in stack:
            os.close(fd)
