"""A directory of files addressed by relative path, walked without following links.

The person's own files (:mod:`deerflow.files.manager`) and the company's
Shared area (:mod:`deerflow.files.shared`) are the same thing at this level:
a root the Gateway lists, streams, copies into and removes from, with the
sandbox able to plant links in it (read-write for the person's files, and
the Gateway must not trust the tree either way). So every path acted on is
walked one segment at a time without following a link. Reads and copies
require directory descriptors (``dir_fd``) and no-follow opens; unsupported
platforms refuse source access. What differs between
the two areas -- who may write, where the sandbox sees it, what URL serves
it, what is recorded -- lives in the two modules above this one.
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

__all__ = [
    "MAX_LISTED_FILES",
    "MAX_PATH_DEPTH",
    "StoreError",
    "SafeFileAccessUnavailable",
    "StoredFile",
    "DescriptorSource",
    "copy_into",
    "delete_under",
    "digest_and_stat",
    "list_under",
    "normalize_relative_path",
    "open_directory_source",
    "open_regular_source",
    "resolve_under",
    "sha256_of",
]

#: How deep a folder path may go. These are shallow trees; a deeper path is
#: one somebody constructed. The listing stops at the same depth so nothing
#: it shows is unaddressable.
MAX_PATH_DEPTH = 16
#: How many entries one listing returns before it says it stopped.
MAX_LISTED_FILES = 10_000
_COPY_CHUNK_BYTES = 1 << 20
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
#: Whether the platform lets every step be taken relative to an open
#: directory, which closes the gap between checking a segment and using it.
_DIR_FD = os.open in os.supports_dir_fd and os.mkdir in os.supports_dir_fd and os.unlink in os.supports_dir_fd and os.stat in os.supports_dir_fd and _O_DIRECTORY != 0
_ATOMIC_PUBLICATION = os.link in os.supports_dir_fd and os.rmdir in os.supports_dir_fd
logger = logging.getLogger(__name__)


class StoreError(ValueError):
    """A path that cannot name a file in this area."""


def selected_revision(path, metadata) -> str:
    """Identify one observed directory entry, including bounded native metadata."""
    identity = [path, metadata.st_dev, metadata.st_ino, metadata.st_mode, metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns]
    return hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()


def supports_descriptor_reads() -> bool:
    return bool(_DIR_FD and _O_NOFOLLOW)


class FileRevisionMismatch(Exception):
    """The observed file is no longer the one selected for removal."""


class SafeFileAccessUnavailable(StoreError):
    """The host cannot provide the descriptor semantics required for safe reads."""


@dataclass(frozen=True)
class DescriptorSource:
    """Borrow a host-qualified regular inode; its owner holds it through drainage.

    This selects bytes, not authority. Callers still refresh resource admission
    before effects. Each reader owns a separate file description so hashing and
    copying cannot consume each other's offsets or reopen a mutable data path.
    """

    descriptor: int
    name: str
    _identity: tuple[int, int] = field(init=False, repr=False)

    def __post_init__(self):
        metadata = os.fstat(self.descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise StoreError("The pinned source must be a regular file")
        object.__setattr__(self, "_identity", (metadata.st_dev, metadata.st_ino))

    def open(self):
        try:
            before = os.fstat(self.descriptor)
        except OSError:
            raise StoreError("The pinned source is no longer available") from None
        if not stat.S_ISREG(before.st_mode) or (before.st_dev, before.st_ino) != self._identity:
            raise StoreError("The pinned source descriptor changed")
        try:
            descriptor = os.open(f"/proc/self/fd/{self.descriptor}", os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        except FileNotFoundError:
            raise SafeFileAccessUnavailable("Independent pinned-source readers require the host descriptor filesystem") from None
        try:
            metadata = os.fstat(descriptor)
            if not stat.S_ISREG(metadata.st_mode) or (metadata.st_dev, metadata.st_ino) != self._identity:
                raise StoreError("The pinned source descriptor changed")
        except BaseException:
            os.close(descriptor)
            raise
        return descriptor


@dataclass(frozen=True)
class StoredFile:
    """One file, addressed by its path relative to the area's root."""

    path: str
    name: str
    size: int
    modified: float
    #: The digest of the bytes, known when they were just written; a listing
    #: does not read every file to say it.
    sha256: str | None = None


def normalize_relative_path(path: str, *, allow_empty: bool = False) -> str:
    """Reduce *path* to ``segment/segment/name`` or refuse it.

    Every segment must be a plain name (``normalize_filename``: no ``.``,
    ``..``, backslash or over-long name); hidden names are refused because the
    listing never shows them, so nothing addressable is invisible. With
    *allow_empty* the empty path names the root, for a folder argument.
    """
    # The upload package imports the runtime, whose workspace scanner uses
    # this primitive. Delay filename helpers until this module is complete.
    from deerflow.uploads.manager import normalize_filename

    if "\x00" in path:
        raise StoreError("Path contains a null byte")
    segments = [segment for segment in path.split("/") if segment != ""]
    if not segments:
        if allow_empty:
            return ""
        raise StoreError("Path is empty")
    if len(segments) > MAX_PATH_DEPTH:
        raise StoreError(f"Path is deeper than {MAX_PATH_DEPTH} folders")
    normalized: list[str] = []
    for segment in segments:
        try:
            name = normalize_filename(segment)
        except ValueError as exc:
            raise StoreError(str(exc)) from None
        if name != segment or name.startswith("."):
            raise StoreError(f"Path segment is not a plain name: {segment!r}")
        normalized.append(name)
    return "/".join(normalized)


def _entry(relative: str, metadata: os.stat_result, *, sha256: str | None = None) -> StoredFile:
    return StoredFile(path=relative, name=relative.rsplit("/", 1)[-1], size=metadata.st_size, modified=metadata.st_mtime, sha256=sha256)


def list_under(root: Path) -> tuple[list[StoredFile], bool]:
    """Every regular file under *root*, sorted by path.

    Hidden names and symlinks are skipped, never followed, and the walk stops
    at ``MAX_PATH_DEPTH`` so everything listed can be addressed. The second
    value says whether the listing stopped at ``MAX_LISTED_FILES``.
    """
    if not root.is_dir():
        return [], False
    entries: list[StoredFile] = []
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        depth = len(Path(directory).relative_to(root).parts)
        if depth >= MAX_PATH_DEPTH:
            dirnames[:] = []
        else:
            dirnames[:] = sorted(name for name in dirnames if not name.startswith("."))
        for filename in sorted(filenames):
            if filename.startswith("."):
                continue
            actual = Path(directory) / filename
            try:
                metadata = os.lstat(actual)
            except OSError:
                continue
            if not stat.S_ISREG(metadata.st_mode):
                continue
            relative = actual.relative_to(root).as_posix()
            try:
                # What the listing shows, the address rules must accept, or the
                # person sees a row they can neither open nor remove.
                normalize_relative_path(relative)
            except StoreError:
                continue
            if len(entries) >= MAX_LISTED_FILES:
                entries.sort(key=lambda entry: entry.path)
                return entries, True
            entries.append(_entry(relative, metadata))
    entries.sort(key=lambda entry: entry.path)
    return entries, False


def _refuse_links_along(root: Path, relative: str) -> Path:
    """The host path *relative* names under *root*, refusing any segment that is a link."""
    actual = root
    for segment in relative.split("/") if relative else []:
        actual = actual / segment
        try:
            metadata = os.lstat(actual)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(metadata.st_mode):
            raise StoreError(f"Path goes through a link: {relative}")
    try:
        actual.resolve().relative_to(root.resolve())
    except ValueError:
        raise StoreError("Path traversal detected") from None
    return actual


def resolve_under(root: Path, path: str) -> Path:
    """The host path *path* names under *root*, refusing any symlinked segment on the way.

    The file itself need not exist; the caller decides what a missing file
    means. Raises ``StoreError`` for a path that cannot name a file here.
    """
    return _refuse_links_along(root, normalize_relative_path(path))


class _DirWalk:
    """Open folders one segment at a time, never through a link.

    Holds the descriptor of the deepest directory reached; every filesystem
    call the caller makes is relative to it, so nothing between the check and
    the use can be swapped for a link. Only on platforms with ``dir_fd``.
    """

    def __init__(self, root: Path) -> None:
        self.fd = os.open(root, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW)

    def descend(self, segment: str, *, create: bool, mode: int) -> None:
        if create:
            try:
                os.mkdir(segment, mode, dir_fd=self.fd)
            except FileExistsError:
                pass
        try:
            child = os.open(segment, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW, dir_fd=self.fd)
        except FileNotFoundError:
            raise
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                raise StoreError(f"Path goes through a link or a file: {segment}") from None
            raise
        if create:
            # The umask took bits away at mkdir.
            os.fchmod(child, mode)
        os.close(self.fd)
        self.fd = child

    def close(self) -> None:
        os.close(self.fd)


def delete_under(root: Path, path: str, *, expected_revision: str | None = None) -> None:
    """Remove one regular file. Folders stay; a missing file raises ``FileNotFoundError``."""
    from deerflow.spaces.workflows import mark_effect

    relative = normalize_relative_path(path)
    *folders, name = relative.split("/")

    def check(metadata):
        if not stat.S_ISREG(metadata.st_mode):
            raise StoreError(f"Not a file: {path}")
        if expected_revision is not None and selected_revision(relative, metadata) != expected_revision:
            raise FileRevisionMismatch("The selected file changed before removal")

    if not _DIR_FD:
        actual = _refuse_links_along(root, relative)
        check(os.lstat(actual))
        mark_effect()
        os.unlink(actual)
        return
    walk = _DirWalk(root)
    try:
        for folder in folders:
            walk.descend(folder, create=False, mode=0o777)
        check(os.stat(name, dir_fd=walk.fd, follow_symlinks=False))
        mark_effect()
        os.unlink(name, dir_fd=walk.fd)
    finally:
        walk.close()


def open_directory_source(source: Path) -> int:
    """Open a lexical directory through no-follow ancestors; caller owns it."""
    if not supports_descriptor_reads():
        raise SafeFileAccessUnavailable("Safe file access requires directory descriptors and no-follow opens")
    absolute = source.absolute()
    if ".." in absolute.parts:
        raise StoreError("Path traversal detected")
    walk = _DirWalk(Path(absolute.anchor))
    try:
        for folder in absolute.parts[1:]:
            walk.descend(folder, create=False, mode=0o777)
        return os.dup(walk.fd)
    finally:
        walk.close()


def open_regular_source(source: Path | DescriptorSource) -> int:
    """Open a regular file without following a link in any path component.

    Keep this descriptor through the operation: a preflighted path alone is
    not authority to reopen it after a sandbox renames one of its parents.
    The caller owns the descriptor. Platforms without descriptor-relative
    opens fail closed rather than reverting to a check-then-open sequence.
    """
    if isinstance(source, DescriptorSource):
        return source.open()
    if not supports_descriptor_reads():
        raise SafeFileAccessUnavailable("Safe file access requires directory descriptors and no-follow opens")
    absolute = source.absolute()
    if ".." in absolute.parts:
        raise StoreError("Path traversal detected")
    walk = _DirWalk(Path(absolute.anchor))
    try:
        for folder in absolute.parts[1:-1]:
            walk.descend(folder, create=False, mode=0o777)
        try:
            # O_NONBLOCK keeps an unexpected FIFO from hanging before fstat
            # has a chance to refuse it; it has no effect on regular files.
            fd = os.open(absolute.name, os.O_RDONLY | _O_NOFOLLOW | os.O_NONBLOCK, dir_fd=walk.fd)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.EISDIR, errno.ENXIO, errno.ENOTDIR):
                raise StoreError(f"Not a file: {source.name}") from None
            raise
    finally:
        walk.close()
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise StoreError(f"Not a file: {source.name}")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _copy_bytes(source_fd: int, target_fd: int) -> str:
    """Copy every byte and return its SHA-256; a short write is retried by the file object rather than dropped."""
    digest = hashlib.sha256()
    with os.fdopen(source_fd, "rb", closefd=False) as reader, os.fdopen(target_fd, "wb", closefd=False) as writer:
        while chunk := reader.read(_COPY_CHUNK_BYTES):
            digest.update(chunk)
            writer.write(chunk)
        writer.flush()
        os.fsync(target_fd)
    return digest.hexdigest()


def sha256_of(source: Path) -> str:
    """The SHA-256 of *source*'s bytes; a link or anything but a regular file is refused as ``copy_into`` refuses it."""
    return digest_and_stat(source)[0]


def digest_and_stat(source: Path) -> tuple[str, os.stat_result]:
    """*source*'s SHA-256 and the metadata of the very file that was hashed, from one descriptor."""
    fd = open_regular_source(source)
    try:
        return digest_open_file(fd, require_stable=isinstance(source, DescriptorSource))
    finally:
        os.close(fd)


def digest_open_file(fd: int, *, require_stable: bool = True) -> tuple[str, os.stat_result]:
    """Read an owned regular-file descriptor at offset zero; the caller closes it."""
    digest = hashlib.sha256()
    initial = os.fstat(fd) if require_stable else None
    with os.fdopen(fd, "rb", closefd=False) as reader:
        if initial is None:
            while chunk := reader.read(_COPY_CHUNK_BYTES):
                digest.update(chunk)
        else:
            remaining = initial.st_size
            while remaining:
                chunk = reader.read(min(_COPY_CHUNK_BYTES, remaining))
                if not chunk:
                    raise StoreError("The pinned source changed while hashing")
                digest.update(chunk)
                remaining -= len(chunk)
            if reader.read(1):
                raise StoreError("The pinned source changed while hashing")
    metadata = os.fstat(fd)
    if initial is not None and (metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns) != (initial.st_size, initial.st_mtime_ns, initial.st_ctime_ns):
        raise StoreError("The pinned source changed while hashing")
    return digest.hexdigest(), metadata


@contextmanager
def _staged_copy(parent_fd: int) -> Iterator[tuple[int, int]]:
    """Own hidden staging through completion, protected from other sandbox users.

    The private directory prevents replacement of the hard-link source while
    the surrounding personal-files directory remains sandbox-writable. All
    operations remain bound to descriptors if a parent is renamed meanwhile.
    """
    while True:
        staging = f".copy-{uuid4().hex}"
        try:
            os.mkdir(staging, 0o700, dir_fd=parent_fd)
            break
        except FileExistsError:
            continue
    stage_fd = target_fd = None
    try:
        stage_fd = os.open(staging, os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW, dir_fd=parent_fd)
        metadata = os.fstat(stage_fd)
        if metadata.st_uid != os.geteuid() or stat.S_IMODE(metadata.st_mode) != 0o700:
            raise StoreError("Private staging directory was replaced or has unsafe permissions")
        target_fd = os.open("data", os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW, 0o600, dir_fd=stage_fd)
        yield stage_fd, target_fd
    finally:
        if target_fd is not None:
            os.close(target_fd)
            try:
                os.unlink("data", dir_fd=stage_fd)
            except OSError:
                logger.warning("Could not remove staged file in %s", staging, exc_info=True)
        if stage_fd is not None:
            os.close(stage_fd)
        try:
            os.rmdir(staging, dir_fd=parent_fd)
        except OSError:
            logger.warning("Could not remove staging directory %s", staging, exc_info=True)


def _publish_exclusive(stage_fd: int, parent_fd: int, safe_name: str, before_name=None) -> str:
    """Atomically give a finished copy its next free name, without overwriting."""
    from deerflow.uploads.manager import claim_unique_filename

    seen = set(os.listdir(parent_fd))
    while True:
        candidate = claim_unique_filename(safe_name, seen)
        if before_name is not None:
            before_name(candidate)
        try:
            os.link("data", candidate, src_dir_fd=stage_fd, dst_dir_fd=parent_fd, follow_symlinks=False)
            return candidate
        except FileExistsError:
            continue
        except OSError as exc:
            if exc.errno == errno.EEXIST:
                continue
            raise


def _private_control(root: Path, control_root: Path, root_fd: int) -> int:
    """Hold a separate, same-filesystem control root; never fall back to data."""
    fd = open_directory_source(control_root)
    try:
        metadata = os.fstat(fd)
        visible = os.fstat(root_fd)
        if metadata.st_uid != os.geteuid() or stat.S_IMODE(metadata.st_mode) != 0o700 or metadata.st_dev != visible.st_dev:
            raise StoreError("Copy control must be private and share the resource filesystem")
        if (metadata.st_dev, metadata.st_ino) == (visible.st_dev, visible.st_ino):
            raise StoreError("Copy control cannot be the visible root")
        data_path, control_path = root.resolve(), control_root.resolve()
        if control_path.is_relative_to(data_path) or data_path.is_relative_to(control_path):
            raise StoreError("Copy control and visible roots must not overlap")
        return fd
    except BaseException:
        os.close(fd)
        raise


def copy_into(root: Path, source: Path, *, name: str, folder: str | None, folder_mode: int, file_mode: int, control_root: Path | None = None, before_name=None) -> StoredFile:
    """Copy *source*'s exact bytes under *root* as *name* in *folder*.

    A name that already exists is kept: the copy takes the next free
    ``_N`` suffix, never overwriting. Hidden staging holds the bytes until
    copying finishes; an exclusive hard link publishes them atomically, so
    racing copies both land and readers never see partial content. A failed
    copy removes its staging. *source* is opened without following a link and
    must be a regular file; the folder is walked without following a link.
    *folder_mode* and *file_mode* are what the area's readers and writers
    need: the person's files are written by the sandbox too, the Shared area
    only by the Gateway.
    """
    from deerflow.uploads.manager import normalize_filename

    relative_folder = normalize_relative_path(folder or "", allow_empty=True)
    try:
        safe_name = normalize_filename(name)
    except ValueError as exc:
        raise StoreError(str(exc)) from None
    if safe_name.startswith("."):
        raise StoreError(f"Name is hidden: {name!r}")
    if not _ATOMIC_PUBLICATION:
        raise StoreError("Atomic file publication requires descriptor-relative hard links")

    from deerflow.spaces.workflows import mark_effect

    mark_effect()
    folders = relative_folder.split("/") if relative_folder else []
    relative_dir = relative_folder + "/" if relative_folder else ""

    source_fd = open_regular_source(source)
    try:
        walk = _DirWalk(root)
        control_fd = None
        try:
            if control_root is not None:
                control_fd = _private_control(root, control_root, walk.fd)
            for segment in folders:
                walk.descend(segment, create=True, mode=folder_mode)
            with _staged_copy(control_fd if control_fd is not None else walk.fd) as (stage_fd, target_fd):
                sha256 = _copy_bytes(source_fd, target_fd)
                os.fchmod(target_fd, file_mode)
                metadata = os.fstat(target_fd)
                remember = None if before_name is None else lambda leaf: before_name(relative_dir + leaf, metadata, sha256)
                candidate = _publish_exclusive(stage_fd, walk.fd, safe_name, remember)
        finally:
            if control_fd is not None:
                os.close(control_fd)
            walk.close()
    finally:
        os.close(source_fd)
    return _entry(f"{relative_dir}{candidate}", metadata, sha256=sha256)
