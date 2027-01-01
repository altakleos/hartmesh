"""Carry private file evidence inside an admitted filesystem operation."""

import ctypes
import hashlib
import os
import stat
import struct
from contextlib import ExitStack, suppress

from deerflow.sandbox import file_material, file_records


def _index(fs, volume):
    with suppress(Exception):
        data, control = os.fstat(fs._data_fd), os.fstat(fs._control_fd)
        if (data.st_dev, data.st_ino) == (volume.device, volume.root_inode) and (control.st_dev, control.st_ino) == (volume.device, volume.control_inode) and not control.st_mode & 0o077:
            entries = file_records.records(fs._control_fd)
            if isinstance(entries, dict) and len(entries) <= file_records.MAX_RECORDS:
                return entries
    return {}


def _named(fs, path):
    fd = fs._open(path, os.O_PATH, follow_symlinks=False)
    try:
        return file_material._stamp(fd)
    finally:
        os.close(fd)


def _publish(fs, volume, path, stamp, record):
    with suppress(Exception):
        if _named(fs, path) == stamp:
            file_records.publish(file_material.on_volume(volume, path), [stamp, *record[1:]])


class TreeCopy:
    """Hash only bytes already flowing through the copy. Hold no file contents."""

    def __init__(self, fs, volume, source, destination):
        self.fs, self.volume = fs, volume
        self.source, self.destination = source, destination
        self.entries = _index(fs, volume)
        self.pending = []

    def begin(self, path, fd):
        if self.entries:
            with suppress(Exception):
                key = file_material.on_volume(self.volume, self.source + "/" + path).key()
                record = self.entries.pop(key)
                if record[0] == file_material._stamp(fd):
                    return hashlib.sha256(), record

    def staged(self, path, proof, source, destination):
        with suppress(Exception):
            digest, record = proof
            stamp = file_material._stamp(destination)
            if record[0] == file_material._stamp(source) and stamp[-1] == record[0][-1] and digest.hexdigest() == record[1]:
                self.pending.append((self.destination + "/" + path, stamp, record))

    def published(self):
        for path, stamp, record in self.pending:
            _publish(self.fs, self.volume, path, stamp, record)


def _children(fs, volume, source, destination, entries):
    # Descendant ctimes survive a directory rename. Inspect bounded names and
    # metadata only, never open the moved files for reading.
    remaining = 256
    folders = [""]
    while folders and entries and remaining:
        folder = folders.pop()
        with suppress(Exception):
            fd = fs.open_directory(source + folder)
            try:
                with os.scandir(fd) as children:
                    for child in children:
                        suffix = folder + "/" + child.name
                        remaining -= 1
                        with suppress(Exception):
                            if child.is_dir(follow_symlinks=False):
                                folders.append(suffix)
                            else:
                                key = file_material.on_volume(volume, source + suffix).key()
                                record = entries.pop(key, None)
                                if record and record[0] == _named(fs, source + suffix):
                                    yield destination + suffix, record[0], record
                        if not remaining or not entries:
                            break
            finally:
                os.close(fd)


def _watch_move(stack, fd, original):
    # Renaming the file changes its ctime. Watch that exact inode, including
    # writes through an already-open descriptor, before checking its stamp.
    libc = ctypes.CDLL(None)
    watch = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
    if watch < 0:
        return
    stack.callback(os.close, watch)
    moved = 0x800  # IN_MOVE_SELF
    wd = libc.inotify_add_watch(watch, os.fsencode(f"/proc/self/fd/{fd}"), moved | 0x400 | 0x0E)
    if wd < 0 or file_material._stamp(fd) != original:
        return

    def moved_once():
        stamp = file_material._stamp(fd)
        if stamp[3:] == original[3:] and os.read(watch, 4096) == struct.pack("iIII", wd, moved, 0, 0):
            return stamp

    return moved_once


def rename(fs, volume, source, destination):
    """A failed observation must neither block nor repeat the admitted rename."""
    entries = _index(fs, volume)
    with ExitStack() as stack:
        moved_once = None
        children = []
        if entries:
            with suppress(Exception):
                fd = fs._open(source, os.O_PATH, follow_symlinks=False)
                stack.callback(os.close, fd)
                original = os.fstat(fd)
                if stat.S_ISDIR(original.st_mode):
                    children = list(_children(fs, volume, source, destination, entries))
                elif stat.S_ISREG(original.st_mode):
                    record = entries[file_material.on_volume(volume, source).key()]
                    moved_once = _watch_move(stack, fd, record[0])

        fs.rename(source, destination)
        with suppress(Exception):
            if moved_once and (stamp := moved_once()):
                _publish(fs, volume, destination, stamp, record)
            if children and os.path.samestat(original, fs.entry_stat(destination)):
                for path, stamp, entry in children:
                    _publish(fs, volume, path, stamp, entry)
