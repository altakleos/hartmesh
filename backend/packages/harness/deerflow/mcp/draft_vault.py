"""Synchronous private draft storage. The host must independently authorize every use."""

import hashlib
import math
import os
import re
import secrets
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path
from time import time

MAX_BYTES = 8 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
MAX_RECORDS = 128
_MAX_DATABASE = 48 * 1024 * 1024
_DATABASE = "drafts.sqlite3"
_FILES = (_DATABASE, *(_DATABASE + suffix for suffix in ("-journal", "-wal", "-shm")))
_KEY = re.compile("[a-f0-9]{64}")
_ERROR = "Draft unavailable"


def _require(condition):
    if not condition:
        raise ValueError(_ERROR)


def _key(value):
    _require(type(value) is str and _KEY.fullmatch(value))


def _body(value):
    _require(type(value) is bytes and len(value) <= MAX_BYTES)


def _deadline(value):
    _require(type(value) in (float, int) and math.isfinite(value) and value > time())
    return float(value)


def _checksum(binding, handle, deadline, body):
    digest = hashlib.sha256((binding + handle + deadline.hex()).encode("ascii"))
    digest.update(body)
    return digest.digest()


@contextmanager
def _locked(directory, *, create=False):
    """Keep database recovery, transactions and removal under the same directory lock."""
    try:
        import fcntl

        if create:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            yield None
            return
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            info = os.fstat(fd)
            _require(info.st_uid == os.geteuid() and not info.st_mode & 0o077)
            yield fd
        finally:
            os.close(fd)
    except (ImportError, OSError, sqlite3.Error, OverflowError, ValueError, TypeError):
        raise ValueError(_ERROR) from None


def _check_files(fd, create):
    for name in _FILES:
        try:
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            if name == _DATABASE:
                _require(create)
                os.close(os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd))
                os.fsync(fd)
            continue
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.geteuid() and not info.st_mode & 0o077)
        if name == _DATABASE:
            _require(info.st_size <= _MAX_DATABASE)


def _initialize(db):
    db.execute("PRAGMA trusted_schema = OFF")
    db.execute("PRAGMA synchronous = FULL")
    db.execute("PRAGMA secure_delete = ON")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    _require(version in (0, 1))
    _require(db.execute("PRAGMA journal_mode").fetchone()[0] == "delete")
    pages = _MAX_DATABASE // db.execute("PRAGMA page_size").fetchone()[0]
    _require(db.execute(f"PRAGMA max_page_count={pages}").fetchone()[0] == pages)
    db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_BYTES + 4096)
    if version == 0:
        _require(not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone())
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE drafts(handle TEXT PRIMARY KEY, binding TEXT NOT NULL, deadline REAL NOT NULL, body BLOB NOT NULL, checksum BLOB NOT NULL)")
            db.execute("PRAGMA user_version = 1")
    # Reclaim expiry even when the next operation fails or the store was full.
    with db:
        db.execute("DELETE FROM drafts WHERE deadline <= ?", (time(),))


def _space(db, body, *, replacing=None):
    _body(body)
    count, size = db.execute("SELECT count(*), coalesce(sum(length(body)),0) FROM drafts WHERE handle IS NOT ?", (replacing,)).fetchone()
    _require(count < MAX_RECORDS and size + len(body) <= MAX_TOTAL)


def _get(db, binding, handle):
    _key(binding)
    _key(handle)
    row = db.execute("SELECT deadline, body, checksum FROM drafts WHERE handle=? AND binding=?", (handle, binding)).fetchone()
    _require(row is not None)
    deadline, body, checksum = row
    _body(body)
    deadline = _deadline(deadline)
    _require(checksum == _checksum(binding, handle, deadline, body))
    return deadline, body


class Vault:
    """One dedicated, server-controlled local directory per owner."""

    def __init__(self, directory: Path):
        self._directory = directory

    @contextmanager
    def _transaction(self, *, create=False):
        with _locked(self._directory, create=create) as fd:
            _require(fd is not None)
            _check_files(fd, create)
            with closing(sqlite3.connect(self._directory / _DATABASE)) as db:
                _initialize(db)
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    yield db

    def create(self, binding: str, deadline: float, body: bytes) -> str:
        with self._transaction(create=True) as db:
            _key(binding)
            deadline = _deadline(deadline)
            _space(db, body)
            handle = secrets.token_hex(32)
            db.execute("INSERT INTO drafts VALUES (?,?,?,?,?)", (handle, binding, deadline, body, _checksum(binding, handle, deadline, body)))
            _deadline(deadline)
        _deadline(deadline)
        return handle

    def read(self, binding: str, handle: str) -> bytes:
        with self._transaction() as db:
            deadline, body = _get(db, binding, handle)
        _deadline(deadline)
        return body

    def claim(self, binding, handle, proposal, expected):
        """Transfer custody once. The old binding cannot consume this preparation."""
        return self.claim_many(binding, [(handle, proposal, expected)])[0]

    def claim_many(self, binding, transfers):
        """Acquire the entire ordered set of grants in one vault commit."""
        _require(type(transfers) is list and 0 < len(transfers) <= MAX_RECORDS)
        deadlines = []
        with self._transaction() as db:
            for handle, proposal, expected in transfers:
                _key(proposal)
                deadline, body = _get(db, binding, handle)
                _require(body == expected and proposal != binding)
                db.execute("UPDATE drafts SET binding=?,checksum=? WHERE handle=?", (proposal, _checksum(proposal, handle, deadline, body), handle))
                deadlines.append(deadline)
            _deadline(min(deadlines))
        _deadline(min(deadlines))
        return deadlines

    def replace(self, binding: str, handle: str, body: bytes) -> None:
        with self._transaction() as db:
            deadline, _ = _get(db, binding, handle)
            _space(db, body, replacing=handle)
            db.execute("UPDATE drafts SET body=?,checksum=? WHERE handle=?", (body, _checksum(binding, handle, deadline, body), handle))
            _deadline(deadline)
        _deadline(deadline)

    def _remove(self, binding, handle, expected=None):
        with self._transaction() as db:
            deadline, body = _get(db, binding, handle)
            if expected is not None:
                _require(body == expected)
            db.execute("DELETE FROM drafts WHERE handle=?", (handle,))
            _deadline(deadline)
        # If durable commit outlasted the action, consumption must stand but
        # its result cannot be used for handoff or to begin a revision.
        return _deadline(deadline)

    def take(self, binding: str, handle: str, expected: bytes) -> None:
        _body(expected)
        self._remove(binding, handle, expected)

    def retire(self, binding: str, handle: str) -> None:
        self._remove(binding, handle)

    def revise(self, binding: str, handle: str) -> float:
        return self._remove(binding, handle)

    def purge(self) -> None:
        if (self._directory / _DATABASE).exists():
            with self._transaction():
                pass

    def erase(self) -> None:
        with _locked(self._directory) as fd:
            if fd is not None:
                for name in _FILES:
                    try:
                        os.unlink(name, dir_fd=fd)
                    except FileNotFoundError:
                        pass
                os.fsync(fd)
