"""A SQLite write that is cut off gives the database's only write lock back.

SQLite keeps a closed connection, with its transaction, alive while one of its
statements is unfinished. A cancelled call leaves such a statement in its
traceback, so without a rollback nobody could write until Python happened to
collect it.
"""

from __future__ import annotations

import asyncio
import sqlite3

import aiosqlite.cursor
import pytest

from deerflow.config.database_config import DatabaseConfig
from deerflow.persistence.channel_leases import SqlChannelLeaseRepository
from deerflow.persistence.engine import SQLITE_CONNECT_ARGS, close_engine, get_session_factory, init_engine_from_config

pytestmark = pytest.mark.asyncio


async def test_a_connection_may_be_closed_twice():
    """A repeated cancellation closes a connection that is closing already."""
    connection = sqlite3.connect(":memory:", **SQLITE_CONNECT_ARGS)
    connection.close()
    connection.close()


@pytest.mark.parametrize(
    ("call", "statement"),
    [
        # SQLAlchemy adds RETURNING to this UPDATE; the row is never fetched.
        (lambda leases: leases.renew("telegram", "A", 1, ttl_seconds=30, transport_running=True), "UPDATE channel_leases"),
        # The read of the new epoch, inside the transaction that wrote it.
        (lambda leases: leases.acquire("telegram", "A", ttl_seconds=30, grace_seconds=1), "SELECT channel_leases"),
    ],
    ids=["update", "read after a write"],
)
async def test_a_cancelled_write_releases_the_write_lock(tmp_path, monkeypatch, call, statement):
    config = DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path))
    await init_engine_from_config(config)
    try:
        leases = SqlChannelLeaseRepository(get_session_factory())
        await leases.acquire("telegram", "A", ttl_seconds=30, grace_seconds=1)
        execute, cut = aiosqlite.cursor.Cursor._execute, []

        async def cut_off(self, fn, *args, **kwargs):
            result = await execute(self, fn, *args, **kwargs)
            if not cut and args and isinstance(args[0], str) and args[0].startswith(statement):
                # The cancellation arrives when the statement has run and before its rows are read.
                cut.append(1)
                asyncio.current_task().cancel()
                await asyncio.sleep(0)
            return result

        monkeypatch.setattr(aiosqlite.cursor.Cursor, "_execute", cut_off)
        # Holding the task holds its traceback, as a log record or an uncollected cycle would.
        task = asyncio.create_task(call(leases))
        await asyncio.wait({task})
        assert cut and task.cancelled()

        other = sqlite3.connect(config.sqlite_path, timeout=0)
        try:
            other.execute("BEGIN IMMEDIATE")
            other.rollback()
        finally:
            other.close()
    finally:
        await close_engine()
