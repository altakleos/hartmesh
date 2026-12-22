import asyncio
import json
import re
from datetime import UTC, datetime
from enum import Enum
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from _router_auth_helpers import make_authed_test_app
from fastapi import HTTPException
from sqlalchemy import event, update
from support.subagent_batches import RetrySession, create_batch, fail_first_item, item_state
from support.subagent_batches import batch_repository as batch_repository

from app.gateway.app import create_app
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.routers import subagent_batches
from deerflow.config.database_config import DatabaseConfig
from deerflow.config.subagent_batches_config import SubagentBatchesConfig
from deerflow.config.subagent_runtime_config import SubagentRuntimeConfig
from deerflow.persistence.engine import close_engine, get_engine, get_session_factory, init_engine_from_config
from deerflow.persistence.subagent_batches import SubagentBatchRepository
from deerflow.persistence.subagent_batches.model import SubagentBatchItemRow
from deerflow.persistence.thread_meta import ThreadMetaRepository
from deerflow.subagents import batch_service


def _batch(**overrides):
    return {
        "id": "batch-1",
        "user_id": "user-1",
        "thread_id": "thread-1",
        "status": "running",
        "total_items": 2,
        "counts": {"running": 1, "pending": 1},
        **overrides,
    }


class Repository:
    def __init__(self) -> None:
        self.batch = _batch()
        self.items = [
            {"id": "item-1", "batch_id": "batch-1", "item_key": "one", "status": "succeeded", "result": "done"},
            {"id": "item-2", "batch_id": "batch-1", "item_key": "two", "status": "failed", "error": "bad"},
        ]
        self.include_result_calls = []
        self.limits = []

    async def get_batch(self, batch_id, *, user_id):
        if batch_id != self.batch["id"] or user_id != self.batch["user_id"]:
            return None
        return self.batch

    async def list_by_thread(self, thread_id, *, user_id, limit):
        assert (thread_id, user_id, limit) == ("thread-1", "user-1", 20)
        return [self.batch]

    async def list_items(self, batch_id, *, user_id, offset=0, limit=100, status=None, include_result=False, include_retry_token=False):
        assert batch_id == "batch-1" and user_id == "user-1"
        self.include_result_calls.append(include_result)
        self.limits.append(limit)
        values = self.items
        if status is not None:
            values = [item for item in values if item["status"] == status]
        return values[offset : offset + limit]


def _request(repo, *, available=True, service=None):
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                subagent_batch_repo=repo,
                subagent_batch_service=service,
                subagent_batches_available=available,
            )
        )
    )


def test_gateway_mounts_subagent_batch_routes() -> None:
    paths = {route.path for route in create_app().routes}
    assert "/api/threads/{thread_id}/subagent-batches" in paths
    assert "/api/threads/{thread_id}/subagent-batches/{batch_id}/items" in paths
    assert "/api/threads/{thread_id}/subagent-batches/{batch_id}/items/{position}" in paths
    assert "/api/threads/{thread_id}/subagent-batches/{batch_id}/results.jsonl" in paths


@pytest.mark.asyncio
async def test_list_and_detail_are_owner_scoped(monkeypatch) -> None:
    repo = Repository()
    request = _request(repo)
    monkeypatch.setattr(subagent_batches, "get_current_user", AsyncMock(return_value="user-1"))

    listed = await subagent_batches.list_batches.__wrapped__(thread_id="thread-1", request=request, limit=20)
    detail = await subagent_batches.get_batch.__wrapped__(thread_id="thread-1", batch_id="batch-1", request=request)

    assert listed == [repo.batch]
    assert detail == repo.batch

    with pytest.raises(HTTPException) as cross_thread:
        await subagent_batches.get_batch.__wrapped__(thread_id="thread-2", batch_id="batch-1", request=request)
    assert cross_thread.value.status_code == 404


@pytest.mark.asyncio
async def test_item_list_route_never_reads_full_results(monkeypatch, tmp_path) -> None:
    # The workspace polls this route every 2 s; only the JSONL export may pay
    # for full reports, evidence JSON and prompts.
    await init_engine_from_config(DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path)))
    try:
        repo = SubagentBatchRepository(get_session_factory())
        await repo.create_batch(
            batch_id="batch-1",
            user_id="user-1",
            thread_id="thread-1",
            run_id=None,
            tool_call_id=None,
            submission_key="submission-1",
            title="Research",
            subagent_type="general-purpose",
            items=[{"key": "one", "prompt": "private prompt"}],
            max_live_items=1,
            max_running_items=1,
            max_attempts=1,
            execution_spec={},
        )
        async with get_session_factory()() as session:
            await session.execute(update(SubagentBatchItemRow).where(SubagentBatchItemRow.batch_id == "batch-1").values(status="succeeded", result="full report", result_artifact={"knowledge_sources": {}}, result_preview="preview"))
            await session.commit()
        monkeypatch.setattr(subagent_batches, "get_current_user", AsyncMock(return_value="user-1"))
        statements = []
        sync_engine = get_engine().sync_engine
        listener = lambda *args, **kwargs: statements.append(args[2])  # noqa: E731
        event.listen(sync_engine, "before_cursor_execute", listener)
        try:
            items = await subagent_batches.list_batch_items.__wrapped__(thread_id="thread-1", batch_id="batch-1", request=_request(repo), offset=0, limit=100, status=None)
        finally:
            event.remove(sync_engine, "before_cursor_execute", listener)
    finally:
        await close_engine()

    assert [item["result_preview"] for item in items] == ["preview"]
    assert not {"prompt", "result", "result_artifact"} & items[0].keys()
    item_columns = set().union(*(re.findall(r"subagent_batch_items\.(\w+)", statement) for statement in statements if "FROM subagent_batch_items" in statement))
    assert "result_preview" in item_columns
    assert not {"prompt", "result", "result_artifact"} & item_columns


@pytest.mark.asyncio
async def test_selected_item_route_returns_service_projection_and_scopes_thread(monkeypatch) -> None:
    repo = Repository()
    service = AsyncMock()
    service.read_browser_batch_item.return_value = {
        "id": "item-1",
        "position": 0,
        "status": "succeeded",
        "report": "full report",
        "evidence": None,
    }
    monkeypatch.setattr(subagent_batches, "get_current_user", AsyncMock(return_value="user-1"))

    result = await subagent_batches.get_batch_item.__wrapped__(
        thread_id="thread-1",
        batch_id="batch-1",
        position=0,
        request=_request(repo, service=service),
    )

    assert result["report"] == "full report"
    service.read_browser_batch_item.assert_awaited_once_with(
        batch_id="batch-1",
        user_id="user-1",
        thread_id="thread-1",
        position=0,
    )

    service.read_browser_batch_item.return_value = None
    with pytest.raises(HTTPException) as missing:
        await subagent_batches.get_batch_item.__wrapped__(
            thread_id="thread-1",
            batch_id="batch-1",
            position=1,
            request=_request(repo, service=service),
        )
    assert missing.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(("continuation", "can_cancel"), [(None, False), ("pending", False), ("dispatched", False), ("dispatched", True)])
async def test_cancel_requires_running_worker_and_exact_owner(monkeypatch, continuation, can_cancel) -> None:
    from app.gateway.authz import AuthContext

    repo = Repository()
    repo.batch["continuation_status"] = continuation
    service = AsyncMock()
    service.cancel_batch.return_value = _batch(status="cancelled")
    monkeypatch.setattr(subagent_batches, "get_current_user", AsyncMock(return_value="user-1"))
    request = _request(repo, service=service)
    request.state = SimpleNamespace(auth_source="pat", auth=AuthContext(None, ["threads:write", *(["runs:cancel"] if can_cancel else [])]))
    if continuation and not can_cancel:
        with pytest.raises(HTTPException) as denied:
            await subagent_batches.cancel_batch.__wrapped__(thread_id="thread-1", batch_id="batch-1", request=request)
        assert denied.value.status_code == 403
        service.cancel_batch.assert_not_awaited()
        return

    result = await subagent_batches.cancel_batch.__wrapped__(
        thread_id="thread-1",
        batch_id="batch-1",
        request=request,
    )
    assert result["status"] == "cancelled"
    service.cancel_batch.assert_awaited_once_with(batch_id="batch-1", user_id="user-1")

    with pytest.raises(HTTPException) as unavailable:
        await subagent_batches.cancel_batch.__wrapped__(
            thread_id="thread-1",
            batch_id="batch-1",
            request=_request(repo, available=False, service=service),
        )
    assert unavailable.value.status_code == 503


@pytest.mark.asyncio
async def test_jsonl_export_streams_item_results(monkeypatch) -> None:
    repo = Repository()
    monkeypatch.setattr(subagent_batches, "get_current_user", AsyncMock(return_value="user-1"))

    response = await subagent_batches.export_batch_results.__wrapped__(
        thread_id="thread-1",
        batch_id="batch-1",
        request=_request(repo),
    )
    payload = b"".join([chunk async for chunk in response.body_iterator]).decode()
    rows = [json.loads(line) for line in payload.splitlines()]

    assert [row["id"] for row in rows] == ["item-1", "item-2"]
    assert rows[0]["result"] == "done"
    assert repo.include_result_calls and all(repo.include_result_calls)


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["user", "admin"])
async def test_a_person_reads_a_failed_items_error_by_fixed_words(monkeypatch, role) -> None:
    """A failed item keeps its subagent's error: an earlier release's failed call left the provider's words
    there, and any other error of a subagent leaves its own. A person reads the product's sentence as written."""
    from deerflow.models.call_failures import UNANSWERED

    words = "LLM request failed: Error code: 401 - Incorrect API key provided: sk-proj-****abcd."
    repo = Repository()
    repo.items[1]["error"] = words
    repo.items.append({"id": "item-3", "batch_id": "batch-1", "item_key": "three", "status": "failed", "error": UNANSWERED})
    service = SimpleNamespace(read_browser_batch_item=AsyncMock(return_value=dict(repo.items[1])))
    request = _request(repo, service=service)
    request.state = SimpleNamespace(auth_source=AUTH_SOURCE_SESSION, user=SimpleNamespace(system_role=role))
    monkeypatch.setattr(subagent_batches, "get_current_user", AsyncMock(return_value="user-1"))

    listed = await subagent_batches.list_batch_items.__wrapped__(thread_id="thread-1", batch_id="batch-1", request=request, offset=0, limit=100, status=None)
    one = await subagent_batches.get_batch_item.__wrapped__(thread_id="thread-1", batch_id="batch-1", position=1, request=request)
    response = await subagent_batches.export_batch_results.__wrapped__(thread_id="thread-1", batch_id="batch-1", request=request)
    exported = [json.loads(line) for line in b"".join([chunk async for chunk in response.body_iterator]).decode().splitlines()]

    expected = [None, words, UNANSWERED] if role == "admin" else [None, "Task failed.", UNANSWERED]
    assert [item.get("error") for item in listed] == expected
    assert [item.get("error") for item in exported] == expected
    assert one["error"] == expected[1]
    assert repo.items[1]["error"] == words


@pytest.mark.asyncio
async def test_jsonl_export_reads_full_results_in_small_pages(monkeypatch) -> None:
    # A full row can hold max_result_chars of report plus as much evidence
    # JSON, up to 2M characters at the config ceiling; 500-row pages
    # materialized hundreds of MB per request before the first line streamed.
    repo = Repository()
    repo.items = [{"id": f"item-{index}", "batch_id": "batch-1", "status": "succeeded", "result": str(index)} for index in range(25)]
    monkeypatch.setattr(subagent_batches, "get_current_user", AsyncMock(return_value="user-1"))

    response = await subagent_batches.export_batch_results.__wrapped__(
        thread_id="thread-1",
        batch_id="batch-1",
        request=_request(repo),
    )
    payload = b"".join([chunk async for chunk in response.body_iterator]).decode()

    assert [json.loads(line)["id"] for line in payload.splitlines()] == [f"item-{index}" for index in range(25)]
    assert max(repo.limits) <= 10
    assert len(repo.limits) > 2


@pytest.mark.asyncio
@pytest.mark.parametrize("route,extra", [(subagent_batches.pause_batch, {}), (subagent_batches.resume_batch, {}), (subagent_batches.cancel_batch, {}), (subagent_batches.retry_batch_item, {"item_id": "item-1"})])
async def test_read_only_scope_refuses_writes_after_checking_ownership(monkeypatch, route, extra):
    repo = Repository()
    repo.batch["read_only"] = True
    request = _request(repo)
    monkeypatch.setattr(subagent_batches, "get_current_user", AsyncMock(return_value="user-1"))
    for thread_id, expected in (("thread-1", 409), ("other", 404)):
        with pytest.raises(HTTPException) as error:
            await route.__wrapped__(thread_id=thread_id, batch_id="batch-1", request=request, **extra)
        assert error.value.status_code == expected


@pytest.mark.asyncio
async def test_bound_row_only_accepts_its_advertised_cancel(monkeypatch):
    repo = Repository()
    repo.batch.update(read_only=True, follow_up={"state": "working"}, controls=["cancel"], continuation_status="dispatched")
    service = SimpleNamespace(cancel_batch=AsyncMock(return_value=_batch(status="cancelled")))
    request = _request(repo, service=service)
    monkeypatch.setattr(subagent_batches, "get_current_user", AsyncMock(return_value="user-1"))
    seen = []
    monkeypatch.setattr(subagent_batches, "require_cancel_permission_if", lambda req, required: seen.append(required))
    result = await subagent_batches.cancel_batch.__wrapped__(thread_id="thread-1", batch_id="batch-1", request=request)
    assert result["status"] == "cancelled" and seen == [True]
    for route, extra in [(subagent_batches.pause_batch, {}), (subagent_batches.resume_batch, {}), (subagent_batches.retry_batch_item, {"item_id": "item-1"})]:
        with pytest.raises(HTTPException) as denied:
            await route.__wrapped__(thread_id="thread-1", batch_id="batch-1", request=request, **extra)
        assert denied.value.status_code == 409
    repo.batch["controls"] = []
    with pytest.raises(HTTPException) as stopped:
        await subagent_batches.cancel_batch.__wrapped__(thread_id="thread-1", batch_id="batch-1", request=request)
    assert stopped.value.status_code == 409
    service.cancel_batch.assert_awaited_once()


class _RetryStatus(Enum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_terminal(self):
        return self is not _RetryStatus.RUNNING


@pytest_asyncio.fixture
async def retry_api(batch_repository, tmp_path, monkeypatch):
    repo = batch_repository
    user = SimpleNamespace(id="user-1", system_role="user")
    app = make_authed_test_app(user_factory=lambda: user, bind_current_user=True)
    app.include_router(subagent_batches.router)

    @app.middleware("http")
    async def session_source(request, call_next):
        request.state.auth_source = AUTH_SOURCE_SESSION
        return await call_next(request)

    state = SimpleNamespace(app=app, repo=repo, results={}, starts=0, output=tmp_path / "executions.txt")

    class Executor:
        def __init__(self, **kwargs):
            pass

        def execute_async(self, prompt, task_id=None):
            state.starts += 1
            # One append per launch exposes an unintended extra execution.
            with state.output.open("a", encoding="utf-8") as stream:
                stream.write("fixed-work\n")
            execution_id = f"{task_id}:{state.starts}"
            state.results[execution_id] = SimpleNamespace(status=_RetryStatus.RUNNING, result="fixed report", error=None, stop_reason=None, token_usage_records=[], bash_executions=[])
            return execution_id

    def cancel(execution_id):
        state.results[execution_id].status = _RetryStatus.CANCELLED

    monkeypatch.setattr(batch_service, "SubagentExecutor", Executor)
    monkeypatch.setattr(batch_service, "SubagentStatus", _RetryStatus)
    monkeypatch.setattr(batch_service, "get_background_task_result", state.results.get)
    monkeypatch.setattr(batch_service, "cleanup_background_task", lambda _: None)
    monkeypatch.setattr(batch_service, "request_cancel_background_task", cancel)
    monkeypatch.setattr(batch_service, "resolve_subagent_model_name", lambda *args, **kwargs: "fixed-model")
    monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **kwargs: [])
    state.service = batch_service.SubagentBatchService(
        repository=repo,
        config=SubagentBatchesConfig(lease_seconds=30, poll_interval_seconds=0.1),
        runtime_config=SubagentRuntimeConfig(),
        app_config=SimpleNamespace(),
    )
    app.state.subagent_batch_repo = repo
    app.state.subagent_batch_service = state.service
    app.state.subagent_batches_available = True
    app.state.thread_store = ThreadMetaRepository(repo._sf)
    try:
        await app.state.thread_store.create("thread-1", user_id="user-1")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            state.client = client
            yield state
    finally:
        await state.service.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_repository", ["sqlite"], indirect=True)
async def test_stale_retry_returns_conflict_and_only_fresh_retry_launches_again(retry_api, monkeypatch):
    api = retry_api
    await create_batch(api.repo, count=1, max_attempts=1)
    item = await fail_first_item(api.repo, datetime.now(UTC))
    url = f"/api/threads/thread-1/subagent-batches/batch-1/items/{item['id']}/retry"
    (old_failure,) = (await api.client.get("/api/threads/thread-1/subagent-batches/batch-1/items")).json()
    before = {}

    async def execute(*, succeeded):
        await api.service.run_once(now=datetime.now(UTC))
        async with asyncio.timeout(10):
            while (await item_state(api.repo._sf, item["id"]))["status"] != "running":
                await asyncio.sleep(0)
        for execution_id in api.service._execution_ids.values():
            result = api.results[execution_id]
            result.status = _RetryStatus.COMPLETED if succeeded else _RetryStatus.FAILED
            result.error = None if succeeded else "new execution failure"
        await asyncio.wait_for(asyncio.gather(*list(api.service._executions.values())), 10)

    async def advance_winner():
        monkeypatch.setattr(api.app.state, "subagent_batch_repo", api.repo)
        assert (await api.client.post(url)).status_code == 200
        await execute(succeeded=False)
        before.update(await item_state(api.repo._sf, item["id"]))
        assert before["status"] == "failed" and before["error"] == "new execution failure"

    stale = SubagentBatchRepository(lambda: RetrySession(api.repo._sf(), after_read=advance_winner))
    monkeypatch.setattr(api.app.state, "subagent_batch_repo", stale)
    response = await api.client.post(url)
    assert response.status_code == 409
    assert response.json()["detail"] == "Only failed items of a batch that is not cancelled can be retried. An interrupted item also needs its retry token and a confirmation"
    # A later request can also come from a tab that still shows the first failure.
    assert (await api.client.post(url, json={"retry_token": old_failure["retry_token"]})).status_code == 409
    assert await item_state(api.repo._sf, item["id"]) == before
    assert api.starts == 1
    assert api.output.read_text(encoding="utf-8") == "fixed-work\n"

    next_retry = await api.client.post(url)
    assert next_retry.status_code == 200
    assert "retry_generation" not in next_retry.json()
    await execute(succeeded=True)
    assert api.starts == 2
    assert api.output.read_text(encoding="utf-8") == "fixed-work\n" * 2
    exported = await api.client.get("/api/threads/thread-1/subagent-batches/batch-1/results.jsonl")
    assert exported.status_code == 200
    assert "retry_generation" not in exported.text
    assert [(row["status"], row["result"]) for row in map(json.loads, exported.text.splitlines())] == [("succeeded", "fixed report")]


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [False, True])
async def test_retry_from_an_older_tab_cannot_repeat_interrupted_work(retry_api, legacy):
    api = retry_api
    await create_batch(api.repo, count=1, max_attempts=1)
    item = await fail_first_item(api.repo, datetime.now(UTC))
    base = "/api/threads/thread-1/subagent-batches/batch-1"
    url = f"{base}/items/{item['id']}/retry"
    (older,) = (await api.client.get(f"{base}/items")).json()

    # Another tab retries the same item. Its new attempt reaches the stream guard.
    assert (await api.client.post(url, json={"retry_token": older["retry_token"]})).status_code == 200
    (running,) = await api.repo.claim_items(now=datetime.now(UTC), lease_owner="second", lease_seconds=60, limit=1)
    assert await api.repo.finalize_item(
        running["id"],
        lease_owner="second",
        succeeded=False,
        result=None,
        result_preview=None,
        result_truncated=False,
        error="Timed out",
        stop_reason="model_stream_interrupted",
        token_usage={"total_tokens": 7},
        model_name="model-a",
        completed_at=datetime.now(UTC),
    )
    before = await item_state(api.repo._sf, item["id"])
    stale = {"retry_token": older["retry_token"], "confirm_interruption": False}
    response = await api.client.post(url, **({} if legacy else {"json": stale}))
    assert response.status_code == 409
    if not legacy:
        assert response.json()["detail"]["code"] == "batch_item_retry_conflict"
    (current,) = (await api.client.get(f"{base}/items")).json()
    assert current["stop_reason"] == "model_stream_interrupted"
    assert current["retry_token"] != older["retry_token"]
    assert (await api.client.get(f"{base}/items/0")).json()["retry_token"] == current["retry_token"]
    assert "retry_generation" not in current
    assert "retry_token" not in (await api.client.get(f"{base}/results.jsonl")).text
    confirmed = {"retry_token": current["retry_token"], "confirm_interruption": True}
    assert (await api.client.post(url, json={**stale, "confirm_interruption": True})).status_code == 409
    assert (await api.client.post(url, json={"retry_token": current["retry_token"]})).status_code == 409
    assert (await api.client.post(url, json={**confirmed, "confirm_interruption": "yes"})).status_code == 422
    assert await item_state(api.repo._sf, item["id"]) == before
    assert not await api.repo.claim_items(now=datetime.now(UTC), lease_owner="unexpected", lease_seconds=60, limit=1)

    assert (await api.client.post(url, json=confirmed)).status_code == 200
    assert (await api.client.post(url, json=confirmed)).status_code == 409
    (next_item,) = await api.repo.claim_items(now=datetime.now(UTC), lease_owner="confirmed", lease_seconds=60, limit=1)
    assert next_item["id"] == item["id"]
    assert next_item["stop_reason"] is None
    assert next_item["token_usage"]["total_tokens"] == 7
