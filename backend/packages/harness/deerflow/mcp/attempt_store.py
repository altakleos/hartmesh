"""Private installation history. One short, synchronous decision per transaction."""

import hmac
import json
import os
import re
import secrets
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path

MAX_ATTEMPTS = 1024
MAX_BYTES = 8 * 1024 * 1024
_DB = "attempts.sqlite3"
_KEY = "attempts.key"
_MAX_FILE = MAX_BYTES * 3
_SCHEMA = "CREATE TABLE attempts(id INTEGER PRIMARY KEY CHECK(id=1), body BLOB NOT NULL, tag BLOB NOT NULL)"
_ID = re.compile("[0-9a-f]{32}")
_ERROR = "Attempt history unavailable"


def _require(valid):
    if not valid:
        raise ValueError(_ERROR)


def _encode(rows):
    _require(type(rows) is dict and len(rows) <= MAX_ATTEMPTS)
    _require(all(type(key) is str and _ID.fullmatch(key) and type(row) is dict for key, row in rows.items()))
    body = bytearray()
    encoder = json.JSONEncoder(allow_nan=False, ensure_ascii=False, separators=(",", ":"))
    for chunk in encoder.iterencode(rows):
        _require(len(chunk) <= MAX_BYTES)
        body.extend(chunk.encode())
        _require(len(body) <= MAX_BYTES)
    _require(json.loads(body) == rows)
    return bytes(body)


def _private(path, *, directory=False):
    info = path.lstat()
    _require(info.st_uid == os.geteuid() and not info.st_mode & 0o077)
    if directory:
        _require(stat.S_ISDIR(info.st_mode))
    else:
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= _MAX_FILE)
    return info.st_dev, info.st_ino


def _read_key(marker):
    _private(marker)
    with marker.open("rb") as source:
        key = source.read(33)
    _require(len(key) == 32)
    return key


@contextmanager
def _database(directory, *, create=False):
    if create:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    _private(directory, directory=True)
    database = directory / _DB
    marker = directory / _KEY
    journal = directory / (_DB + "-journal")
    for suffix in ("-wal", "-shm"):
        _require(not os.path.lexists(directory / (_DB + suffix)))
    if create:
        _require(not os.path.lexists(database) and not os.path.lexists(journal))
        # Leave the exclusive marker in place even on interrupted provisioning.
        with os.fdopen(os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as output:
            output.write(secrets.token_bytes(32))
            output.flush()
            os.fsync(output.fileno())
        os.close(os.open(database, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        for path in (directory, directory.parent):
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    key = _read_key(marker)
    original = _private(database)
    try:
        _private(journal)
    except FileNotFoundError:
        pass
    with closing(sqlite3.connect(database.absolute().as_uri() + "?mode=rw", uri=True)) as db, db:
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_BYTES + 4096)
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("BEGIN IMMEDIATE")
        _require(db.execute("PRAGMA journal_mode").fetchone() == ("delete",))
        pages = _MAX_FILE // db.execute("PRAGMA page_size").fetchone()[0]
        _require(db.execute(f"PRAGMA max_page_count={pages}").fetchone() == (pages,))
        if create:
            db.execute(_SCHEMA)
            db.execute("PRAGMA user_version=1")
            db.execute("INSERT INTO attempts VALUES(1,?,?)", (b"{}", hmac.digest(key, b"{}", "sha256")))
        _require(db.execute("PRAGMA user_version").fetchone() == (1,))
        _require(db.execute("SELECT sql FROM sqlite_master LIMIT 2").fetchall() == [(_SCHEMA,)])
        yield db, key
        _require(_private(database) == original and hmac.compare_digest(_read_key(marker), key))
    _require(_private(database) == original and hmac.compare_digest(_read_key(marker), key))


class Store:
    """Use a trusted, dedicated directory shared by all workers on this host."""

    @classmethod
    def create(cls, directory: Path) -> "Store":
        try:
            with _database(directory, create=True):
                pass
        except (OSError, sqlite3.Error, ValueError):
            raise ValueError(_ERROR) from None
        return cls(directory)

    def __init__(self, directory: Path):
        self._directory = directory
        self._installation = None
        with self.write():
            pass

    @contextmanager
    def write(self):
        """Yield a detached JSON map while holding SQLite's writer reservation.

        Never wait for a service inside the block. Only use a decision after
        successful context exit, including when returning from within it.
        """
        caller = False
        try:
            with _database(self._directory) as (db, key):
                identity_tag = hmac.digest(key, b"installation", "sha256")
                if self._installation is None:
                    self._installation = identity_tag
                _require(hmac.compare_digest(self._installation, identity_tag))
                ((identity, body, tag),) = db.execute("SELECT id,body,tag FROM attempts LIMIT 2")
                _require(identity == 1 and type(body) is bytes and type(tag) is bytes and len(body) <= MAX_BYTES)
                _require(hmac.compare_digest(hmac.digest(key, body, "sha256"), tag))
                rows = json.loads(body)
                _require(_encode(rows) == body)
                caller = True
                yield rows
                caller = False
                updated = _encode(rows)
                if updated != body:
                    result = db.execute("UPDATE attempts SET body=?,tag=? WHERE id=1", (updated, hmac.digest(key, updated, "sha256")))
                    _require(result.rowcount == 1)
        except (OSError, sqlite3.Error, ValueError, TypeError, RecursionError, OverflowError):
            if caller:
                raise
            raise ValueError(_ERROR) from None
