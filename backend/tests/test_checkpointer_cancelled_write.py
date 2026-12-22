"""Stopping a run in the middle of a checkpoint write leaves SQLite writable.

The checkpointer keeps one connection to the database that everything else
writes to as well. A write cut off before its commit would keep the write lock
until the next checkpoint, which a blocked run can never reach.
"""

from __future__ import annotations

import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiosqlite
import pytest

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


@pytest.mark.parametrize("mode", ["full", "delta"])
@pytest.mark.parametrize("write", [_evaluate_goal, _record_duration, _update_state, _delete_thread])
async def test_a_cancelled_checkpoint_write_releases_the_write_lock(tmp_path, monkeypatch, write, mode):
    config = DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path), checkpoint_channel_mode=mode)
    async with make_checkpointer(SimpleNamespace(checkpointer=None, database=config, checkpoint_cache=None)) as saver:
        await write_thread_goal(saver, "thread", build_goal_state("Finish"), create_if_missing=True)
        goal = await read_thread_goal(saver, "thread")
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

        other = sqlite3.connect(config.sqlite_path, timeout=0)
        try:
            other.execute("BEGIN IMMEDIATE")
            other.rollback()
        finally:
            other.close()
