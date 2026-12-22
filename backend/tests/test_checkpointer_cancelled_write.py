"""Stopping a run in the middle of a checkpoint write leaves SQLite writable.

The checkpointer keeps one connection to the database that everything else
writes to as well. A write cut off before its commit would keep the write lock
until the next checkpoint, which a blocked run can never reach.
"""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiosqlite
import pytest

from app.gateway.checkpoint_retention import enforce_completed_run_retention
from deerflow.config.database_config import DatabaseConfig
from deerflow.runtime.checkpoint_state import CheckpointStateAccessor, build_state_mutation_graph
from deerflow.runtime.checkpointer.async_provider import make_checkpointer
from deerflow.runtime.goal import build_goal_state, read_thread_goal, write_thread_goal
from deerflow.runtime.runs.worker import _persist_goal_evaluation, persist_run_durations

pytestmark = pytest.mark.asyncio

THREAD = {"configurable": {"thread_id": "thread", "checkpoint_ns": ""}}


async def _evaluate_goal(saver, goal, mode):
    evaluation = {"satisfied": False, "blocker": "missing_evidence", "reason": "", "evidence_summary": ""}
    await _persist_goal_evaluation(bridge=AsyncMock(), checkpointer=saver, thread_id="thread", run_id="run", goal=goal, evaluation=evaluation, no_progress_count=0)


async def _record_duration(saver, goal, mode):
    await persist_run_durations(checkpointer=saver, thread_id="thread", durations={"run": 1})


async def _update_state(saver, goal, mode):
    """The way a manual compaction and a rollback write."""
    accessor = CheckpointStateAccessor.bind(build_state_mutation_graph("manual_compaction", mode), saver, mode=mode)
    await accessor.aupdate(dict(THREAD), {"title": "New"}, as_node="manual_compaction")


async def _delete_thread(saver, goal, mode):
    """The way a rollback to an empty thread writes."""
    await saver.adelete_thread("thread")


async def _prune(saver, goal, mode):
    """The way each run removes the duration checkpoint of the one before."""
    await enforce_completed_run_retention(checkpointer=saver, thread_id="thread")


WRITES = pytest.mark.parametrize("write", [_evaluate_goal, _record_duration, _update_state, _delete_thread, _prune])
MODES = pytest.mark.parametrize("mode", ["full", "delta"])


@asynccontextmanager
async def _checkpointer(tmp_path, mode, write):
    config = DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path), checkpoint_channel_mode=mode)
    async with make_checkpointer(SimpleNamespace(checkpointer=None, database=config, checkpoint_cache=None)) as saver:
        await write_thread_goal(saver, "thread", build_goal_state("Finish"), create_if_missing=True)
        if write is _prune:
            assert await persist_run_durations(checkpointer=saver, thread_id="thread", durations={"earlier": 1})
        yield saver, await read_thread_goal(saver, "thread"), config.sqlite_path


@MODES
@WRITES
async def test_a_failed_checkpoint_write_does_not_fail_the_next_ones(tmp_path, write, mode):
    """Left open, its transaction would pin the next read's snapshot, and SQLite refuses to write on an old one."""
    async with _checkpointer(tmp_path, mode, write) as (saver, goal, path):
        connection = saver.source_saver.conn
        await connection.execute("PRAGMA busy_timeout=0")
        other = sqlite3.connect(path, isolation_level=None)
        try:
            other.execute("CREATE TABLE other (value)")
            other.execute("BEGIN IMMEDIATE")
            if write is _evaluate_goal:  # it logs the error
                await write(saver, goal, mode)
            else:
                with pytest.raises(sqlite3.OperationalError, match="^database is locked$"):
                    await write(saver, goal, mode)
            other.execute("ROLLBACK")
            assert not connection.in_transaction

            await saver.aget_tuple(THREAD)
            other.execute("INSERT INTO other VALUES (1)")
            assert await persist_run_durations(checkpointer=saver, thread_id="thread", durations={"later": 1})
        finally:
            other.close()


async def test_a_failed_rollback_does_not_hide_the_error_of_the_write(tmp_path, monkeypatch):
    async with _checkpointer(tmp_path, "full", _prune) as (saver, goal, path):
        rollback = AsyncMock(side_effect=sqlite3.OperationalError("no rollback"))
        monkeypatch.setattr(aiosqlite.Connection, "commit", AsyncMock(side_effect=sqlite3.OperationalError("disk is full")))
        monkeypatch.setattr(aiosqlite.Connection, "rollback", rollback)
        for count, write in enumerate((_prune, _delete_thread), start=1):
            with pytest.raises(sqlite3.OperationalError, match="disk is full"):
                await write(saver, goal, "full")
            assert rollback.await_count == count
            assert not saver.source_saver.lock.locked()


@MODES
@WRITES
async def test_a_cancelled_checkpoint_write_releases_the_write_lock(tmp_path, monkeypatch, write, mode):
    async with _checkpointer(tmp_path, mode, write) as (saver, goal, path):
        execute, cut = aiosqlite.Connection._execute, []

        async def cut_off(self, fn, *args, **kwargs):
            result = await execute(self, fn, *args, **kwargs)
            if not cut and args and isinstance(args[0], str) and args[0].startswith(("INSERT", "DELETE")):
                # Stop arrives when the row is written and before the commit.
                cut.append(1)
                task.cancel()
                await asyncio.sleep(0)
            return result

        monkeypatch.setattr(aiosqlite.Connection, "_execute", cut_off)
        task = asyncio.create_task(write(saver, goal, mode))
        await asyncio.wait({task})
        assert cut and task.cancelled()

        other = sqlite3.connect(path, timeout=0)
        try:
            other.execute("BEGIN IMMEDIATE")
            other.rollback()
        finally:
            other.close()
