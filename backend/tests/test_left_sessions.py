"""Each Gateway ends the browsers and tool sessions it still holds for conversations that are gone."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.gateway import left_sessions
from deerflow.community.browser_automation.session import BrowserSessionManager
from deerflow.mcp.session_pool import MCPSessionPool
from deerflow.mcp_scope import mcp_session_scope_key
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow


@pytest_asyncio.fixture
async def sf(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'chats.db'}")
    async with engine.begin() as connection:
        for table in (ThreadMetaRow, RunRow):
            await connection.run_sync(table.__table__.create)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.mark.asyncio
async def test_only_those_of_conversations_that_are_gone_are_ended(sf, monkeypatch):
    async with sf() as session, session.begin():
        session.add(ThreadMetaRow(thread_id="there", user_id="ann"))
        # A conversation that is only a run, as a call without a chat makes it.
        session.add(RunRow(run_id="r", thread_id="only-a-run", user_id="ann", status="success"))
    held = ["there", "only-a-run", "gone", "default"]
    browsers = SimpleNamespace(idle_threads=lambda: set(held), close_session=AsyncMock())
    tools = SimpleNamespace(idle_threads=lambda: {*held, "gone-too"}, close_thread_scope=AsyncMock())
    monkeypatch.setattr(left_sessions, "_holders", lambda: (browsers, tools))
    assert await left_sessions.end_left_sessions(sf) == 2
    browsers.close_session.assert_awaited_once_with("gone")
    assert sorted(call.kwargs["thread_id"] for call in tools.close_thread_scope.await_args_list) == ["gone", "gone-too"]


@pytest.mark.asyncio
async def test_one_that_does_not_end_does_not_keep_the_others(sf, monkeypatch):
    browsers = SimpleNamespace(idle_threads=lambda: {"a", "b"}, close_session=AsyncMock(side_effect=[OSError("stuck"), True]))
    tools = SimpleNamespace(idle_threads=lambda: {"c"}, close_thread_scope=AsyncMock())
    monkeypatch.setattr(left_sessions, "_holders", lambda: (browsers, tools))
    assert await left_sessions.end_left_sessions(sf) == 2
    assert browsers.close_session.await_count == 2


@pytest.mark.asyncio
async def test_the_pass_is_repeated_and_survives_a_failure(monkeypatch):
    passes, enough = [], asyncio.Event()

    async def once(_sf):
        passes.append(1)
        if len(passes) == 1:
            raise OSError("The database is away")
        enough.set()
        return 0

    monkeypatch.setattr(left_sessions, "end_left_sessions", once)
    task = asyncio.create_task(left_sessions.keep_ending(object(), every=0.001))
    await asyncio.wait_for(enough.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_a_browser_somebody_uses_is_not_among_the_idle_ones():
    manager = BrowserSessionManager()
    for thread_id, uses in (("idle", 0), ("used", 1)):
        manager._sessions[thread_id] = MagicMock(active_refs=uses)
        manager._last_used[thread_id] = time.monotonic()
    assert manager.idle_threads() == {"idle"}


def test_a_tool_session_with_a_call_or_one_that_is_starting_is_not_among_the_idle_ones():
    pool, loop = MCPSessionPool(), object()
    for number, (user, thread, incarnation, calls) in enumerate([("ann", "idle", None, 0), ("agent:s", "idle-too", "i-1", 0), ("ann", "used", "i-1", 1), ("ben", "half", None, 0), ("ann", "half", None, 1)]):
        owner = f"owner-{number}"
        pool._entries[("files", mcp_session_scope_key(user_id=user, thread_id=thread, thread_incarnation=incarnation), loop, "deployment")] = (None, loop, owner, None)
        if calls:
            pool._active_calls[owner] = calls
    pool._inflight[("files", "ann:starting", loop, "deployment")] = (loop, None, None, None)
    assert pool.idle_threads() == {"idle", "idle-too"}
