"""Discovery needs host evidence of creation, and the same readers as task detail."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from test_agent_conversations import conversations
from test_agent_instances import instances as instances
from test_agent_work_records import delegate
from test_agent_work_records import work as work

from app.gateway import discover_tasks as search
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.routers import agent_instances
from app.gateway.services import _ensure_thread_metadata_locked
from deerflow.persistence.agent_instances.model import AgentConversationRow as Binding
from deerflow.persistence.agent_instances.work import AgentWorkRow as Work
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow as Run
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow as Schedule
from deerflow.persistence.scheduled_tasks.sql import ScheduledTaskRepository
from deerflow.persistence.thread_meta.model import ThreadMetaRow as Chat
from deerflow.runtime.user_context import reset_current_user, set_current_user

pytestmark = pytest.mark.asyncio
start = datetime(2025, 1, 10, tzinfo=UTC)


async def context(instances, monkeypatch):
    agents, _, threads, sf = await conversations(instances)
    state = NS(agent_instances=agents, thread_store=threads, scheduled_task_repo=ScheduledTaskRepository(sf))
    user = NS(id="alice")
    request = NS(app=NS(state=state), state=NS(auth_source=AUTH_SOURCE_SESSION, auth=NS(has_permission=lambda *args: True, require_user=lambda: user)))
    monkeypatch.setattr(agent_instances, "get_agents_api_config", lambda: NS(enabled=True))

    async def actor(request):
        return ALICE

    monkeypatch.setattr(agent_instances, "_actor", actor)
    return request, sf


def schedule(key):
    return Schedule(id=key, user_id="alice", title="Friday", prompt="report", schedule_type="once", timezone="UTC", created_at=start)


async def test_activity_and_only_actually_created_threads(work, instances, monkeypatch):
    request, sf = await context(instances, monkeypatch)
    state = request.app.state
    async with sf.begin() as s:
        s.add_all([schedule("first"), schedule("never"), Chat(thread_id="old", user_id="alice", created_at=start - timedelta(days=30))])
        for seq, thread in enumerate(["old", "fresh"], 1):
            s.add(Run(id=thread, task_id="first", occurrence_seq=seq, thread_id=thread, scheduled_for=start, trigger="manual", status="success", finished_at=start + timedelta(days=4 - seq)))
    token = set_current_user(NS(id="alice"))
    try:
        for thread in ("old", "fresh"):
            record = NS(thread_id=thread, metadata={"scheduled_context_mode": "fresh_thread_per_run"}, assistant_id=None, kwargs={})
            ctx = NS(thread_store=state.thread_store, scheduled_task_runtime={"task_id": "first", "occurrence_id": thread, "user_id": "alice"})
            shown = await _ensure_thread_metadata_locked(ctx, record, owner_user_id="alice", require_existing_thread=False)
            assert "created_for_schedule" not in shown
    finally:
        reset_current_user(token)
    assert await search.current(request, "") is None
    assert await search.parent(request, "old") is None
    first = await search.parent(request, "fresh")
    assert first.at == start + timedelta(days=3)
    assert [id async for id in first.discussions()] == ["fresh"]
    assert not first.completed_once
    async with sf.begin() as s:
        (await s.get(Schedule, "first")).status = "completed"
        (await s.get(Schedule, "never")).lease_owner = "server"
    assert (await search.current(request, first.key)).completed_once
    for state_name, result, pending in (("failed", "failed", False), ("cancelled", "interrupted", False), ("completed", "running", False), ("completed", "success", True)):
        async with sf.begin() as s:
            task = await s.get(Schedule, "first")
            task.status = state_name
            task.next_run_at = datetime.now(UTC) + timedelta(days=1) if pending else None
            (await s.get(Run, "fresh")).status = result
        assert not (await search.current(request, first.key)).completed_once
    assert (await search.current(request, "schedule:never")).at == start
    await state.scheduled_task_repo.update("never", user_id="alice", updates={"prompt": "Edited"}, written_in="old")
    async with sf() as s:
        task = await s.get(Schedule, "never")
        assert task.prompt_changed_at.replace(tzinfo=UTC) == start - timedelta(days=30)
    assert (await search.current(request, "schedule:never")).at > first.at
    async with sf.begin() as s:
        await s.delete(await s.get(Schedule, "first"))
    assert await search.parent(request, "fresh") is None


async def test_shared_assignments(work, instances, monkeypatch):
    request, sf = await context(instances, monkeypatch)
    service, instance, _ = work
    closed = await delegate(service, instance, actor=BOB, open_to_everyone=False)
    opened = await delegate(service, instance, actor=BOB)
    async with sf.begin() as s:
        for row in (closed, opened):
            s.add(Chat(thread_id=row["id"], user_id="bob"))
            s.add(Binding(thread_id=row["id"], instance_id=instance.id, kind="assignment", requester_id="bob", work_id=row["id"], creation_id=operation()))
    assert await search.parent(request, closed["id"]) is None
    hits = [task async for task in search.tasks(request, 1)]
    assert [task.public()["id"] for task in hits] == [opened["id"]]
    assert (await search.parent(request, opened["id"])).key == hits[0].key
    assert [id async for id in hits[0].discussions()] == [opened["id"]]
    for status, done in [("submitted", False), ("completed", True)]:
        async with sf.begin() as s:
            row = await s.get(Work, opened["id"])
            row.status = status
            row.outcome_id = operation()
            row.outcome_assignment_revision = row.assignment_revision
            row.outcome = {"statement": "ready"}
            row.review_state = "accepted" if done else "pending"
            row.review = {} if done else None
        assert (await search.current(request, hits[0].key)).completed_once is done

    # The same work produced by a scheduled task has one readable parent.
    from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow as Details
    from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow as Piece

    async with sf.begin() as s:
        scheduled = schedule("timed")
        scheduled.context_mode = "agent_work"
        scheduled.status = "completed"
        s.add(scheduled)
        await s.flush()
        s.add(Details(task_id="timed", instance_id=instance.id, given_at=start, results_from=start, own_name=True, done_when="Delivered", open_to_everyone=True))
        s.add(Run(id="occurrence", task_id="timed", thread_id=opened["id"], scheduled_for=start, trigger="scheduled", status="success", finished_at=start))
        await s.flush()
        s.add(Piece(task_id="timed", occurrence_id="occurrence", work_id=opened["id"], repeats=False, due_at=start))
    folded = [task async for task in search.tasks(request, 1)]
    assert [task.key for task in folded] == ["schedule:timed"] and folded[0].completed_once
    assert "Delivered" in folded[0].words
    assert (await search.parent(request, opened["id"])).key == folded[0].key
    assert [id async for id in folded[0].discussions()] == [opened["id"]]
    async with sf.begin() as s:
        (await s.get(Schedule, "timed")).schedule_type = "cron"
    assert not (await search.current(request, folded[0].key)).completed_once
    async with sf.begin() as s:
        (await s.get(Schedule, "timed")).schedule_type = "once"
        row = await s.get(Work, opened["id"])
        row.status, row.review_state, row.review = "submitted", "pending", None
    assert not (await search.current(request, folded[0].key)).completed_once
    async with sf.begin() as s:
        row = await s.get(Work, opened["id"])
        row.status, row.review_state, row.review = "completed", "accepted", {}
        (await s.get(Piece, "occurrence")).repeats = True
    assert not (await search.current(request, folded[0].key)).completed_once
    request.state.auth.has_permission = lambda resource, action: resource != "agents"
    assert [task async for task in search.tasks(request, 1)] == []
    assert await search.parent(request, opened["id"]) is None


async def test_schema_preserves_existing_activity_and_children():
    from importlib import import_module

    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import create_engine

    revision = import_module("deerflow.persistence.migrations.versions.0110_task_search")
    with create_engine("sqlite://").begin() as db, Operations.context(MigrationContext.configure(db)):
        for statement in (
            "PRAGMA foreign_keys=ON",
            "CREATE TABLE alembic_version(version_num TEXT)",
            "CREATE TABLE threads_meta(thread_id TEXT PRIMARY KEY)",
            "CREATE TABLE scheduled_tasks(id TEXT PRIMARY KEY)",
            "INSERT INTO threads_meta VALUES ('old')",
            "INSERT INTO scheduled_tasks VALUES ('before')",
            "CREATE TABLE details(task TEXT REFERENCES scheduled_tasks(id) ON DELETE CASCADE)",
            "INSERT INTO details VALUES ('before')",
        ):
            db.exec_driver_sql(statement)
        revision.upgrade()
        revision.upgrade()
        assert db.exec_driver_sql("SELECT created_for_schedule FROM threads_meta").scalar_one() is None
        assert db.exec_driver_sql("SELECT instructions_edited_at FROM scheduled_tasks").scalar_one() is None
        revision.downgrade()
        assert db.exec_driver_sql("SELECT task FROM details").scalar_one() == "before"
