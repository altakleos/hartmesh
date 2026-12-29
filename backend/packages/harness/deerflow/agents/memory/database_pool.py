"""The database for people's memories, whose code runs on threads and not on the host's loop.

``MemoryPool`` has connections and threads of its own, so that nobody here waits for
the loop, for the file pool, or for the database's other users. However slow the
database is and however many wait, a read ends after ``READ_SECONDS`` and a write after
``WAIT_SECONDS``: nothing was read, or nothing is stored. A commit that has begun gets
``_COMMIT_SECONDS`` more; if it never answers it stays open whether it was stored, and
the error says so. A ``checkpoint`` after a clearing has another ``WAIT_SECONDS``, and
what a person asks for can be several of these calls.

No error from here holds a value of a statement, which can be somebody's words.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import sqlite3
import threading
from collections.abc import Callable
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor, wait

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from deerflow.agents.memory.manager import MemoryReadError
from deerflow.persistence.engine import POSTGRES_POOL_RECYCLE_SECONDS, SQLITE_CONNECT_ARGS
from deerflow.persistence.json_compat import dumps_json_safe
from deerflow.persistence.logging import protect_database_logs

logger = logging.getLogger(__name__)

WAIT_SECONDS = 5.0
# Less than the start of a run gives its memory and the date together, so that it still gets the date.
READ_SECONDS = 3.0
# A commit that was begun is waited for this much longer, so that its end is known.
_COMMIT_SECONDS = 1.0
# Each thread holds one connection at most. Saves wait for each other, so they
# never take the threads that the start of a run reads on.
READERS, WRITERS = 3, 2
CONNECTIONS = READERS + WRITERS
# One checkpoint waits this long, and it is tried this often.
_CHECKPOINT_WAIT_MS, _CHECKPOINT_TRIES = 300, 3


class MemoryUnavailable(MemoryReadError, OSError):
    """The database did not answer, or not in time. *nothing_stored* is false when a change may have been stored all the same."""

    # As when a file cannot be read.
    run_goes_on = True

    def __init__(self, message: str, *, nothing_stored: bool = True) -> None:
        super().__init__(message)
        self.nothing_stored = nothing_stored


def require_off_loop() -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise RuntimeError("A person's memory is asked for off the event loop")


class _Act:
    """One transaction between who works on it and who waits for it: either it may store, or the other has given up."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._given_up = False
        self.storing = False

    def may_store(self) -> bool:
        with self._lock:
            self.storing = not self._given_up
            return self.storing

    def give_up(self) -> bool:
        with self._lock:
            self._given_up = not self.storing
            return self._given_up


def _engine(url: str) -> Engine:
    # hide_parameters: a failed statement's values would reach the log with its error.
    options = {"hide_parameters": True, "json_serializer": dumps_json_safe, "pool_size": CONNECTIONS, "max_overflow": 0, "pool_timeout": WAIT_SECONDS, "pool_use_lifo": True}
    wait_ms = int(WAIT_SECONDS * 1000)
    if url.startswith("sqlite"):
        engine = create_engine(url, connect_args={**SQLITE_CONNECT_ARGS, "check_same_thread": False}, **options)

        @event.listens_for(engine, "connect")
        def _set_up(connection, _record):  # noqa: ANN001 -- SQLAlchemy contract
            for pragma in (f"busy_timeout={wait_ms}", "journal_mode=WAL", "synchronous=NORMAL", "foreign_keys=ON"):
                connection.execute(f"PRAGMA {pragma}").close()

        return engine
    # Who waits has given up by then; this frees the thread and the locks. The rest is for a server that went away.
    limits = f"{make_url(url).query.get('options', '')} -c statement_timeout={wait_ms}".strip()
    connect_args = {"options": limits, "connect_timeout": int(WAIT_SECONDS), "tcp_user_timeout": wait_ms, "keepalives_idle": 5, "keepalives_interval": 2, "keepalives_count": 2}
    return create_engine(url, connect_args=connect_args, pool_pre_ping=True, pool_recycle=POSTGRES_POOL_RECYCLE_SECONDS, **options)


class MemoryPool:
    def __init__(self, url: str) -> None:
        protect_database_logs()
        self.engine = _engine(url)
        self._sqlite = self.engine.dialect.name == "sqlite"
        # Reads take no lock and no snapshot, so they need no transaction and its two journeys to the server.
        self._reading = sessionmaker(self.engine.execution_options(isolation_level="AUTOCOMMIT"), expire_on_commit=False)
        self._writing = sessionmaker(self.engine, expire_on_commit=False)
        self._readers = ThreadPoolExecutor(READERS, thread_name_prefix="memory-read")
        self._writers = ThreadPoolExecutor(WRITERS, thread_name_prefix="memory-write")
        # How many use it; only ``pool_of`` and ``give_back`` count.
        self.storages = 0

    def read[T](self, work: Callable[[Session], T], *, seconds: float | None = None) -> T:
        def job(_act: _Act) -> T:
            with self._reading() as session:
                return work(session)

        return self._answer(self._readers, job, READ_SECONDS if seconds is None else min(seconds, READ_SECONDS))

    def write[T](self, work: Callable[[Session], T], *, seconds: float = WAIT_SECONDS) -> T:
        """Run *work* in a transaction and commit it, unless nobody waits for it any more."""

        def job(act: _Act) -> T:
            with self._writing() as session:
                if self._sqlite:
                    connection = session.connection()
                    connection.exec_driver_sql(f"PRAGMA busy_timeout={int(seconds * 1000)}")
                    # From here on nobody else writes, so what is asked first still holds when something is stored.
                    connection.exec_driver_sql("BEGIN IMMEDIATE")
                result = work(session)
                session.flush()
                if act.may_store():
                    session.commit()
                return result

        return self._answer(self._writers, job, seconds)

    def _answer[T](self, threads: ThreadPoolExecutor, job: Callable[[_Act], T], seconds: float) -> T:
        require_off_loop()
        act, failed = _Act(), None
        try:
            future: Future[T] = threads.submit(contextvars.copy_context().run, job, act)
        except RuntimeError:
            raise MemoryUnavailable("The database of people's memories is closed") from None
        if not wait([future], seconds).done and (future.cancel() or act.give_up() or not wait([future], _COMMIT_SECONDS).done):
            failed = "no answer in time"
        else:
            try:
                return future.result()
            except (SQLAlchemyError, sqlite3.Error, CancelledError) as error:
                # Only its name: PostgreSQL's own words can quote a whole row.
                failed = type(getattr(error, "orig", None) or error).__name__
        # Out here, so that the error has not the one with those words behind it.
        logger.warning("The database of people's memories failed (%s)", failed)
        raise MemoryUnavailable("The memory could not be reached", nothing_stored=not act.storing)

    def checkpoint(self) -> None:
        """Put on disk what was committed, on SQLite, where a power cut can undo the last commits. Raises nothing."""
        if not self._sqlite:
            return

        def job(_act: _Act) -> bool:
            with self.engine.connect() as connection:
                connection.exec_driver_sql(f"PRAGMA busy_timeout={_CHECKPOINT_WAIT_MS}")
                try:
                    # Somebody in the way is no error here: the first column says so.
                    return any(not connection.exec_driver_sql("PRAGMA wal_checkpoint(FULL)").one()[0] for _try in range(_CHECKPOINT_TRIES))
                finally:
                    connection.exec_driver_sql(f"PRAGMA busy_timeout={int(WAIT_SECONDS * 1000)}")

        try:
            done = self._answer(self._writers, job, WAIT_SECONDS)
        except MemoryUnavailable:
            done = False
        if not done:
            logger.warning("A memory was cleared, but the database was too busy to put that on disk at once. A power cut in the next moments could undo it")

    def close(self) -> None:
        for threads in (self._readers, self._writers):
            threads.shutdown(wait=False, cancel_futures=True)
        self.engine.dispose()


_pools: dict[str, MemoryPool] = {}
_pools_lock = threading.Lock()


def pool_of(url: str, *, for_storage: bool = False) -> MemoryPool:
    """This process's one pool for a database. It opens its first connection with the first call.

    A storage that is made *for_storage* gives it back with ``give_back``.
    """
    with _pools_lock:
        if url not in _pools:
            _pools[url] = MemoryPool(url)
        _pools[url].storages += for_storage
        return _pools[url]


def give_back(pool: MemoryPool) -> None:
    """One storage less uses it; after the last it is closed."""
    with _pools_lock:
        pool.storages -= 1
        if pool.storages > 0:
            return
        _forget(pool)
    pool.close()


def close_pool(pool: MemoryPool) -> None:
    """Close it for whoever uses it."""
    with _pools_lock:
        _forget(pool)
    pool.close()


def _forget(pool: MemoryPool) -> None:
    for url in [url for url, known in _pools.items() if known is pool]:
        del _pools[url]
