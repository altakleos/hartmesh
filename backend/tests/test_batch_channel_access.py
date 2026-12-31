"""Conversation jobs and channel runs keep their own requester checks."""

from types import SimpleNamespace

import pytest
from sqlalchemy import false
from support.subagent_batches import batch_repository as batch_repository
from support.subagent_batches import create_batch

from deerflow.access import conversations


@pytest.mark.asyncio
async def test_batch_owner_check_on_each_read_and_control(batch_repository, monkeypatch):
    repo = batch_repository
    await create_batch(repo)
    assert await repo.get_batch("batch-1", user_id="other") is None
    assert await repo.list_items("batch-1", user_id="other", include_result=True) is None
    assert len(await repo.list_by_thread("thread-1", user_id="user-1", limit=1)) == 1
    with monkeypatch.context() as patch:
        patch.setattr(conversations, "owned_by", lambda *_: false())
        assert not await repo.list_by_thread("thread-1", user_id="user-1", limit=1)
        assert not await repo.has_submission(user_id="user-1", thread_id="thread-1", submission_key="run-1:call-1")
        patch.setattr(conversations, "owned_by", lambda *_: False)
        assert await repo.get_batch("batch-1", user_id="user-1") is None
        assert await repo.list_items("batch-1", user_id="user-1", include_result=True) is None
        assert await repo.pause_batch("batch-1", user_id="user-1") is None
    assert (await repo.get_batch("batch-1", user_id="user-1"))["status"] == "queued"


def test_channel_stamps_are_optional_on_run_rows_and_required_on_output():
    from deerflow.access import channel_execution

    scope = SimpleNamespace(thread_id="thread", owner_user_id="owner", publication_id="publication", assistant_id="lead", agent_name=None)
    assert channel_execution.run_stamps({}, scope)
    assert channel_execution.run_stamps({"user_id": "owner"}, scope)
    assert not channel_execution.run_stamps({"user_id": "owner", "owner_user_id": "other"}, scope)
    assert not channel_execution.run_stamps({"user_id": None}, scope)
    output = SimpleNamespace(thread_id="thread", owner_user_id="owner", run_id="run")
    assert channel_execution.output_for(output, scope, "run")
    assert not channel_execution.output_for(output, scope, "other")
    output.owner_user_id = None
    assert not channel_execution.output_for(output, scope, "run")
