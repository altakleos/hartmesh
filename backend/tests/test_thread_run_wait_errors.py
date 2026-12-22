"""Failed waits must expose the current error instead of historical answers."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from _router_auth_helpers import make_authed_test_app
from langgraph_sdk.client import LangGraphClient
from support.run_start import reporting_reuse

from app.gateway import services
from app.gateway.auth.models import User
from app.gateway.routers import thread_runs
from deerflow.models.call_failures import UNANSWERED
from deerflow.runtime import DisconnectMode, RunManager, RunRecord, RunStatus
from deerflow.runtime.stream_bridge.memory import MemoryStreamBridge


@pytest_asyncio.fixture
async def wait_client(monkeypatch, request):
    role = getattr(request, "param", "admin")
    bridge = MemoryStreamBridge()
    manager = RunManager()
    record = await manager.create("thread-1", on_disconnect=DisconnectMode.continue_)
    record.final_checkpoint_id = "own-checkpoint"
    await manager.set_status(record.run_id, RunStatus.success)
    snapshot = SimpleNamespace(
        config={"configurable": {"thread_id": "thread-1", "checkpoint_ns": "", "checkpoint_id": "own-checkpoint"}},
        metadata={"step": 1},
        values={"messages": [{"type": "ai", "content": "Historical answer."}]},
    )
    accessor = SimpleNamespace(aget=AsyncMock(return_value=snapshot))

    async def start_run(*args, **kwargs):
        # Keep a local task so the real wait helper consumes the bridge's END.
        record.task = asyncio.create_task(asyncio.sleep(0))
        await bridge.publish_end(record.run_id)
        return record

    monkeypatch.setattr(thread_runs, "start_run", start_run)

    monkeypatch.setattr(thread_runs, "start_run_reporting_reuse", reporting_reuse(start_run))
    builder = AsyncMock(return_value=(accessor, deepcopy(snapshot.config)))
    monkeypatch.setattr(services, "abuild_checkpoint_state_accessor", builder)
    app = make_authed_test_app(user_factory=lambda: User(email=f"{role}@example.com", password_hash="x", system_role=role, id=uuid4()))
    app.include_router(thread_runs.router)
    app.state.stream_bridge = bridge
    app.state.run_manager = manager

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api") as http:
        yield SimpleNamespace(client=LangGraphClient(http), http=http, record=record, snapshot=snapshot, accessor=accessor, builder=builder, bridge=bridge, role=role)
    if record.task is not None:
        await record.task


@pytest.mark.asyncio
@pytest.mark.parametrize("reused", [False, True], ids=["created", "reused"])
@pytest.mark.parametrize("has_checkpoint", [False, True], ids=["no-checkpoint", "old-checkpoint"])
async def test_failed_wait_raises_through_real_sdk_without_reading_thread_head(wait_client, reused, has_checkpoint):
    state = wait_client
    state.record.status = RunStatus.error
    state.record.error = "Current model initialization failed."
    state.record.idempotency_reused = reused
    if not has_checkpoint:
        state.snapshot.config = {}

    response = await state.client.runs.wait("thread-1", "lead_agent", input={"messages": []}, raise_error=False)
    assert "messages" not in response
    assert response["status"] == "error"
    assert response["error"] == state.record.error
    assert response["__error__"]["message"] == state.record.error

    # The stock SDK raises only for its __error__ envelope, not flat
    # status/error responses. Drive it through the actual FastAPI wait route.
    with pytest.raises(Exception, match="Current model initialization failed"):
        await state.client.runs.wait("thread-1", "lead_agent", input={"messages": []})
    state.accessor.aget.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("wait_client", ["user"], indirect=True)
@pytest.mark.parametrize("reused", [False, True], ids=["created", "reused"])
async def test_a_person_waiting_reads_a_product_sentence_and_no_other_error(wait_client, reused):
    """An earlier release kept a failed call's own text in the run's error; the code around a run still can."""
    state = wait_client
    state.record.status = RunStatus.error
    state.record.idempotency_reused = reused
    state.record.error = "LLM request failed: Error code: 401 - Incorrect API key provided: sk-proj-****abcd."

    response = await state.client.runs.wait("thread-1", "lead_agent", input={"messages": []}, raise_error=False)
    assert response["error"] is None and response["__error__"] == {"error": "RunError", "message": "Run failed."}
    with pytest.raises(Exception, match=r"^RunError: Run failed\.$"):
        await state.client.runs.wait("thread-1", "lead_agent", input={"messages": []})

    state.record.error = UNANSWERED
    response = await state.client.runs.wait("thread-1", "lead_agent", input={"messages": []}, raise_error=False)
    assert response["error"] == UNANSWERED and response["__error__"]["message"] == UNANSWERED


@pytest.mark.asyncio
@pytest.mark.parametrize("wait_client", ["user", "admin"], indirect=True)
async def test_a_run_another_worker_holds_gives_its_stored_error_as_the_session_reads_it(wait_client, monkeypatch):
    """A run hydrated from the store, on a bridge this worker cannot watch, answers with its durable status."""
    state = wait_client
    words = "LLM request failed: Error code: 401 - Incorrect API key provided: sk-proj-****abcd."
    state.record.store_only = True
    store = SimpleNamespace(get=AsyncMock(return_value={"status": "error", "error": words, "stop_reason": None}))
    monkeypatch.setattr(thread_runs, "_refresh_store_backed_run", _refresh_from(store))
    administrator = state.role == "admin"

    response = await state.client.runs.wait("thread-1", "lead_agent", input={"messages": []}, raise_error=False)

    assert response["status"] == "error"
    assert response["error"] == (words if administrator else None)
    assert response["__error__"]["message"] == (words if administrator else "Run failed.")


def _refresh_from(store):
    real = thread_runs._refresh_store_backed_run

    async def refresh(run_mgr, record):
        return await real(SimpleNamespace(_store=store), record)

    return refresh


@pytest.mark.asyncio
@pytest.mark.parametrize("wait_client", ["user"], indirect=True)
async def test_a_person_waiting_reads_the_step_limit_sentence(wait_client):
    """Chat apps tell a step-limit stop from this message, as an owner's session reads it."""
    state = wait_client
    state.record.status = RunStatus.error
    state.record.error = _STEP_LIMIT_ERROR
    state.record.stop_reason = "recursion_capped"

    response = await state.client.runs.wait("thread-1", "lead_agent", input={"messages": []}, raise_error=False)
    assert response["error"] == _STEP_LIMIT_ERROR
    assert response["__error__"] == {"error": "GraphRecursionError", "message": _STEP_LIMIT_ERROR}


@pytest.mark.asyncio
@pytest.mark.parametrize("reused", [False, True], ids=["created", "reused"])
async def test_successful_wait_preserves_checkpoint_and_reused_status_contract(wait_client, reused):
    state = wait_client
    state.record.idempotency_reused = reused
    state.snapshot.values = {"messages": [{"type": "ai", "content": "Current answer."}]}
    response = await state.client.runs.wait("thread-1", "lead_agent", input={"messages": []})
    if reused:
        assert response == {"status": "success", "error": None}
        state.accessor.aget.assert_not_awaited()
    else:
        assert response["messages"][0]["content"] == "Current answer."
        state.accessor.aget.assert_awaited_once()
        assert state.builder.await_args.kwargs["checkpoint_id"] == "own-checkpoint"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["missing", "pruned", "pruned-delta", "wrong-thread", "wrong-namespace", "wrong-id", "lost", "lost-after-read", "unconfirmed", "rollback-pending", "peer"])
async def test_wait_cannot_substitute_a_checkpoint_or_use_an_unconfirmed_result(wait_client, failure):
    record, snapshot = wait_client.record, wait_client.snapshot
    if failure == "missing":
        record.final_checkpoint_id = None
    elif failure == "pruned":
        # A LangGraph miss echoes the requested coordinates without any persistence evidence.
        snapshot.metadata = None
        snapshot.values = {}
    elif failure == "pruned-delta":
        wait_client.accessor.mode = "delta"
        wait_client.accessor.aget_tuple = AsyncMock(return_value=None)
    elif failure == "lost":
        record.ownership_lost = True
    elif failure == "lost-after-read":

        async def read(config):
            record.ownership_lost = True
            return snapshot

        wait_client.accessor.aget.side_effect = read
    elif failure == "unconfirmed":
        record.terminal_commit_proof = None
    elif failure == "rollback-pending":
        record.rollback_finalization_pending = True
    elif failure == "peer":
        record.owner_worker_id = "another-worker"
    else:
        key = {"wrong-thread": "thread_id", "wrong-namespace": "checkpoint_ns", "wrong-id": "checkpoint_id"}[failure]
        snapshot.config["configurable"][key] = "other"

    response = await wait_client.client.runs.wait("thread-1", "lead_agent", input={"messages": []})
    assert response == {"status": "success", "error": None}
    if failure in {"missing", "lost", "unconfirmed", "rollback-pending", "peer"}:
        wait_client.accessor.aget.assert_not_awaited()
    else:
        wait_client.accessor.aget.assert_awaited_once()


@pytest.mark.asyncio
async def test_wait_creator_can_read_its_checkpoint_after_stream_retirement(wait_client, monkeypatch):
    wait_client.snapshot.values = {"messages": [{"type": "ai", "content": "Current answer."}]}
    end = wait_client.bridge.publish_end

    async def retire(run_id):
        await wait_client.record.task
        await end(run_id)
        await wait_client.bridge.cleanup(run_id)

    monkeypatch.setattr(wait_client.bridge, "publish_end", retire)
    async with asyncio.timeout(2):
        result = await wait_client.client.runs.wait("thread-1", "lead_agent", input={"messages": []})
    assert result["messages"][0]["content"] == "Current answer."
    assert not await wait_client.bridge.stream_exists(wait_client.record.run_id)


_STEP_LIMIT_ERROR = "The run stopped at its step limit (recursion_limit=6) before finishing. Send a message to continue."


@pytest.mark.asyncio
async def test_step_limit_wait_error_keeps_the_stream_frame_name(wait_client):
    state = wait_client
    state.record.status = RunStatus.error
    state.record.error = _STEP_LIMIT_ERROR
    state.record.stop_reason = "recursion_capped"

    response = await state.client.runs.wait("thread-1", "lead_agent", input={"messages": []}, raise_error=False)
    assert response["__error__"] == {"error": "GraphRecursionError", "message": _STEP_LIMIT_ERROR}
    # IM channels read the name from the SDK's exception text.
    with pytest.raises(Exception, match=r"^GraphRecursionError: The run stopped at its step limit"):
        await state.client.runs.wait("thread-1", "lead_agent", input={"messages": []})


@pytest.mark.asyncio
async def test_store_backed_wait_reads_the_durable_stop_reason():
    record = RunRecord(run_id="run-1", thread_id="thread-1", assistant_id=None, status=RunStatus.running, on_disconnect=DisconnectMode.continue_, store_only=True)
    store = SimpleNamespace(get=AsyncMock(return_value={"status": "error", "error": _STEP_LIMIT_ERROR, "stop_reason": "recursion_capped"}))

    refreshed = await thread_runs._refresh_store_backed_run(SimpleNamespace(_store=store), record)

    assert services.serialize_wait_run_status(refreshed)["__error__"] == {"error": "GraphRecursionError", "message": _STEP_LIMIT_ERROR}
