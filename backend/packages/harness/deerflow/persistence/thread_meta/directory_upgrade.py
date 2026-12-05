"""Offline cutover of ordinary thread directories. Logical IDs and database rows stay intact."""

from __future__ import annotations

import os
import re
import stat
import sys
import tempfile
import threading
from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from deerflow.utils.thread_id import thread_id_from_storage_name, thread_storage_name, validate_thread_id

_MARKER = ".hartmesh-ordinary-storage-v1"
_PROVISIONER_MARKER = ".hartmesh-thread-storage-v1"
_MARKER_TEXT = "hartmesh ordinary thread storage v1\n"
_HELP = "Stop all writers and run backend/scripts/migrate_thread_storage.py."


class DirectoryUpgradeRequired(RuntimeError):
    """Storage must be qualified offline before ordinary thread files can be served."""


class OwnershipInventoryRequired(DirectoryUpgradeRequired):
    """Recorded identities must resolve every legacy leaf before any rename."""


def _directory(path: Path, *, required: bool = False) -> bool:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        if required:
            raise
        return False
    if path.is_symlink() or path.is_junction() or not stat.S_ISDIR(mode):
        raise DirectoryUpgradeRequired(f"Expected an ordinary directory at {path}. {_HELP}")
    return True


def _qualified(root: Path, name: str = _MARKER) -> bool:
    marker = root / name
    try:
        mode = marker.lstat().st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(mode) or marker.stat().st_size != len(_MARKER_TEXT) or marker.read_bytes() != _MARKER_TEXT.encode():
        raise DirectoryUpgradeRequired(f"Invalid qualification marker at {marker}. {_HELP}")
    return True


def _qualify(root: Path, name: str = _MARKER) -> None:
    if _qualified(root, name):
        return
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=root, prefix=".thread-storage-", delete=False) as temp:
        temporary = Path(temp.name)
        try:
            temp.write(_MARKER_TEXT.encode())
            temp.flush()
            if os.name == "posix":
                os.fchmod(temp.fileno(), 0o644)  # Offline operator and Gateway can run under different UIDs.
            os.fsync(temp.fileno())
            temp.close()
            temporary.replace(root / name)
        finally:
            temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class StorageLayout:
    home: Path | None
    jsonl_bucket: Path | None = None
    provisioner_buckets: tuple[Path, ...] = ()

    def buckets(self) -> Iterator[tuple[Path, str | None]]:
        """Enumerate only known ordinary roots, without resolving descendant links."""
        if self.home is not None:
            _directory(self.home)
        if self.jsonl_bucket is not None:
            _directory(self.jsonl_bucket.parent)
        seen = set()
        for path in self.provisioner_buckets:
            _directory(path, required=True)
            if path.resolve(strict=True) != path.absolute() or path.name.lower() == "conversations":
                raise DirectoryUpgradeRequired(f"Select the actual ordinary provisioner bucket at {path}")
        fallback = self.home / "threads" if self.home is not None else None
        for path in (fallback, self.jsonl_bucket, *self.provisioner_buckets):
            if path is not None and path.absolute() not in seen:
                seen.add(path.absolute())
                yield path, None
        if self.home is None:
            return
        users = self.home / "users"
        if _directory(users):
            for owner in _entries(users):
                if owner.is_dir() or owner.is_symlink() or owner.is_junction():
                    _directory(owner, required=True)
                    yield owner / "threads", owner.name

    def marker_roots(self) -> set[Path]:
        roots = {path.absolute() for path in self.provisioner_buckets}
        if self.home is not None:
            roots.add(self.home.absolute())
        if self.jsonl_bucket is not None and (self.home is None or self.jsonl_bucket.absolute() != self.home.absolute() / "threads"):
            roots.add(self.jsonl_bucket.absolute())
        return roots


def _entries(path: Path) -> Iterator[Path]:
    with os.scandir(path) as entries:
        for entry in entries:
            yield Path(entry.path)


def _leaves(bucket: Path) -> Iterator[tuple[str, Path]]:
    if not _directory(bucket):
        return
    for path in _entries(bucket):
        try:
            thread_id = thread_id_from_storage_name(path.name) if path.name.startswith("~") else validate_thread_id(path.name)
        except ValueError:
            if path.name.startswith("~"):
                raise DirectoryUpgradeRequired(f"Unrecognized encoded thread name at {path}. {_HELP}") from None
            continue
        _directory(path, required=True)
        yield thread_id, path


def _aliases(path: Path, spelling: str) -> bool:
    try:
        return path.samefile(path.with_name(spelling))
    except FileNotFoundError:
        return False


def _folds(path: Path) -> bool:
    spelling = path.name.swapcase()
    return spelling != path.name and _aliases(path, spelling)


def require_current_thread_bucket(bucket: Path, *, qualified: bool, qualification_root: Path | None = None) -> None:
    for thread_id, path in _leaves(bucket):
        if path.name == thread_storage_name(thread_id):
            if qualified or path.name.startswith("~") or not _folds(path):
                continue
            # A concurrent worker can qualify a fresh root and make its first
            # lowercase write after our initial marker read. Never use the
            # marker to admit a raw mixed-case leaf.
            qualified = qualification_root is not None and _qualified(qualification_root)
            if qualified:
                continue
        raise DirectoryUpgradeRequired(f"Existing thread storage requires qualification at {path}. {_HELP}")


def is_provisioner_thread_bucket(bucket: Path) -> bool:
    return _qualified(bucket, _PROVISIONER_MARKER)


def require_current_fallback_bucket(home: Path) -> None:
    bucket, _, root = next(_ordinary_buckets(StorageLayout(home), _mounts()))
    require_current_thread_bucket(bucket, qualified=_qualified(root) or _qualified(bucket))


def require_provisioner_qualification(bucket: Path) -> None:
    _directory(bucket, required=True)
    if not is_provisioner_thread_bucket(bucket):
        raise DirectoryUpgradeRequired(f"Unqualified provisioner bucket {bucket}. {_HELP}")
    require_current_thread_bucket(bucket, qualified=True)


def admit_thread_storage(layout: StorageLayout) -> None:
    """Check before starting writers, including for in-memory database deployments."""
    for external in layout.provisioner_buckets:
        require_provisioner_qualification(external)
    roots = layout.marker_roots()
    qualified = {root for root in roots if _qualified(root)}
    for bucket, _, root in _ordinary_buckets(layout, _mounts()):
        if root not in roots and bucket.exists():
            roots.add(root)
            if _qualified(root):
                qualified.add(root)
        require_current_thread_bucket(bucket, qualified=root in qualified, qualification_root=root)
    # Remember a fresh volume so the first ordinary lowercase write on a folding
    # filesystem doesn't make the next startup look like a pre-cutover install.
    for root in roots - qualified:
        _qualify(root)


def _mounts() -> set[Path]:
    if sys.platform != "linux":
        return set()
    # st_dev / ismount miss same-device bind mounts. The mount point is field
    # five even when the optional fields before the separator are present.
    lines = Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="surrogateescape").splitlines()
    return {Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4])) for line in lines}


def _ordinary_buckets(layout: StorageLayout, mounts: set[Path]) -> Iterator[tuple[Path, str | None, Path]]:
    roots = layout.marker_roots()
    for bucket, owner in layout.buckets():
        leaf = bucket.absolute()
        root = max((r for r in roots if leaf.is_relative_to(r)), key=lambda r: len(r.parts))
        # A marker at home cannot qualify storage newly mounted below it.
        # Mounting the selected home or a separately selected node bucket is fine.
        for part in (leaf, *leaf.parents):
            if part == root:
                break
            if part in mounts or (sys.platform != "linux" and part.is_mount()):
                root = leaf
                break
        yield bucket, owner, root


def _check_move_mounts(source: Path, root: Path, mounts: set[Path]) -> None:
    path = source.absolute()
    if any(m.is_relative_to(path) or (path.is_relative_to(m) and m != root and m.is_relative_to(root)) for m in mounts):
        raise DirectoryUpgradeRequired(f"Unmount nested storage before moving {source}")
    if sys.platform != "linux":

        def onerror(exc: OSError) -> None:
            raise exc

        for parent, dirs, _ in os.walk(path, onerror=onerror):
            for candidate in (Path(parent), *(Path(parent) / name for name in dirs)):
                if candidate.is_mount() or candidate.is_junction():
                    raise DirectoryUpgradeRequired(f"Unmount nested storage before moving {source}")


def _check_sandbox_locks(source: Path) -> None:
    # AIO's creation flock lives directly in the thread root. The operator
    # also drains process-local/Redis execution leases and all mounted Pods.
    for path in source.glob("*.lock"):
        if not stat.S_ISREG(path.lstat().st_mode):
            raise DirectoryUpgradeRequired(f"Unexpected sandbox lock file at {path}")
        with path.open("rb") as handle:
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise DirectoryUpgradeRequired(f"Could not acquire sandbox lock {path}. Drain its writer.") from exc


def migrate_thread_storage(layout: StorageLayout, owners: Mapping[str, str | None], *, apply: bool) -> list[tuple[Path, Path]]:
    """Preflight the complete layout; an offline retry resumes remaining atomic renames."""
    if layout.home is not None:
        _directory(layout.home, required=True)
    variants = defaultdict(list)
    for tid, owner in owners.items():
        variants[validate_thread_id(tid).lower()].append((tid, owner))
    roots = layout.marker_roots()
    for root in roots:
        _qualified(root)
    for bucket in layout.provisioner_buckets:
        is_provisioner_thread_bucket(bucket)
    mounts = _mounts()
    moves = []
    for bucket, owner, root in _ordinary_buckets(layout, mounts):
        if root not in roots and bucket.exists():
            _qualified(root)
            roots.add(root)
        qualified = _qualified(root)
        for tid, source in _leaves(bucket):
            if source.name.startswith("~"):
                continue
            target = bucket / thread_storage_name(tid)
            moving = source.name != target.name  # pathlib compares case-insensitively on Windows
            if not moving and (qualified or not _folds(source)):
                continue
            # A recorded variant without files is safe on a case-sensitive mount.
            # On a folding mount its historical writes could share the same leaf.
            matched = []
            for spelling, recorded_owner in variants[tid.lower()]:
                if owner is not None and recorded_owner != owner:
                    if recorded_owner is not None and not _aliases(bucket.parent, recorded_owner):
                        continue
                if _aliases(source, spelling):
                    matched.append((spelling, recorded_owner))
            if len(matched) != 1 or matched[0][0] != tid or (owner is not None and matched[0][1] != owner):
                raise OwnershipInventoryRequired(f"Uncertain historical ownership at {source}. Reconcile the thread inventory and backups.")
            if moving:
                if os.path.lexists(target):
                    raise DirectoryUpgradeRequired(f"Both {source} and {target} exist. Reconcile the two directories offline.")
                _check_move_mounts(source, root, mounts)
                _check_sandbox_locks(source)
                moves.append((source, target))
    if apply:
        for source, target in moves:
            if os.path.lexists(target):
                raise DirectoryUpgradeRequired(f"Destination appeared during offline migration: {target}")
            source.rename(target)
        for root in roots:
            _qualify(root)
        for bucket in layout.provisioner_buckets:
            _qualify(bucket, _PROVISIONER_MARKER)
    return moves


def gateway_storage_layout(run_events_backend: str | None) -> StorageLayout:
    from deerflow.config.paths import get_paths

    # The JSONL store has its own historical cwd-relative base even when
    # DEER_FLOW_HOME or DEER_FLOW_PROJECT_ROOT selects a different runtime home.
    jsonl = Path.cwd() / ".deer-flow" / "threads" if run_events_backend == "jsonl" else None
    return StorageLayout(get_paths().base_dir, jsonl_bucket=jsonl)


class ThreadStorageAdmission:
    """Serialize an embedded consumer's first use of its configured ordinary storage."""

    def __init__(self, layout: StorageLayout):
        self._layout = layout
        self._lock = threading.Lock()
        self._admitted = False

    def ensure(self, *, if_present: Path | None = None) -> None:
        """Reads of a missing bucket can return empty without creating storage."""
        if self._admitted:
            return
        with self._lock:
            if self._admitted or (if_present is not None and not _directory(if_present)):
                return
            admit_thread_storage(self._layout)
            self._admitted = True
