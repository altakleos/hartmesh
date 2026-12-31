"""Project evidence and personal thread filters have distinct scopes."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.gateway import project_rules
from deerflow.persistence.thread_meta.sql import ThreadMetaRepository
from deerflow.persistence.thread_meta.terminal import terminal_roots


@pytest.mark.parametrize("sqlite", [True, False])
@pytest.mark.parametrize("pending", [True, False])
def test_terminal_root_query_scopes_threads(sqlite, pending):
    query = terminal_roots(sqlite=sqlite, include_pending=pending)
    assert "WHERE t.user_id = :owner" in query
    assert ("LEFT JOIN checkpoints" in query) is pending


def test_personal_marks_join_includes_former_participants():
    repo = ThreadMetaRepository(None, instance_authority=SimpleNamespace(instances=object()))
    join = repo.own_marks("reader").on.compile()
    assert "agent_conversation_participants.user_id =" in str(join)
    assert "reader" in join.params.values()
    assert "left_at" not in str(join)


@pytest.mark.asyncio
@pytest.mark.parametrize("owner, sender, visible", [("reader", None, True), ("reader", "reader", True), ("reader", "other", False), ("other", "reader", False), (None, None, False)])
async def test_rule_source_requires_thread_ownership_and_checks_any_sender_stamp(monkeypatch, owner, sender, visible):
    row = {"user_id": owner, "metadata": {project_rules.THREAD_PROJECT_METADATA_KEY: "project"}, "incarnation": "v1"}
    store = SimpleNamespace(get=AsyncMock(return_value=row))
    monkeypatch.setattr(project_rules, "get_thread_store", lambda _: store)
    monkeypatch.setattr(project_rules, "get_run_event_store", lambda _: object())
    monkeypatch.setattr(project_rules, "get_run_manager", lambda _: object())
    metadata = {project_rules.SENDER_ID_KEY: sender} if sender is not None else {}
    body = {"type": "human", "content": "Use euros", "id": "message", "additional_kwargs": metadata}
    messages = AsyncMock(return_value=([{"content": body}], False))
    monkeypatch.setattr(project_rules, "read_visible_message_page", messages)
    sources = project_rules.ProjectRuleSources(object(), "project", "reader")
    assert await sources.message("chat", 2) == ("Use euros" if visible else None)
    assert messages.await_count == int(owner == "reader")
