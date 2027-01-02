"""One encrypted transaction for controlled actions and competing attempts."""

import hmac
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

import sqlalchemy as sa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAX_BYTES = 8 * 1024 * 1024
_local_transaction = ContextVar("controlled_action_transaction", default=None)
_OVERHEAD = 12 + 16  # nonce and GCM tag
_SCHEMA = sa.MetaData()  # Opt-in only, independent of Gateway bootstrap and migrations.
_ACTION_HEAD = sa.Table(
    "mcp_action_head",
    _SCHEMA,
    sa.Column("id", sa.Integer, sa.CheckConstraint("id=1"), primary_key=True, autoincrement=False),
    sa.Column("store_id", sa.LargeBinary, nullable=False),
    sa.Column("revision", sa.BigInteger, nullable=False),
)
_ACTION_HISTORY = sa.Table(
    "mcp_action_history",
    _SCHEMA,
    sa.Column("id", sa.Integer, sa.CheckConstraint("id=1"), primary_key=True, autoincrement=False),
    sa.Column("payload", sa.LargeBinary, nullable=False),
)


class StoreUnavailable(ValueError):
    def __init__(self):
        super().__init__("Action history unavailable")


def _require(condition: bool) -> None:
    if not condition:
        raise StoreUnavailable()


def _encode(value: object) -> bytes:
    data = json.dumps(value, allow_nan=False, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    _require(len(data) <= MAX_BYTES and json.loads(data) == value)
    return data


def _validate(rows: dict, serial: int = 0, floor: int = 0) -> None:
    _require(type(rows) is dict and rows.keys() - {"groups", "tool_choices", "task_choices"} == {"serial", "floor", "actions", "attempts"})
    if "task_choices" in rows:
        _require(type(rows["task_choices"]) is dict and 0 < len(rows["task_choices"]) <= 1024)
        _require(all(key and type(area) is dict and 0 < len(area) <= 1024 for key, area in rows["task_choices"].items()))
    if "tool_choices" in rows:
        _require(type(rows["tool_choices"]) is dict and len(rows["tool_choices"]) <= 1024)
    _require(type(rows["floor"]) is int and type(rows["serial"]) is int)
    _require(floor <= rows["floor"] <= rows["serial"] < 2**63 and serial <= rows["serial"])
    for collection in (rows["actions"], rows["attempts"]):
        _require(type(collection) is dict and all(key and type(record) is dict for key, record in collection.items()))
    _require(all("group" not in a for a in rows["actions"].values()))
    if "groups" in rows:
        from deerflow.mcp.send_history import validate

        validate(rows)


def _sqlite_file(db: sa.Connection) -> tuple[int, int]:
    databases = {name: path for _, name, path in db.exec_driver_sql("PRAGMA database_list")}
    _require(databases.keys() <= {"main", "temp"})
    path = databases["main"]
    _require(bool(path))
    info = Path(path).stat()
    return info.st_dev, info.st_ino


def _lock(db: sa.Connection) -> None:
    _require(getattr(db.connection.driver_connection, "autocommit", False) is not True)
    if db.dialect.name == "sqlite":
        db.exec_driver_sql("PRAGMA synchronous=FULL")
        db.exec_driver_sql("BEGIN IMMEDIATE")
        _require(db.exec_driver_sql("PRAGMA journal_mode").scalar_one() in ("delete", "truncate", "persist", "wal"))
    else:
        _require(db.dialect.name == "postgresql")
        db.exec_driver_sql("SET LOCAL synchronous_commit = on")
        db.exec_driver_sql("SET LOCAL lock_timeout = '5s'")


def _head(db: sa.Connection) -> tuple[bytes, int]:
    # The second statement reads the body only after acquiring the writer lock.
    query = sa.select(_ACTION_HEAD.c.store_id, _ACTION_HEAD.c.revision).where(_ACTION_HEAD.c.id == 1, sa.func.length(_ACTION_HEAD.c.store_id) == 32)
    identity, revision = db.execute(query.with_for_update()).one()
    _require(type(identity) is bytes and type(revision) is int and revision >= 0)
    return identity, revision


def _payload(db: sa.Connection) -> bytes:
    query = sa.select(_ACTION_HISTORY.c.payload).where(_ACTION_HISTORY.c.id == 1, sa.func.length(_ACTION_HISTORY.c.payload) <= MAX_BYTES + _OVERHEAD)
    payload = db.execute(query).scalar_one()
    _require(type(payload) is bytes and _OVERHEAD < len(payload) <= MAX_BYTES + _OVERHEAD)
    return payload


class ActionStore:
    """One installation, one trusted SQL primary. Reopen with the original secret."""

    @classmethod
    def create(cls, engine: sa.Engine, installation: str, secret: bytes) -> "ActionStore":
        """Explicit first provisioning. Existing tables always prevent creation."""
        return cls(engine, installation, secret, _create=True)

    def __init__(self, engine: sa.Engine, installation: str, secret: bytes, *, _create: bool = False):
        _require(type(installation) is str and bool(installation.strip()) and type(secret) is bytes and len(secret) >= 32)
        self._installation = installation
        self._engine = engine
        self._file = None
        self._revision = 0
        try:
            with engine.begin() as db:
                _lock(db)
                if db.dialect.name == "sqlite":
                    self._file = _sqlite_file(db)
                if _create:
                    _SCHEMA.create_all(db, checkfirst=False)
                    db.execute(_ACTION_HEAD.insert().values(id=1, store_id=os.urandom(32), revision=0))
                self._identity, self._revision = _head(db)
                root = hmac.digest(secret, b"action-store/v1/" + self._identity + installation.encode(), "sha256")
                self._cipher = AESGCM(hmac.digest(root, b"storage", "sha256"))
                self._key = hmac.digest(root, b"seal", "sha256")
                if _create:
                    empty = _encode({"serial": 0, "floor": 0, "actions": {}, "attempts": {}})
                    db.execute(_ACTION_HISTORY.insert().values(id=1, payload=self._encrypt(empty, 0)))
                self._load(db, self._revision)
        except Exception:
            raise StoreUnavailable() from None

    @property
    def installation(self) -> str:
        return self._installation

    def seal(self, value: object) -> str:
        """Stable across workers, bound to this installation and provisioned store."""
        try:
            return hmac.digest(self._key, _encode(value), "sha256").hex()
        except Exception:
            raise StoreUnavailable() from None

    def _encrypt(self, body: bytes, revision: int) -> bytes:
        nonce = os.urandom(12)
        return nonce + self._cipher.encrypt(nonce, body, revision.to_bytes(8))

    def _load(self, db: sa.Connection, revision: int) -> tuple[dict, bytes]:
        return self._decode(_payload(db), revision)

    def snapshot(self, db: sa.Connection) -> dict:
        """Read one committed version without waiting for a writer that may need our task lock."""
        head, history = _ACTION_HEAD, _ACTION_HISTORY
        query = sa.select(head.c.store_id, head.c.revision, history.c.payload).select_from(head.join(history, head.c.id == history.c.id))
        identity, revision, payload = db.execute(query.where(head.c.id == 1, sa.func.length(history.c.payload) <= MAX_BYTES + _OVERHEAD)).one()
        _require(identity == self._identity and revision >= self._revision)
        return self._decode(payload, revision)[0]

    def _decode(self, payload: bytes, revision: int) -> tuple[dict, bytes]:
        body = self._cipher.decrypt(payload[:12], payload[12:], revision.to_bytes(8))
        rows = json.loads(body)
        _validate(rows)
        return rows, body

    @contextmanager
    def write(self) -> Iterator[dict]:
        """Keep the block local. Use a result only after successful context exit."""
        caller = False
        try:
            with self._engine.begin() as db:
                _lock(db)
                if self._file:
                    _require(_sqlite_file(db) == self._file)
                identity, revision = _head(db)
                _require(identity == self._identity and revision >= self._revision)
                rows, body = self._load(db, revision)
                self._revision = revision
                serial, floor = rows["serial"], rows["floor"]
                caller = True
                token = _local_transaction.set((self, db))
                try:
                    yield rows
                finally:
                    _local_transaction.reset(token)
                caller = False
                _validate(rows, serial, floor)
                updated = _encode(rows)
                if updated != body:
                    revision += 1
                    payload = self._encrypt(updated, revision)
                    _require(db.execute(_ACTION_HEAD.update().values(revision=revision)).rowcount == 1)
                    _require(db.execute(_ACTION_HISTORY.update().values(payload=payload)).rowcount == 1)
                    _require(_head(db) == (identity, revision) and _payload(db) == payload)
                if self._file:
                    _require(_sqlite_file(db) == self._file)
            self._revision = max(revision, self._revision)
        except Exception:
            if caller:
                raise
            raise StoreUnavailable() from None

    def transaction(self):
        active = _local_transaction.get()
        _require(active and active[0] is self)
        return active[1]
