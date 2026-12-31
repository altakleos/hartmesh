"""An MCP task keeps its own owner even when the conversation has none."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import event, false
from test_mcp_task_postgres import POSTGRES_URL
from test_mcp_task_postgres import postgres_repositories as postgres_repositories
from test_mcp_task_repository import _create_working_task, _make_repo

from deerflow.access import conversations
from deerflow.persistence.engine import close_engine, get_engine
from deerflow.persistence.mcp_tasks import McpTaskThreadMismatchError
from deerflow.persistence.thread_meta.model import ThreadMetaRow


async def _check_owners(repo):
    now = datetime.now(UTC)
    async with repo._sf.begin() as session:
        session.add(ThreadMetaRow(thread_id="thread-1", user_id=None, incarnation=None, updated_at=now))
    await _create_working_task(repo, task_id="a", user_id="one", now=now)
    await _create_working_task(repo, task_id="b", user_id="two", now=now)
    scope = dict(user_id="one", thread_id="thread-1", thread_incarnation=None)
    assert [row["id"] for row in await repo.list_by_thread(**scope, limit=1)] == ["a"]
    assert (await repo.get("a", **scope))["user_id"] == "one"
    assert await repo.get("b", **scope) is None
    assert await repo.request_cancel("b", **scope, requested_at=now) is None
    async with repo._sf.begin() as session:
        thread = await session.get(ThreadMetaRow, "thread-1")
        assert thread.updated_at.replace(tzinfo=UTC) == now
        thread.user_id = "two"
    assert await repo.list_by_thread(**scope) == []
    assert await repo.get("a", **scope) is None
    assert await repo.request_cancel("a", **scope, requested_at=now) is None
    with pytest.raises(McpTaskThreadMismatchError):
        await _create_working_task(repo, task_id="c", user_id="one", now=now)
    assert await repo.list_active_by_user("one") == ["a"]
    assert await repo.request_cancel_for_owner("one", ["a", "b"], requested_at=now) == 1
    scope["user_id"] = "two"
    assert (await repo.get("b", **scope))["cancel_requested_at"] is None
    assert (await repo.request_cancel("b", **scope, requested_at=now))["cancel_requested_at"]


@pytest.mark.asyncio
@pytest.mark.skipif(not POSTGRES_URL, reason="requires TEST_POSTGRES_URI")
async def test_postgres_background_task_access(postgres_repositories):
    await _check_owners(postgres_repositories[1])


@pytest.mark.asyncio
async def test_sqlite_background_task_access_and_bound_lock(tmp_path):
    repo = await _make_repo(tmp_path)
    locks = []

    def capture(_connection, _cursor, sql, parameters, _context, _many):
        if sql.strip().startswith("UPDATE threads_meta\n"):
            locks.append((" ".join(sql.split()), parameters))

    engine = get_engine().sync_engine
    event.listen(engine, "before_cursor_execute", capture)
    try:
        await _check_owners(repo)
        statement = "UPDATE threads_meta SET incarnation = incarnation WHERE thread_id = ? AND incarnation IS ? AND (user_id = ? OR user_id IS NULL)"
        assert locks == [(statement, ("thread-1", None, owner)) for owner in ("one", "two", "one", "one", "one", "two")]
    finally:
        event.remove(engine, "before_cursor_execute", capture)
        await close_engine()


@pytest.mark.asyncio
async def test_task_owner_filter_is_used_before_reading_or_cancelling(tmp_path, monkeypatch):
    repo = await _make_repo(tmp_path)
    now = datetime.now(UTC)
    try:
        await _create_working_task(repo, task_id="a", user_id="one", now=now)
        scope = dict(user_id="one", thread_id="thread-1", thread_incarnation=None)
        monkeypatch.setattr(conversations, "owned_by", lambda row, user_id: false())
        assert await repo.get("a", **scope) is None
        assert await repo.list_by_thread(**scope) == []
        assert await repo.request_cancel("a", **scope, requested_at=now) is None
        assert await repo.list_active_by_user("one") == []
        assert await repo.request_cancel_for_owner("one", ["a"], requested_at=now) == 0
    finally:
        await close_engine()
