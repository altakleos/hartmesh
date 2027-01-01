"""Make vectors for current memory items in the Gateway, behind saves and reads.

One thread keeps its own connection. The PostgreSQL session that won the
advisory lock does every write. Between transactions only that session stays
open, never an item lock or a snapshot.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from datetime import UTC, datetime
from typing import NamedTuple

from sqlalchemy import Connection, and_, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from deerflow.agents.memory.backends.deermem.deermem.config import EmbeddingConfig
from deerflow.agents.memory.backends.deermem.deermem.core import embedding
from deerflow.agents.memory.database_pool import MemoryPool
from deerflow.config.database_config import DatabaseConfig
from deerflow.config.memory_config import MemoryConfig
from deerflow.persistence import memory_items
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.memory_clearings import WITH_SYNTH, MemoryClearingPendingRow, MemoryClearingRow
from deerflow.persistence.memory_items import Memory, MemoryItemRow, MemoryItemVectorRow
from deerflow.persistence.user.model import UserRow
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)
_BATCH = 16
_LOCK = 7_203_114_586_231_005
_POLL = 15
_STANDBY = 60
_RETRY = 30
_MAX_RETRY = 600


class Unavailable(Exception):
    """The service did not give a usable answer."""


class _Due(NamedTuple):
    memory: Memory
    revision: int
    previous: str
    changed_at: datetime | None

    def scope(self):
        memory = self.memory
        if not memory.user_id:
            return AgentMemoryRow, AgentMemoryRow.instance_id == memory.instance_id
        name = WITH_SYNTH + memory.instance_id if memory.instance_id else memory.agent_name
        return MemoryClearingRow, and_(MemoryClearingRow.user_id == memory.user_id, MemoryClearingRow.agent_name == name, _available())


def _available():
    pending = MemoryClearingPendingRow
    gone = select(UserRow.id).where(UserRow.id == MemoryClearingRow.user_id, UserRow.released_at.is_not(None))
    changing = select(pending.token).where(pending.user_id == MemoryClearingRow.user_id, pending.agent_name == MemoryClearingRow.agent_name)
    return and_(~gone.exists(), ~changing.exists())


def _due(connection: Connection, model: str) -> _Due | None:
    choices = []
    for row in (MemoryClearingRow, AgentMemoryRow):
        person = row is MemoryClearingRow
        keys = (row.user_id, row.agent_name) if person else (row.instance_id,)
        query = select(row.revision, row.vectors_of, row.changed_at, *keys).where(or_(row.vectors_of != model, row.revision != row.vectors_at))
        if person:
            query = query.where(_available())
        found = connection.execute(query.order_by((row.vectors_of == model).desc(), row.changed_at.desc().nulls_last(), *keys).limit(1)).first()
        if found is None:
            continue
        if not person:
            memory = memory_items.of_bot(found.instance_id)
        elif found.agent_name.startswith(WITH_SYNTH):
            memory = memory_items.of_person_with(found.user_id, found.agent_name.removeprefix(WITH_SYNTH))
        else:
            memory = memory_items.of_person(found.user_id, found.agent_name)
        choices.append(_Due(memory, found.revision, found.vectors_of, found.changed_at))
    return max(choices, key=lambda due: (due.previous == model, due.changed_at or datetime.min.replace(tzinfo=UTC)), default=None)


class _Item(NamedTuple):
    n: int
    id: str
    text: str


def _missing(due: _Due, model: str):
    item, vector = MemoryItemRow, MemoryItemVectorRow
    has_vector = select(vector.n).where(vector.n == item.n, vector.model == model)
    row, scope = due.scope()
    current = select(row.revision).where(scope, row.vectors_of == due.previous)
    return select(item.n, item.id, item.text).where(memory_items.where(due.memory), ~has_vector.exists(), current.exists())


def _transaction(connection: Connection):
    # Between transactions SQLAlchemy can silently replace a lost connection.
    # That session has no advisory lock, so the whole turn must end first.
    if connection.invalidated:
        raise ConnectionError
    return connection.begin()


def _store(connection: Connection, due: _Due, model: str, made: dict[_Item, bytes]) -> int:
    row, scope = due.scope()
    same = and_(scope, row.vectors_of == due.previous)
    sqlite = connection.dialect.name == "sqlite"
    if sqlite:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
    if connection.scalar(select(row.revision).where(same).with_for_update(skip_locked=True)) is None:
        return 0
    if not made:
        # An import may have hidden the memory for a moment. Check again
        # under the lock, and let any save in between win.
        return connection.execute(update(row).where(same, row.revision == due.revision, ~_missing(due, model).exists()).values(vectors_of=model, vectors_at=due.revision)).rowcount
    if due.previous and due.previous != model:
        # Switching back after an interrupted pass needs a pass too.
        connection.execute(update(row).where(same).values(vectors_of="", vectors_at=0))
    item = MemoryItemRow
    query = select(item.n, item.id, item.text).where(memory_items.where(due.memory), item.n.in_([source.n for source in made])).order_by(item.n).with_for_update(skip_locked=True)
    # A number can be reused in SQLite. Check the owner, id and exact text under lock.
    rows = []
    for found in connection.execute(query):
        source = _Item(*found)
        if source in made:
            rows.append({"n": source.n, "model": model, "vector": made[source]})
    if rows:
        insert = (sqlite_insert if sqlite else pg_insert)(MemoryItemVectorRow).values(rows)
        connection.execute(insert.on_conflict_do_update(index_elements=["n"], set_={"vector": insert.excluded.vector, "model": insert.excluded.model}))
    return len(rows)


class Worker:
    def __init__(self, settings: EmbeddingConfig):
        self.model = settings.model_id
        self.client = embedding.client(settings)
        self.stop = threading.Event()
        self.wake = threading.Event()
        self._sending = threading.Lock()
        self._current: embedding.Call | None = None
        self._delay = 0

    def close(self) -> None:
        with self._sending:
            self.stop.set()
            self.wake.set()
            current = self._current
            if current is not None:
                current.cancel()

    async def prepare_search(self) -> None:
        """Exercise the question path before indexing can occupy the service."""
        with self._sending:
            if self.stop.is_set():
                return
            self._current = call = self.client.warm_up()
        try:
            await call.wait()
        finally:
            call.cancel()
            with self._sending:
                self._current = None

    def _ask(self, batch: list[_Item]) -> dict[_Item, bytes] | None:
        with self._sending:
            if self.stop.is_set():
                raise Unavailable
            self._current = call = self.client.items([item.text for item in batch])
        try:
            answer = call.result()
        finally:
            self._current = None
        if answer is not None:
            from deerflow.agents.memory.backends.deermem.deermem.core.nearness import pack

            return {item: pack(vector) for item, vector in zip(batch, answer, strict=True)}
        if call.status_code in (400, 413, 422):
            return None
        raise Unavailable

    def step(self, connection: Connection) -> float | None:
        """One batch, then yield for the time the service took. None when idle."""
        with _transaction(connection):
            due = _due(connection, self.model)
            if due is None:
                return None
            missing = _missing(due, self.model)
            batch = [_Item(*r) for r in connection.execute(missing.order_by(MemoryItemRow.n).limit(_BATCH))]
        started = time.monotonic()
        made = self._ask(batch) if batch else {}
        if made is None:
            # Only a second refusal of this one text counts. Do not resend
            # something that was changed or removed during the first request.
            made = {}
            for item in batch:
                with _transaction(connection):
                    current = connection.execute(_missing(due, self.model).where(MemoryItemRow.n == item.n)).first()
                if current == item:
                    made.update(self._ask([item]) or {item: b""})
            if not made:
                return 0
        elapsed = time.monotonic() - started
        if not self.stop.is_set():
            with _transaction(connection):
                committed = _store(connection, due, self.model, made)
            if committed:
                embedding.capacity.count("indexed" if made else "ready", committed)
        return elapsed

    def _pause(self) -> None:
        if not self._delay:
            logger.warning("Updating memory vectors is paused")
        self._delay = min(_MAX_RETRY, self._delay * 2 or _RETRY)
        self.stop.wait(self._delay)

    def _work(self, connection: Connection) -> None:
        while not self.stop.is_set():
            self.wake.clear()
            try:
                delay = self.step(connection)
            except Unavailable:
                if not self.stop.is_set():
                    self._pause()
                continue
            if self.stop.is_set():
                break
            if self._delay:
                self._delay = 0
                logger.info("Updating memory vectors has resumed")
            if delay is None:
                self.wake.wait(_POLL)
            else:
                self.stop.wait(delay)

    def run(self, url: str) -> None:
        while not self.stop.is_set():
            try:
                with closing(MemoryPool(url)) as pool, pool.engine.connect() as connection:
                    owner = True
                    if connection.dialect.name == "postgresql":
                        # Close the physical connection on every exit, including
                        # errors. A new connection has to win the lock again.
                        connection.detach()
                        with connection.begin():
                            owner = connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": _LOCK})
                    if owner:
                        self._work(connection)
                if not owner:
                    self.stop.wait(_STANDBY)
            except Exception:  # noqa: BLE001 -- database errors can quote a row
                self._pause()


def _worker(memory: MemoryConfig | None, database: DatabaseConfig) -> Worker | None:
    from deerflow.agents.memory.database_storage import kept_in_database

    if not isinstance(memory, MemoryConfig) or not memory.enabled or memory.backend_config.get("embedding") is None or not kept_in_database(memory, database):
        return None

    from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
    from deerflow.agents.memory.manager import _resolve_manager_class

    if _resolve_manager_class(memory.manager_class) is not DeerMem:
        return None
    return Worker(EmbeddingConfig.model_validate(memory.backend_config["embedding"]))


@asynccontextmanager
async def _running(worker: Worker | None, database: DatabaseConfig) -> AsyncIterator[None]:
    if worker is None:
        yield
        return
    thread = threading.Thread(target=worker.run, args=(database.app_sync_sqlalchemy_url,), name="memory-vectors", daemon=True)
    with memory_items.on_save(worker.wake.set):
        thread.start()
        try:
            yield
        finally:
            worker.close()
            try:
                await await_drained(asyncio.wait_for(asyncio.to_thread(thread.join, 2), timeout=2))
            except TimeoutError:
                logger.warning("The memory vector worker is still stopping")


@asynccontextmanager
async def background(memory: MemoryConfig | None, database: DatabaseConfig) -> AsyncIterator[Worker | None]:
    """Stop submissions at publication, then replace the worker on the Gateway loop."""
    from deerflow.config.app_config import watch_memory_settings

    loop = asyncio.get_running_loop()
    changed = asyncio.Event()
    ready = loop.create_future()
    lock = threading.Lock()
    worker = None

    def change(settings: MemoryConfig | None) -> None:
        nonlocal memory
        with lock:
            if memory == settings:
                return
            memory = settings
            if worker is not None:
                worker.close()
            loop.call_soon_threadsafe(changed.set)

    async def follow() -> None:
        nonlocal worker
        while True:
            settings = memory
            try:
                candidate = await asyncio.to_thread(_worker, settings, database)
            except Exception:  # noqa: BLE001 -- settings can contain a key
                logger.warning("Cannot start the memory vector worker with these settings")
                candidate = None
            with lock:
                if settings is not memory:
                    continue
                worker = candidate
            if worker is not None:
                await worker.prepare_search()
                if worker.stop.is_set():
                    continue
            async with _running(worker, database):
                if not ready.done():
                    ready.set_result(None)
                while settings is memory and (worker is None or not worker.stop.is_set()):
                    await changed.wait()
                    changed.clear()

    with watch_memory_settings(change):
        task = asyncio.create_task(follow())
        try:
            await asyncio.wait((task, ready), return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                task.result()
            yield worker
        finally:
            task.cancel()
            await await_drained(asyncio.wait([task]))
            if not task.cancelled():
                task.result()
