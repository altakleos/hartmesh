"""Checkpoint admission must hold through the Gateway's normal saver facade."""

from unittest.mock import AsyncMock

import pytest
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from deerflow.runtime.capture_resources import OwnedCheckpointSaver
from deerflow.runtime.checkpointer.cached_saver import CachedHistorySaver
from deerflow.runtime.checkpointer.seed import delete_thread_checkpoints
from deerflow.runtime.goal import write_initial_thread_checkpoint
from deerflow.runtime.runs.capture_io import CaptureIOOwner, CaptureIOUnsupported, capture_io_scope


@pytest.mark.asyncio
async def test_admission_change_rolls_back_wrapped_sql_seed_and_delete_purges_cache(tmp_path):
    config = {"configurable": {"thread_id": "owner", "checkpoint_ns": ""}}
    path = str(tmp_path / "saver.db")
    async with AsyncSqliteSaver.from_conn_string(path) as source, AsyncSqliteSaver.from_conn_string(path) as peer:
        await source.setup()
        await peer.setup()
        cache = AsyncMock()
        saver = OwnedCheckpointSaver(CachedHistorySaver(source, cache, key_prefix="project"), profile="async", loop=None)
        seen_staged = False

        async def revoked_during_write():
            nonlocal seen_staged
            async with source.conn.execute("SELECT 1 FROM checkpoints WHERE thread_id='owner'") as cursor:
                seen_staged = await cursor.fetchone() is not None
            if seen_staged:
                assert await peer.aget_tuple(config) is None
                raise RuntimeError("admission revoked")

        with pytest.raises(RuntimeError, match="admission revoked"):
            await write_initial_thread_checkpoint(saver, config, validate=revoked_during_write)
        assert seen_staged
        assert await peer.aget_tuple(config) is None
        await write_initial_thread_checkpoint(saver, config, validate=AsyncMock())
        assert await peer.aget_tuple(config) is not None
        await delete_thread_checkpoints(saver, "owner")
        assert await peer.aget_tuple(config) is None
        cache.adelete_thread.assert_awaited_once_with("project", "owner")


@pytest.mark.asyncio
async def test_captured_graph_cannot_open_gateway_sql_maintenance_transaction(tmp_path):
    config = {"configurable": {"thread_id": "owner", "checkpoint_ns": ""}}
    async with AsyncSqliteSaver.from_conn_string(str(tmp_path / "saver.db")) as source:
        saver = OwnedCheckpointSaver(source, profile="async", loop=None)
        await saver.aput(config, empty_checkpoint(), {}, {})
        owner = CaptureIOOwner()
        with capture_io_scope(owner):
            with pytest.raises(CaptureIOUnsupported):
                await delete_thread_checkpoints(saver, "owner")
        assert await saver.aget_tuple(config) is not None
