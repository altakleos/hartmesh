import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from enum import Enum
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from support.subagent_batches import batch_repository as batch_repository
from support.subagent_batches import create_batch, finalize_item, item_state
from test_failed_model_call_privacy import real_executor as _real_executor

from deerflow.config.subagent_batches_config import SubagentBatchesConfig
from deerflow.config.subagent_runtime_config import SubagentRuntimeConfig
from deerflow.mcp_scope import THREAD_INCARNATION_CONTEXT_KEY
from deerflow.persistence.engine import get_session_factory
from deerflow.subagents import batch_service as service_module
from deerflow.subagents.batch_runtime import BatchSubmitRequest
from deerflow.subagents.batch_service import SubagentBatchService
from deerflow.subagents.capacity import SubagentExecutionCapacity
from deerflow.subagents.provider_failures import ProviderFailure
from deerflow.utils import assembly_io

real_executor = _real_executor
_MISSING = object()


@pytest.fixture
def isolated_assembly_pool(monkeypatch):
    # Lifecycle deadlines must not include work queued by other tests, while
    # retaining the real off-loop assembly and cancellation behavior.
    with ThreadPoolExecutor(max_workers=assembly_io._ASSEMBLY_WORKERS, thread_name_prefix="test-batch-assembly") as pool:
        monkeypatch.setattr(assembly_io, "_ASSEMBLY_EXECUTOR", pool)
        yield


class FakeStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"

    @property
    def is_terminal(self) -> bool:
        return self in {FakeStatus.COMPLETED, FakeStatus.FAILED, FakeStatus.CANCELLED, FakeStatus.TIMED_OUT}


def _request(**overrides) -> BatchSubmitRequest:
    values = {
        "user_id": "user-1",
        "thread_id": "thread-1",
        "run_id": "run-1",
        "tool_call_id": "call-1",
        "submission_key": "run-1:call-1",
        "title": "Records",
        "subagent_type": "general-purpose",
        "items": [{"key": "record-1", "prompt": "Process record 1"}],
        "max_live_items": None,
        "max_running_items": None,
        "execution_spec": {
            "subagent_config": {
                "name": "general-purpose",
                "description": "General purpose",
                "system_prompt": "Work carefully.",
            },
            "parent_model": "model-a",
            "knowledge_scope": {
                "version": 1,
                "mode": "selected",
                "dataset_ids": ["dataset-1"],
            },
        },
    }
    values.update(overrides)
    return BatchSubmitRequest(**values)


@pytest.mark.asyncio
async def test_read_browser_batch_item_projects_report_and_captured_evidence() -> None:
    repository = SimpleNamespace(
        get_batch=AsyncMock(return_value={"id": "batch-1", "thread_id": "thread-1"}),
        list_items=AsyncMock(
            return_value=[
                {
                    "id": "item-1",
                    "item_key": "record-1",
                    "position": 0,
                    "status": "succeeded",
                    "attempt": 1,
                    "model_name": "model-a",
                    "result": "A report",
                    "result_truncated": False,
                    "error": None,
                    "stop_reason": None,
                    "acceptance_criteria": ["file:answer.md exists"],
                    "acceptance_verdict": {"status": "passed"},
                    "result_artifact": {
                        "knowledge_sources": {
                            "version": 1,
                            "sources": [
                                {
                                    "id": "a" * 32 + "-1",
                                    "provider": "ragflow",
                                    "dataset_id": "dataset-1",
                                    "document_id": "document-1",
                                    "chunk_id": "chunk-1",
                                    "dataset_name": "Private KB",
                                    "document_name": "report.md",
                                    "text": "Captured excerpt",
                                    "pages": [2, True, 0, 3],
                                    "truncated": True,
                                    "secret": "must not escape",
                                },
                                {"provider": "other", "text": "drop me"},
                            ],
                            "omitted_count": 1,
                        }
                    },
                    "started_at": "2026-10-17T00:00:00Z",
                    "completed_at": "2026-10-17T00:01:00Z",
                    "updated_at": "2026-10-17T00:01:00Z",
                }
            ]
        ),
    )
    service = SubagentBatchService(
        repository=repository,
        config=SubagentBatchesConfig(),
        runtime_config=SubagentRuntimeConfig(),
    )

    detail = await service.read_browser_batch_item(
        batch_id="batch-1",
        user_id="user-1",
        thread_id="thread-1",
        position=0,
    )

    assert detail["report"] == "A report"
    assert detail["acceptance_verdict"] == {"status": "passed"}
    assert detail["evidence"] == {
        "version": 1,
        "sources": [
            {
                "id": "a" * 32 + "-1",
                "provider": "ragflow",
                "dataset_id": "dataset-1",
                "document_id": "document-1",
                "chunk_id": "chunk-1",
                "dataset_name": "Private KB",
                "document_name": "report.md",
                "text": "Captured excerpt",
                "pages": [2, 3],
                "truncated": True,
            }
        ],
        "omitted_count": 1,
    }
    assert "secret" not in detail["evidence"]["sources"][0]
    repository.list_items.assert_awaited_once_with(
        "batch-1",
        user_id="user-1",
        offset=0,
        limit=1,
        include_result=True,
        include_retry_token=True,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("field,limit", [("id", 256), ("dataset_id", 256), ("document_id", 256), ("chunk_id", 256), ("dataset_name", 512), ("document_name", 512), ("text", 16_000)])
@pytest.mark.parametrize("oversized", [False, True])
async def test_browser_evidence_bounds_legacy_rows(field, limit, oversized):
    source = {
        "id": "a" * 32 + "-1",
        "provider": "ragflow",
        "dataset_id": "dataset-1",
        "document_id": "document-1",
        "chunk_id": "chunk-1",
        "dataset_name": "Private KB",
        "document_name": "report.md",
        "text": "Captured excerpt",
        "pages": [2],
        "truncated": False,
    }
    source[field] = "x" * (limit + int(oversized))
    repository = SimpleNamespace(
        get_batch=AsyncMock(return_value={"id": "batch-1", "thread_id": "thread-1"}),
        list_items=AsyncMock(
            return_value=[
                {
                    "position": 0,
                    "result": "Stored report",
                    "prompt": "Private prompt",
                    "execution_spec": {"api_key": "private-key"},
                    "result_artifact": {"knowledge_sources": {"version": 1, "sources": [source], "omitted_count": 2}},
                }
            ]
        ),
    )
    service = SubagentBatchService(repository=repository, config=SubagentBatchesConfig(), runtime_config=SubagentRuntimeConfig())
    detail = await service.read_browser_batch_item(batch_id="batch-1", user_id="user-1", thread_id="thread-1", position=0)
    assert detail["report"] == "Stored report"
    assert detail["evidence"]["sources"] == ([] if oversized else [source])
    assert detail["evidence"]["omitted_count"] == 2 + int(oversized)
    assert "prompt" not in detail
    assert "execution_spec" not in detail


def test_browser_evidence_counts_valid_captured_excerpt_filtered_at_read():
    from langchain_core.messages import ToolMessage

    from deerflow.community.ragflow.formatting import format_retrieval_sources
    from deerflow.community.ragflow.sources import durable_source_artifact
    from deerflow.subagents.step_events import capture_step_message

    content, artifact = format_retrieval_sources(
        {"chunks": [{"id": "chunk", "dataset_id": "kb", "document_id": "doc", "content": "x" * 17_000}]},
        dataset_names_by_id={"kb": "Knowledge base"},
        max_chars_per_chunk=20_000,
        max_total_chars=30_000,
    )
    captured = []
    capture_step_message(ToolMessage(content=content, artifact=artifact, name="knowledge_search", tool_call_id="search", id="message"), captured, set())
    source_id = artifact["knowledge_sources"]["sources"][0]["id"]
    persisted = durable_source_artifact(captured, f"Claim [citation:1](#knowledge-{source_id})", max_chars=100_000)
    assert len(persisted["knowledge_sources"]["sources"][0]["text"]) == 17_000
    assert persisted["knowledge_sources"]["omitted_count"] == 0
    assert service_module._browser_evidence_snapshot(persisted) == {"version": 1, "sources": [], "omitted_count": 1}


@pytest.mark.parametrize("persisted_omissions", [0, 3])
def test_browser_evidence_source_cap_preserves_omissions(persisted_omissions):
    source = {"id": "a" * 32 + "-1", "provider": "ragflow", "dataset_id": "kb", "document_id": "doc", "chunk_id": "chunk", "dataset_name": "KB", "document_name": "Manual", "text": "Excerpt", "pages": [], "truncated": False}
    artifact = {"knowledge_sources": {"version": 1, "sources": [source] * 103, "omitted_count": persisted_omissions}}
    projected = service_module._browser_evidence_snapshot(artifact)
    assert len(projected["sources"]) == 100
    assert projected["omitted_count"] == persisted_omissions + 3
    assert artifact["knowledge_sources"]["omitted_count"] == persisted_omissions


@pytest.mark.asyncio
async def test_submit_keeps_batch_running_limit_separate_from_one_process_capacity() -> None:
    repository = SimpleNamespace(create_batch=AsyncMock(return_value={"id": "batch-1"}))
    service = SubagentBatchService(
        repository=repository,
        config=SubagentBatchesConfig(max_running_items_per_batch=32),
        runtime_config=SubagentRuntimeConfig(max_running=3),
    )

    result = await service.submit(_request(max_live_items=20, max_running_items=10))

    assert result == {"id": "batch-1"}
    assert repository.create_batch.await_args.kwargs["max_running_items"] == 10


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"max_running_items": 0}, "max_running_items must be between 1 and 64"),
        ({"max_live_items": 1, "max_running_items": 0}, "max_running_items must be between 1 and 64"),
        ({"max_live_items": 0}, "max_live_items must be between 1 and 1000"),
    ],
)
async def test_submit_reports_an_explicit_zero_limit_by_name(overrides: dict[str, int], expected: str) -> None:
    repository = SimpleNamespace(create_batch=AsyncMock(return_value={"id": "batch-1"}))
    service = SubagentBatchService(
        repository=repository,
        config=SubagentBatchesConfig(),
        runtime_config=SubagentRuntimeConfig(),
    )

    with pytest.raises(ValueError, match=expected):
        await service.submit(_request(**overrides))

    repository.create_batch.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("overrides", "live", "running"),
    [
        ({}, 100, 3),
        ({"max_live_items": 40}, 40, 3),
        ({"max_live_items": 40, "max_running_items": 5}, 40, 5),
    ],
)
async def test_submit_defaults_only_the_limits_the_caller_omitted(overrides: dict[str, int], live: int, running: int) -> None:
    repository = SimpleNamespace(create_batch=AsyncMock(return_value={"id": "batch-1"}))
    service = SubagentBatchService(
        repository=repository,
        config=SubagentBatchesConfig(),
        runtime_config=SubagentRuntimeConfig(),
    )

    await service.submit(_request(**overrides))

    kwargs = repository.create_batch.await_args.kwargs
    assert (kwargs["max_live_items"], kwargs["max_running_items"]) == (live, running)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("thread_incarnation", "expected_present"),
    [
        ("incarnation-1", True),
        (None, True),
        (_MISSING, False),
    ],
)
async def test_execute_item_marks_real_running_then_persists_terminal_result(
    monkeypatch,
    thread_incarnation,
    expected_present,
) -> None:
    result = SimpleNamespace(
        status=FakeStatus.RUNNING,
        result=None,
        error=None,
        stop_reason=None,
        token_usage_records=None,
    )

    execution_spec = {**_request().execution_spec, "user_role": "admin", "is_internal": True}
    if thread_incarnation is not _MISSING:
        execution_spec[THREAD_INCARNATION_CONTEXT_KEY] = thread_incarnation

    class Repository:
        def __init__(self) -> None:
            self.marked_running = False
            self.finalized = None

        async def claim_items(self, **_kwargs):
            return [
                {
                    "id": "item-1",
                    "item_key": "record-1",
                    "prompt": "Process record 1",
                    "batch": {
                        "id": "batch-1",
                        "thread_id": "thread-1",
                        "user_id": "user-1",
                        "run_id": "run-1",
                        "execution_spec": execution_spec,
                    },
                }
            ]

        async def mark_item_running(self, *_args, **_kwargs):
            self.marked_running = True
            result.status = FakeStatus.COMPLETED
            result.result = "done"
            return True

        async def renew_item_lease(self, *_args, **_kwargs):
            return {"valid": True, "cancel_requested": False}

        async def finalize_item(self, *_args, **kwargs):
            self.finalized = kwargs
            return True

    execution_capacity = SubagentExecutionCapacity(SubagentRuntimeConfig(max_running=1))
    executor_kwargs = {}

    class Executor:
        def __init__(self, **kwargs) -> None:
            executor_kwargs.update(kwargs)

        def execute_async(self, _prompt, task_id=None):
            assert task_id == "item-1"
            return "execution-1"

    repository = Repository()
    monkeypatch.setattr(service_module, "get_app_config", lambda: SimpleNamespace())
    monkeypatch.setattr(service_module, "resolve_subagent_model_name", lambda *_args, **_kwargs: "model-a")
    monkeypatch.setattr(service_module, "SubagentExecutor", Executor)
    monkeypatch.setattr(service_module, "SubagentStatus", FakeStatus)
    monkeypatch.setattr(service_module, "get_background_task_result", lambda _execution_id: result)
    monkeypatch.setattr(service_module, "cleanup_background_task", lambda _execution_id: None)
    from deerflow.runtime.customer_administration import (
        DENIED_CUSTOMER_ADMINISTRATION,
        CustomerAdministrationPolicy,
        CustomerManagementActor,
        bind_customer_administration_policy,
        bind_customer_management_actor,
        current_customer_administration_policy,
    )

    assembly_policies = []

    def tools(**_kwargs):
        assembly_policies.append(current_customer_administration_policy())
        return []

    monkeypatch.setattr("deerflow.tools.get_available_tools", tools)
    service = SubagentBatchService(
        repository=repository,
        config=SubagentBatchesConfig(),
        runtime_config=SubagentRuntimeConfig(max_running=1),
        execution_capacity=execution_capacity,
    )

    with bind_customer_administration_policy(CustomerAdministrationPolicy(local_skill_management=True, plugin_management=True)), bind_customer_management_actor(CustomerManagementActor(owner_id="user-1", administrator=True)):
        await service.run_once(now=service_module.datetime.now(service_module.UTC))
        await asyncio.gather(*list(service._executions.values()))
    assert assembly_policies == [DENIED_CUSTOMER_ADMINISTRATION]
    assert executor_kwargs["customer_administration_policy"] == DENIED_CUSTOMER_ADMINISTRATION
    assert executor_kwargs["customer_management_actor"] == CustomerManagementActor()

    assert repository.marked_running is True
    assert repository.finalized is not None
    assert repository.finalized["succeeded"] is True
    assert repository.finalized["result"] == "done"
    assert executor_kwargs["execution_capacity"] is execution_capacity
    assert executor_kwargs["knowledge_scope"] == {
        "version": 1,
        "mode": "selected",
        "dataset_ids": ["dataset-1"],
    }
    assert (THREAD_INCARNATION_CONTEXT_KEY in executor_kwargs) is expected_present
    if expected_present:
        assert executor_kwargs[THREAD_INCARNATION_CONTEXT_KEY] is thread_incarnation


@pytest.mark.asyncio
@pytest.mark.parametrize(("parent_model", "expected"), [("chosen", "chosen"), (None, "default"), ("went-too", "default")])
async def test_a_batch_subagent_whose_model_went_runs_as_one_that_names_none(monkeypatch, parent_model, expected) -> None:
    """A batch replays its stored subagent: a model that went since is its conversation's, or the default."""
    from deerflow.subagents.config import resolve_subagent_model_name

    result = SimpleNamespace(status=FakeStatus.COMPLETED, result="done", error=None, stop_reason=None, token_usage_records=None)
    spec = _request().execution_spec
    execution_spec = {**spec, "subagent_config": {**spec["subagent_config"], "model": "gpt-4"}, "parent_model": parent_model}
    batch = {"id": "batch-1", "thread_id": "thread-1", "user_id": "user-1", "run_id": "run-1", "execution_spec": execution_spec}

    class Repository:
        finalized = None

        async def claim_items(self, **_kwargs):
            return [{"id": "item-1", "item_key": "record-1", "prompt": "Process record 1", "batch": batch}]

        async def mark_item_running(self, *_args, **_kwargs):
            return True

        async def renew_item_lease(self, *_args, **_kwargs):
            return {"valid": True, "cancel_requested": False}

        async def finalize_item(self, *_args, **kwargs):
            Repository.finalized = kwargs
            return True

    executor_kwargs, assembled = {}, []

    class Executor:
        def __init__(self, **kwargs) -> None:
            executor_kwargs.update(kwargs)

        def execute_async(self, _prompt, task_id=None):
            return "execution-1"

    configured = {"default", "chosen"}
    app_config = SimpleNamespace(models=[SimpleNamespace(name="default")], get_model_config=lambda name: object() if name in configured else None)
    monkeypatch.setattr(service_module, "SubagentExecutor", Executor)
    monkeypatch.setattr(service_module, "SubagentStatus", FakeStatus)
    monkeypatch.setattr(service_module, "get_background_task_result", lambda _execution_id: result)
    monkeypatch.setattr(service_module, "cleanup_background_task", lambda _execution_id: None)
    monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **kwargs: assembled.append(kwargs["model_name"]) or [])
    service = SubagentBatchService(repository=Repository(), config=SubagentBatchesConfig(), runtime_config=SubagentRuntimeConfig(max_running=1), app_config=app_config)

    await service.run_once(now=service_module.datetime.now(service_module.UTC))
    await asyncio.gather(*list(service._executions.values()))

    assert assembled == [expected]
    assert Repository.finalized["succeeded"] is True
    # The executor chooses its model with the same function and what it was given.
    assert resolve_subagent_model_name(executor_kwargs["config"], executor_kwargs["parent_model"], app_config=executor_kwargs["app_config"]) == expected


@pytest.mark.asyncio
async def test_execute_item_polls_completion_without_waiting_for_lease_renewal(monkeypatch) -> None:
    result = SimpleNamespace(
        status=FakeStatus.PENDING,
        result=None,
        error=None,
        stop_reason=None,
        token_usage_records=None,
    )
    reads = 0

    class Repository:
        def __init__(self) -> None:
            self.finalized = None

        async def claim_items(self, **_kwargs):
            return [
                {
                    "id": "item-1",
                    "item_key": "record-1",
                    "prompt": "Process record 1",
                    "batch": {
                        "id": "batch-1",
                        "thread_id": "thread-1",
                        "user_id": "user-1",
                        "run_id": "run-1",
                        "execution_spec": _request().execution_spec,
                    },
                }
            ]

        async def mark_item_running(self, *_args, **_kwargs):
            raise AssertionError("a task that completes between polls need not expose running")

        async def renew_item_lease(self, *_args, **_kwargs):
            # Renew before assembly and revalidate before dispatch; neither
            # heartbeat nor polling should delay a task completing between polls.
            self.renews = getattr(self, "renews", 0) + 1
            return {"valid": True, "cancel_requested": False}

        async def finalize_item(self, *_args, **kwargs):
            self.finalized = kwargs
            return True

    class Executor:
        def __init__(self, **_kwargs) -> None:
            pass

        def execute_async(self, _prompt, task_id=None):
            assert task_id == "item-1"
            return "execution-1"

    def read_result(_execution_id):
        nonlocal reads
        reads += 1
        if reads > 1:
            result.status = FakeStatus.COMPLETED
            result.result = "fast result"
        return result

    repository = Repository()
    monkeypatch.setattr(service_module, "get_app_config", lambda: SimpleNamespace())
    monkeypatch.setattr(service_module, "resolve_subagent_model_name", lambda *_args, **_kwargs: "model-a")
    monkeypatch.setattr(service_module, "SubagentExecutor", Executor)
    monkeypatch.setattr(service_module, "SubagentStatus", FakeStatus)
    monkeypatch.setattr(service_module, "get_background_task_result", read_result)
    monkeypatch.setattr(service_module, "cleanup_background_task", lambda _execution_id: None)
    monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **_kwargs: [])
    service = SubagentBatchService(
        repository=repository,
        config=SubagentBatchesConfig(poll_interval_seconds=0.1, lease_seconds=120),
        runtime_config=SubagentRuntimeConfig(max_running=1),
    )

    await service.run_once(now=service_module.datetime.now(service_module.UTC))
    await asyncio.wait_for(
        asyncio.gather(*list(service._executions.values())),
        timeout=1,
    )

    assert repository.finalized is not None
    assert repository.finalized["result"] == "fast result"
    assert repository.renews == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stop_reason", "failure", "before_tools", "drained", "expected", "may_wait"),
    [
        (None, None, False, False, None, False),
        ("model_stream_interrupted", None, False, False, None, False),
        (None, ProviderFailure.OUTAGE, True, True, "outage", True),
        (None, ProviderFailure.RATE_LIMIT, True, True, "rate_limit", True),
        (None, ProviderFailure.OUTAGE, False, True, "outage", False),
        (None, ProviderFailure.OUTAGE, True, False, "outage", False),
        (None, ProviderFailure.OUTAGE, "true", True, "outage", False),
        ("model_stream_interrupted", ProviderFailure.OUTAGE, True, True, None, False),
        (None, "outage", True, True, None, False),
    ],
)
async def test_failed_finalize_keeps_the_attempts_token_usage(monkeypatch, stop_reason, failure, before_tools, drained, expected, may_wait) -> None:
    done = asyncio.Event()
    done.set()
    result = SimpleNamespace(
        status=FakeStatus.FAILED if failure else FakeStatus.COMPLETED,
        result=None if failure else "done",
        error="provider details" if failure else None,
        stop_reason=stop_reason,
        provider_failure=failure,
        before_tool_dispatch=before_tools,
        execution_done_event=done if drained else None,
        token_usage_records=[{"input_tokens": 30, "output_tokens": 15, "total_tokens": 45}],
    )

    class Repository:
        def __init__(self) -> None:
            self.calls = []

        async def claim_items(self, **_kwargs):
            return [
                {
                    "id": "item-1",
                    "item_key": "record-1",
                    "prompt": "Process record 1",
                    "batch": {
                        "id": "batch-1",
                        "thread_id": "thread-1",
                        "user_id": "user-1",
                        "run_id": "run-1",
                        "execution_spec": _request().execution_spec,
                    },
                }
            ]

        async def mark_item_running(self, *_args, **_kwargs):
            return True

        async def renew_item_lease(self, *_args, **_kwargs):
            return {"valid": True, "cancel_requested": False}

        async def finalize_item(self, *_args, **kwargs):
            self.calls.append(kwargs)
            if len(self.calls) == 1:
                raise RuntimeError("commit rolled back")
            return True

    class Executor:
        def __init__(self, **_kwargs) -> None:
            pass

        def execute_async(self, _prompt, task_id=None):
            return "execution-1"

    repository = Repository()
    monkeypatch.setattr(service_module, "get_app_config", lambda: SimpleNamespace())
    monkeypatch.setattr(service_module, "resolve_subagent_model_name", lambda *_args, **_kwargs: "model-a")
    monkeypatch.setattr(service_module, "SubagentExecutor", Executor)
    monkeypatch.setattr(service_module, "SubagentStatus", FakeStatus)
    monkeypatch.setattr(service_module, "get_background_task_result", lambda _execution_id: result)
    monkeypatch.setattr(service_module, "cleanup_background_task", lambda _execution_id: None)
    monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **_kwargs: [])
    service = SubagentBatchService(
        repository=repository,
        config=SubagentBatchesConfig(poll_interval_seconds=0.1, lease_seconds=120),
        runtime_config=SubagentRuntimeConfig(max_running=1),
    )

    await service.run_once(now=service_module.datetime.now(service_module.UTC))
    await asyncio.wait_for(asyncio.gather(*list(service._executions.values())), timeout=1)

    assert len(repository.calls) == 2
    for attempt in repository.calls:
        assert attempt.get("provider_failure") == expected
        assert attempt.get("before_tool_dispatch", False) is may_wait
        if expected:
            assert "provider details" not in attempt["error"]
            assert "commit rolled back" not in attempt["error"]
    retry = repository.calls[1]
    if stop_reason:
        assert retry == repository.calls[0]
    else:
        assert retry["succeeded"] is False
    assert retry["stop_reason"] == stop_reason
    assert retry["token_usage"] == {
        "input_tokens": 30,
        "output_tokens": 15,
        "total_tokens": 45,
        "by_model": {"model-a": {"input_tokens": 30, "output_tokens": 15, "total_tokens": 45}},
    }
    assert retry["model_name"] == "model-a"


class _Registry:
    """Executor registry double with the real cleanup and cancellation timing."""

    def __init__(self) -> None:
        self.results: dict[str, SimpleNamespace] = {}
        self.cancelled: list[str] = []
        self.forced: list[str] = []

    def get(self, execution_id):
        return self.results.get(execution_id)

    def cleanup(self, execution_id) -> None:
        # The real cleanup_background_task keeps entries that are not terminal.
        result = self.results.get(execution_id)
        if result is not None and result.status.is_terminal:
            del self.results[execution_id]

    def force(self, execution_id) -> None:
        self.forced.append(execution_id)
        self.results.pop(execution_id, None)

    def cancel(self, execution_id) -> None:
        self.cancelled.append(execution_id)
        result = self.results.get(execution_id)
        if result is not None:
            # The executor turns a cancelled run terminal on its own loop,
            # after the caller has already left its finally block.
            asyncio.get_running_loop().call_later(0.05, setattr, result, "status", FakeStatus.CANCELLED)


def _install_registry(monkeypatch, registry: _Registry) -> None:
    monkeypatch.setattr(service_module, "SubagentStatus", FakeStatus)
    monkeypatch.setattr(service_module, "get_background_task_result", registry.get)
    monkeypatch.setattr(service_module, "cleanup_background_task", registry.cleanup)
    monkeypatch.setattr(service_module, "force_cleanup_background_task", registry.force)
    monkeypatch.setattr(service_module, "request_cancel_background_task", registry.cancel)
    monkeypatch.setattr(service_module, "run_on_isolated_subagent_loop", asyncio.ensure_future)


def _running_item_service(monkeypatch, registry: _Registry, *, mark_item_running) -> tuple[SubagentBatchService, SimpleNamespace]:
    registry.results["execution-1"] = SimpleNamespace(status=FakeStatus.RUNNING, result=None, error=None, stop_reason=None, token_usage_records=None)
    finalized = SimpleNamespace(kwargs=None)

    class Repository:
        async def claim_items(self, **_kwargs):
            return [
                {
                    "id": "item-1",
                    "item_key": "record-1",
                    "prompt": "Process record 1",
                    "batch": {"id": "batch-1", "thread_id": "thread-1", "user_id": "user-1", "run_id": "run-1", "execution_spec": _request().execution_spec},
                }
            ]

        async def renew_item_lease(self, *_args, **_kwargs):
            return {"valid": True, "cancel_requested": False}

        async def mark_item_running(self, *_args, **_kwargs):
            return await mark_item_running()

        async def finalize_item(self, *_args, **kwargs):
            finalized.kwargs = kwargs
            return True

    class Executor:
        def __init__(self, **_kwargs) -> None:
            pass

        def execute_async(self, _prompt, task_id=None):
            return "execution-1"

    _install_registry(monkeypatch, registry)
    monkeypatch.setattr(service_module, "get_app_config", lambda: SimpleNamespace())
    monkeypatch.setattr(service_module, "resolve_subagent_model_name", lambda *_args, **_kwargs: "model-a")
    monkeypatch.setattr(service_module, "SubagentExecutor", Executor)
    monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **_kwargs: [])
    service = SubagentBatchService(
        repository=Repository(),
        config=SubagentBatchesConfig(poll_interval_seconds=0.1, lease_seconds=120),
        runtime_config=SubagentRuntimeConfig(max_running=1),
    )
    return service, finalized


async def _wait_until(predicate, *, timeout: float = 2.0) -> None:
    async def poll() -> None:
        while not predicate():
            await asyncio.sleep(0.01)

    await asyncio.wait_for(poll(), timeout=timeout)


@pytest.mark.asyncio
async def test_terminal_item_waits_for_execution_cleanup_before_finalizing(monkeypatch) -> None:
    registry = _Registry()
    terminal_published = asyncio.Event()

    async def mark_item_running():
        result = registry.results["execution-1"]
        result.status = FakeStatus.COMPLETED
        result.result = "done"
        terminal_published.set()
        return True

    service, finalized = _running_item_service(
        monkeypatch,
        registry,
        mark_item_running=mark_item_running,
    )
    execution_done = asyncio.Event()
    registry.results["execution-1"].execution_done_event = execution_done

    await service.run_once(now=service_module.datetime.now(service_module.UTC))
    await asyncio.wait_for(terminal_published.wait(), timeout=1)
    await asyncio.sleep(0.15)
    assert finalized.kwargs is None

    execution_done.set()
    await asyncio.wait_for(
        asyncio.gather(*list(service._executions.values())),
        timeout=1,
    )

    assert finalized.kwargs is not None
    assert finalized.kwargs["succeeded"] is True
    assert finalized.kwargs["result"] == "done"


@pytest.mark.asyncio
async def test_stopped_item_releases_its_execution_once_it_turns_terminal(monkeypatch) -> None:
    # stop() cancels the item task while its subagent is still running, so the
    # finally-block cleanup alone saw a live entry, kept it, and nothing ever
    # removed the SubagentResult (with its whole transcript) afterwards.
    registry = _Registry()
    running = asyncio.Event()

    async def mark_item_running():
        running.set()
        return True

    service, finalized = _running_item_service(monkeypatch, registry, mark_item_running=mark_item_running)
    await service.run_once(now=service_module.datetime.now(service_module.UTC))
    await asyncio.wait_for(running.wait(), timeout=1)

    await asyncio.wait_for(service.stop(), timeout=1)

    assert "execution-1" in registry.cancelled
    await _wait_until(lambda: "execution-1" not in registry.results)
    assert registry.forced == []
    assert finalized.kwargs is None


@pytest.mark.asyncio
async def test_item_error_cancels_and_releases_an_unfinished_execution(monkeypatch, isolated_assembly_pool) -> None:
    # A repository error while polling fails the durable item; the subagent
    # must not keep running unsupervised, nor stay in the registry.
    registry = _Registry()

    async def mark_item_running():
        raise RuntimeError("database is locked")

    service, finalized = _running_item_service(monkeypatch, registry, mark_item_running=mark_item_running)
    await service.run_once(now=service_module.datetime.now(service_module.UTC))
    await asyncio.wait_for(asyncio.gather(*list(service._executions.values())), timeout=1)

    assert finalized.kwargs is not None and finalized.kwargs["succeeded"] is False
    assert registry.cancelled == ["execution-1"]
    await _wait_until(lambda: "execution-1" not in registry.results)
    assert registry.forced == []


@pytest.mark.asyncio
async def test_item_error_after_losing_its_lease_is_logged_without_settling(monkeypatch, caplog) -> None:
    from deerflow.subagents.batch_lease import BatchItemLease

    async def mark_item_running():
        lease.valid = False
        raise RuntimeError("database is locked")

    service, finalized = _running_item_service(monkeypatch, _Registry(), mark_item_running=mark_item_running)
    lease = BatchItemLease(service._repository, item_id="item-1", owner="worker", seconds=120)
    (item,) = await service._repository.claim_items()
    with caplog.at_level(logging.ERROR, logger=service_module.__name__):
        await asyncio.wait_for(service._execute_leased_item(item, lease), 10)

    assert finalized.kwargs is None
    assert "item-1" in caplog.text and "database is locked" in caplog.text


@pytest.mark.asyncio
async def test_release_removes_an_execution_that_never_turns_terminal(monkeypatch) -> None:
    # Cancellation is cooperative; a run that ignores it must not keep its
    # entry, or this poll, alive forever.
    registry = _Registry()
    registry.results["execution-1"] = SimpleNamespace(status=FakeStatus.RUNNING)
    _install_registry(monkeypatch, registry)

    await asyncio.wait_for(service_module._release_when_terminal("execution-1", poll_seconds=0.01, max_wait_seconds=0.05), timeout=1)

    assert registry.forced == ["execution-1"]
    assert registry.results == {}


@pytest.mark.asyncio
async def test_release_survives_an_unavailable_subagent_loop(monkeypatch) -> None:
    # Runs in a finally block: failing to schedule must not replace the
    # in-flight CancelledError, and must not strand an unawaited coroutine.
    registry = _Registry()
    registry.results["execution-1"] = SimpleNamespace(status=FakeStatus.RUNNING)
    _install_registry(monkeypatch, registry)
    submitted = []

    def unavailable(coro):
        submitted.append(coro)
        raise RuntimeError("Isolated subagent event loop shutdown is still pending")

    monkeypatch.setattr(service_module, "run_on_isolated_subagent_loop", unavailable)
    service = SubagentBatchService(repository=SimpleNamespace(), config=SubagentBatchesConfig(), runtime_config=SubagentRuntimeConfig())

    service._release_execution("execution-1")

    assert registry.cancelled == ["execution-1"]
    assert len(submitted) == 1 and submitted[0].cr_frame is None


@pytest.mark.asyncio
async def test_executor_admission_failure_requeues_instead_of_finalizing(monkeypatch) -> None:
    result = SimpleNamespace(
        status=FakeStatus.FAILED,
        result=None,
        error="Process-wide subagent capacity is full",
        stop_reason=None,
        token_usage_records=None,
        admission_failure=True,
    )

    class Repository:
        def __init__(self) -> None:
            self.requeued = None
            self.finalized = False

        async def claim_items(self, **_kwargs):
            return [
                {
                    "id": "item-1",
                    "item_key": "record-1",
                    "prompt": "Process record 1",
                    "batch": {
                        "id": "batch-1",
                        "thread_id": "thread-1",
                        "user_id": "user-1",
                        "run_id": "run-1",
                        "execution_spec": _request().execution_spec,
                    },
                }
            ]

        async def renew_item_lease(self, *_args, **_kwargs):
            return {"valid": True, "cancel_requested": False}

        async def requeue_item_after_admission_failure(self, item_id, **kwargs):
            self.requeued = (item_id, kwargs)
            return True

        async def finalize_item(self, *_args, **_kwargs):
            self.finalized = True
            return True

    class Executor:
        def __init__(self, **_kwargs) -> None:
            pass

        def execute_async(self, _prompt, task_id=None):
            assert task_id == "item-1"
            return "execution-1"

    repository = Repository()
    monkeypatch.setattr(service_module, "get_app_config", lambda: SimpleNamespace())
    monkeypatch.setattr(service_module, "resolve_subagent_model_name", lambda *_args, **_kwargs: "model-a")
    monkeypatch.setattr(service_module, "SubagentExecutor", Executor)
    monkeypatch.setattr(service_module, "SubagentStatus", FakeStatus)
    monkeypatch.setattr(service_module, "get_background_task_result", lambda _execution_id: result)
    monkeypatch.setattr(service_module, "cleanup_background_task", lambda _execution_id: None)
    monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **_kwargs: [])
    service = SubagentBatchService(
        repository=repository,
        config=SubagentBatchesConfig(),
        runtime_config=SubagentRuntimeConfig(max_running=1),
    )

    await service.run_once(now=service_module.datetime.now(service_module.UTC))
    await asyncio.gather(*list(service._executions.values()))

    assert repository.requeued is not None
    assert repository.requeued[0] == "item-1"
    assert repository.finalized is False


@pytest.mark.asyncio
async def test_cancel_during_tool_assembly_skips_launch(monkeypatch, tmp_path) -> None:
    """A batch cancelled while tool assembly is blocked must not launch.

    Regression (review of 249dba82): ``_execute_item()`` called
    ``executor.execute_async()`` unconditionally after assembly, so
    ``cancel_batch()`` landing while assembly was blocked in the worker thread
    terminalized the durable item but could not stop the not-yet-started
    execution, and the orphaned launch still invoked the model.
    """
    import threading
    from datetime import UTC, datetime

    from deerflow.config.database_config import DatabaseConfig
    from deerflow.persistence.engine import close_engine, get_session_factory, init_engine_from_config
    from deerflow.persistence.subagent_batches import SubagentBatchRepository

    await init_engine_from_config(DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path)))
    try:
        repository = SubagentBatchRepository(get_session_factory())
        await repository.create_batch(
            batch_id="batch-1",
            user_id="user-1",
            thread_id="thread-1",
            run_id="run-1",
            tool_call_id="call-1",
            submission_key="run-1:call-1",
            title="Cancelled during assembly",
            subagent_type="general-purpose",
            items=[{"key": "record-1", "prompt": "Process record 1"}],
            max_live_items=2,
            max_running_items=1,
            max_attempts=2,
            execution_spec={
                "subagent_config": {
                    "name": "general-purpose",
                    "description": "test",
                    "system_prompt": "sys",
                },
            },
        )
        service = SubagentBatchService(
            repository=repository,
            config=SubagentBatchesConfig(lease_seconds=60),
            runtime_config=SubagentRuntimeConfig(max_running=3),
            app_config=SimpleNamespace(),
        )
        claimed = await repository.claim_items(
            now=datetime.now(UTC),
            lease_owner="assembly-claim",
            lease_seconds=60,
            limit=10,
        )
        assert len(claimed) == 1
        item = claimed[0]
        assert item["batch"]["id"] == "batch-1"

        assembly_started = threading.Event()
        assembly_release = threading.Event()

        def _blocking_assembly(**_kwargs):
            # Real blocking wait in the assembly-pool worker: parks assembly
            # until the test has cancelled the batch.
            assembly_started.set()
            assembly_release.wait(timeout=15)
            return []

        monkeypatch.setattr("deerflow.tools.get_available_tools", _blocking_assembly)
        monkeypatch.setattr(service_module, "SubagentStatus", FakeStatus)
        monkeypatch.setattr(service_module, "resolve_subagent_model_name", lambda *_a, **_k: "test-model")
        monkeypatch.setattr(service_module, "request_cancel_background_task", lambda _execution_id: None)

        launched: list[str] = []

        class _Executor:
            def __init__(self, **_kwargs) -> None:
                pass

            def execute_async(self, _prompt, task_id=None):
                launched.append(task_id or "generated")
                return task_id or "generated"

        monkeypatch.setattr(service_module, "SubagentExecutor", _Executor)
        monkeypatch.setattr(
            service_module,
            "get_background_task_result",
            lambda _execution_id: SimpleNamespace(
                status=FakeStatus.COMPLETED,
                result="done",
                error=None,
                stop_reason=None,
                token_usage_records=[],
            ),
        )

        item_task = asyncio.create_task(service._execute_item(item, lease_owner="assembly-claim"))
        assert await asyncio.to_thread(assembly_started.wait, 15)

        cancelled = await service.cancel_batch(batch_id="batch-1", user_id="user-1")
        assert cancelled is not None

        assembly_release.set()
        await asyncio.wait_for(item_task, timeout=10)

        assert launched == [], "cancelled work must not launch after assembly"
        batch = await repository.get_batch("batch-1", user_id="user-1")
        assert batch is not None
        assert batch["counts"]["cancelled"] == 1
    finally:
        await close_engine()


@pytest.mark.asyncio
async def test_start_cannot_replace_poller_while_stop_is_draining(monkeypatch: pytest.MonkeyPatch) -> None:
    service = SubagentBatchService(
        repository=SimpleNamespace(),
        config=SubagentBatchesConfig(),
        runtime_config=SubagentRuntimeConfig(),
    )
    poller_entered = asyncio.Event()
    allow_poller_exit = asyncio.Event()

    async def blocking_poller() -> None:
        poller_entered.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            await allow_poller_exit.wait()

    monkeypatch.setattr(service, "_run", blocking_poller)
    await service.start()
    original_poller = service._poller
    assert original_poller is not None
    await asyncio.wait_for(poller_entered.wait(), timeout=1)

    stop_task = asyncio.create_task(service.stop())
    await asyncio.sleep(0)
    assert not stop_task.done()
    assert service._poller is original_poller
    with pytest.raises(RuntimeError, match="before stop completes"):
        await service.start()
    assert service._poller is original_poller

    allow_poller_exit.set()
    await asyncio.wait_for(stop_task, timeout=1)
    assert original_poller.done()
    assert service._poller is None
    assert not service._stopping

    await service.start()
    restarted_poller = service._poller
    assert restarted_poller is not None
    assert restarted_poller is not original_poller
    await asyncio.wait_for(service.stop(), timeout=1)
    assert restarted_poller.done()
    assert service._poller is None


@pytest.mark.asyncio
async def test_restarted_batch_stop_cancels_and_drains_owned_work(monkeypatch: pytest.MonkeyPatch) -> None:
    service = SubagentBatchService(
        repository=SimpleNamespace(),
        config=SubagentBatchesConfig(),
        runtime_config=SubagentRuntimeConfig(),
    )
    poller_entered = asyncio.Event()
    item_entered = asyncio.Event()
    requested: list[str] = []
    owned_tasks: list[asyncio.Task[None]] = []

    async def poller() -> None:
        poller_entered.set()
        await asyncio.Future()

    async def item_work() -> None:
        item_entered.set()
        await asyncio.Future()

    monkeypatch.setattr(service, "_run", poller)
    monkeypatch.setattr(service_module, "request_cancel_background_task", requested.append)

    try:
        await service.start()
        first_poller = service._poller
        assert first_poller is not None
        owned_tasks.append(first_poller)
        await asyncio.wait_for(poller_entered.wait(), timeout=1)
        await asyncio.wait_for(service.stop(), timeout=1)
        first_cleanup = service._stop_cleanup_task
        assert first_poller.done()

        poller_entered.clear()
        await service.start()
        restarted_poller = service._poller
        assert restarted_poller is not None
        assert restarted_poller is not first_poller
        owned_tasks.append(restarted_poller)
        await asyncio.wait_for(poller_entered.wait(), timeout=1)

        item_task = asyncio.create_task(item_work())
        owned_tasks.append(item_task)
        service._executions["item-2"] = item_task
        service._execution_ids["item-2"] = "execution-2"
        service._item_batches["item-2"] = "batch-2"
        await asyncio.wait_for(item_entered.wait(), timeout=1)

        await asyncio.wait_for(service.stop(), timeout=1)
        assert requested == ["execution-2"]
        assert restarted_poller.done()
        assert item_task.done()
        assert service._poller is None
        assert service._executions == {}
        assert service._execution_ids == {}
        assert service._item_batches == {}
        assert service._stop.is_set()
        assert not service._stopping
        second_cleanup = service._stop_cleanup_task
        assert second_cleanup is not None
        assert second_cleanup is not first_cleanup
        assert second_cleanup.done()

        await asyncio.wait_for(service.stop(), timeout=1)
        assert service._stop_cleanup_task is second_cleanup
        assert requested == ["execution-2"]
    finally:
        for task in owned_tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*owned_tasks, return_exceptions=True)


@pytest.mark.asyncio
async def test_concurrent_batch_stops_share_one_cleanup(monkeypatch: pytest.MonkeyPatch) -> None:
    service = SubagentBatchService(
        repository=SimpleNamespace(),
        config=SubagentBatchesConfig(),
        runtime_config=SubagentRuntimeConfig(),
    )
    poller_entered = asyncio.Event()
    poller_cancelled = asyncio.Event()
    release_poller = asyncio.Event()
    drain_calls = 0

    async def reluctant_poller() -> None:
        poller_entered.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            poller_cancelled.set()
            await release_poller.wait()

    original_drain = service._drain_stop

    async def counted_drain(poller, tasks) -> None:
        nonlocal drain_calls
        drain_calls += 1
        await original_drain(poller, tasks)

    monkeypatch.setattr(service, "_run", reluctant_poller)
    monkeypatch.setattr(service, "_drain_stop", counted_drain)
    await service.start()
    await asyncio.wait_for(poller_entered.wait(), timeout=1)

    first_stop = asyncio.create_task(service.stop())
    await asyncio.wait_for(poller_cancelled.wait(), timeout=1)
    cleanup_task = service._stop_cleanup_task
    second_stop = asyncio.create_task(service.stop())
    await asyncio.sleep(0)

    assert cleanup_task is not None
    assert service._stop_cleanup_task is cleanup_task
    assert service._stop_drains == 1
    assert drain_calls == 1
    assert not first_stop.done()
    assert not second_stop.done()

    release_poller.set()
    await asyncio.wait_for(asyncio.gather(first_stop, second_stop), timeout=1)
    assert service._stop_cleanup_task is cleanup_task
    assert cleanup_task.done()
    assert service._stop_drains == 0
    assert not service._stopping
    assert drain_calls == 1


@pytest.mark.asyncio
async def test_cancelled_batch_stop_allows_successful_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    service = SubagentBatchService(
        repository=SimpleNamespace(),
        config=SubagentBatchesConfig(),
        runtime_config=SubagentRuntimeConfig(),
    )
    poller_entered = asyncio.Event()
    release_poller = asyncio.Event()

    async def reluctant_poller() -> None:
        poller_entered.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            await release_poller.wait()

    monkeypatch.setattr(service, "_run", reluctant_poller)
    await service.start()
    original_poller = service._poller
    await asyncio.wait_for(poller_entered.wait(), timeout=1)

    first_stop = asyncio.create_task(service.stop())
    await asyncio.sleep(0)
    cleanup_task = service._stop_cleanup_task
    first_stop.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first_stop

    assert cleanup_task is not None
    assert service._stop_cleanup_task is cleanup_task
    assert service._stop_drains == 1
    assert service._stopping
    assert original_poller is not None
    assert not original_poller.done()
    assert not original_poller.cancelled()
    with pytest.raises(RuntimeError, match="before stop completes"):
        await service.start()

    retry_stop = asyncio.create_task(service.stop())
    await asyncio.sleep(0)
    assert service._stop_cleanup_task is cleanup_task
    assert not retry_stop.done()

    release_poller.set()
    await asyncio.wait_for(retry_stop, timeout=1)
    assert original_poller.done()
    assert service._poller is None
    assert service._stop_cleanup_task is cleanup_task
    assert cleanup_task.done()
    assert service._stop_drains == 0
    assert not service._stopping

    await service.start()
    restarted_poller = service._poller
    assert restarted_poller is not None
    assert restarted_poller is not original_poller
    await asyncio.wait_for(service.stop(), timeout=1)
    assert restarted_poller.done()
    assert service._poller is None


@pytest.mark.asyncio
async def test_batch_stop_cleanup_failure_is_reported_to_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    service = SubagentBatchService(
        repository=SimpleNamespace(),
        config=SubagentBatchesConfig(),
        runtime_config=SubagentRuntimeConfig(),
    )
    poller_entered = asyncio.Event()
    release_poller = asyncio.Event()
    cleanup_error = RuntimeError("stop cleanup failed")

    async def reluctant_poller() -> None:
        poller_entered.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            await release_poller.wait()

    class FailingClearDict(dict):
        def clear(self) -> None:
            raise cleanup_error

    monkeypatch.setattr(service, "_run", reluctant_poller)
    service._executions = FailingClearDict()
    await service.start()
    await asyncio.wait_for(poller_entered.wait(), timeout=1)
    first_stop = asyncio.create_task(service.stop())
    await asyncio.sleep(0)
    first_stop.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first_stop

    cleanup_task = service._stop_cleanup_task
    assert cleanup_task is not None
    release_poller.set()
    with pytest.raises(RuntimeError, match="stop cleanup failed"):
        await asyncio.wait_for(asyncio.shield(cleanup_task), timeout=1)

    assert service._stopping
    with pytest.raises(RuntimeError, match="before stop completes"):
        await service.start()

    with pytest.raises(RuntimeError, match="stop cleanup failed") as raised:
        await service.stop()
    assert raised.value is cleanup_error
    assert service._stop_cleanup_task is cleanup_task


@pytest.mark.asyncio
async def test_release_logs_a_failure_on_the_subagent_loop(monkeypatch, caplog) -> None:
    # The release runs as a concurrent future, which never reports an
    # exception nobody retrieved; a failing release would leak its entry
    # without a trace.
    registry = _Registry()
    registry.results["execution-1"] = SimpleNamespace(status=FakeStatus.RUNNING)
    _install_registry(monkeypatch, registry)
    loop = asyncio.get_running_loop()
    scheduled = []

    def subagent_loop(coro):
        scheduled.append(asyncio.run_coroutine_threadsafe(coro, loop))
        return scheduled[-1]

    def registry_unavailable(_execution_id):
        raise RuntimeError("registry lock poisoned")

    monkeypatch.setattr(service_module, "run_on_isolated_subagent_loop", subagent_loop)
    service = SubagentBatchService(repository=SimpleNamespace(), config=SubagentBatchesConfig(), runtime_config=SubagentRuntimeConfig())

    service._release_execution("execution-1")
    monkeypatch.setattr(service_module, "get_background_task_result", registry_unavailable)
    with caplog.at_level(logging.ERROR, logger=service_module.__name__):
        await _wait_until(lambda: scheduled[0].done() and not service_module._pending_releases)

    failures = [record for record in caplog.records if "execution-1" in record.getMessage()]
    assert len(failures) == 1 and failures[0].levelno == logging.ERROR
    assert str(failures[0].exc_info[1]) == "registry lock poisoned"


@pytest.mark.asyncio
async def test_terminal_item_cleanup_fence_budget_does_not_renew_forever(monkeypatch, caplog) -> None:
    registry = _Registry()
    execution_done = asyncio.Event()
    cleanup_requests = []

    async def mark_item_running():
        result = registry.results["execution-1"]
        result.status = FakeStatus.TIMED_OUT
        result.error = "Execution timed out"
        return True

    service, finalized = _running_item_service(monkeypatch, registry, mark_item_running=mark_item_running)
    registry.results["execution-1"].execution_done_event = execution_done
    monkeypatch.setattr(service_module, "_TERMINAL_CLEANUP_GRACE_SECONDS", 0.0, raising=False)
    # Like the real registry, retain the result while resource teardown is live.
    monkeypatch.setattr(service_module, "cleanup_background_task", cleanup_requests.append)
    await service.run_once(now=service_module.datetime.now(service_module.UTC))
    workers = list(service._executions.values())
    try:
        with caplog.at_level(logging.WARNING, logger=service_module.__name__):
            await asyncio.wait_for(asyncio.gather(*workers), timeout=0.5)
        assert finalized.kwargs is not None
        assert finalized.kwargs["succeeded"] is False
        assert finalized.kwargs["error"] == "Execution timed out"
        assert not execution_done.is_set()
        assert registry.get("execution-1") is not None
        assert cleanup_requests == ["execution-1"]
        assert registry.forced == []
        assert "cleanup" in caplog.text.lower()
        assert not service._execution_ids
    finally:
        execution_done.set()
        await asyncio.gather(*workers, return_exceptions=True)
        registry.cleanup("execution-1")


def test_usage_keeps_each_models_tokens_and_cache_hits() -> None:
    unmetered = {"model_name": "unmetered", "count_call": 1, "usage_missing": 1, "total_tokens": 0}
    usage = service_module._usage(
        [
            unmetered,
            {"model_name": "provider-a", "input_tokens": 100, "output_tokens": 10, "total_tokens": 110, "cache_read_tokens": 70},
            {"model_name": None, "input_tokens": 5, "output_tokens": 1, "total_tokens": 6},
            {"model_name": "provider-a", "input_tokens": 20, "output_tokens": 2, "total_tokens": 22},
        ],
        "model-a",
    )
    assert usage == {
        "input_tokens": 125,
        "output_tokens": 13,
        "total_tokens": 138,
        "cache_read_tokens": 70,
        "by_model": {
            "provider-a": {"input_tokens": 120, "output_tokens": 12, "total_tokens": 132, "cache_read_tokens": 70},
            "model-a": {"input_tokens": 5, "output_tokens": 1, "total_tokens": 6},
        },
    }
    assert service_module._usage([], "model-a") is None
    assert service_module._usage([unmetered], "model-a") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["item", "continuation"])
async def test_stop_drains_work_registered_after_initial_snapshot(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    poller_entered = asyncio.Event()
    late_entered = asyncio.Event()
    late_cancelled = asyncio.Event()
    release_late = asyncio.Event()
    requested: list[str] = []

    service = SubagentBatchService(
        repository=SimpleNamespace(),
        config=SubagentBatchesConfig(),
        runtime_config=SubagentRuntimeConfig(),
    )

    async def late_work() -> None:
        late_entered.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            late_cancelled.set()
            await release_late.wait()
            raise

    late_task: asyncio.Task[None] | None = None

    async def poller_spawning_during_cancel() -> None:
        nonlocal late_task
        poller_entered.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            late_task = asyncio.create_task(late_work())
            if kind == "item":
                service._executions["late-item"] = late_task
                service._execution_ids["late-item"] = "late-exec"
            else:
                service._continuations["late-batch"] = late_task
            await asyncio.wait_for(late_entered.wait(), timeout=1)
            raise

    monkeypatch.setattr(service, "_run", poller_spawning_during_cancel)
    monkeypatch.setattr(service_module, "request_cancel_background_task", requested.append)

    await service.start()
    await asyncio.wait_for(poller_entered.wait(), timeout=1)

    stop_task = asyncio.create_task(service.stop())
    try:
        await asyncio.wait_for(late_cancelled.wait(), timeout=1)
        assert not stop_task.done()
        assert requested == (["late-exec"] if kind == "item" else [])
    finally:
        release_late.set()
        if late_task is not None and not late_cancelled.is_set():
            late_task.cancel()
        if late_task is not None:
            await asyncio.wait_for(asyncio.gather(late_task, return_exceptions=True), timeout=2)
        await asyncio.wait_for(stop_task, timeout=2)

    assert late_task is not None and late_task.cancelled()
    assert service._executions == {}
    assert service._execution_ids == {}
    assert service._continuations == {}


@pytest.mark.asyncio
async def test_check_acceptance_with_lease_drains_check_across_repeated_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()
    draining = asyncio.Event()
    release_drain = asyncio.Event()
    drained = asyncio.Event()

    async def slow_draining_check(*_args, **_kwargs):
        started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            draining.set()
            await release_drain.wait()
            drained.set()
            raise

    class _ValidLease:
        valid = True

        async def renew(self) -> bool:
            return True

    service = SubagentBatchService(
        repository=SimpleNamespace(),
        config=SubagentBatchesConfig(lease_seconds=30),
        runtime_config=SubagentRuntimeConfig(),
        app_config=SimpleNamespace(),
    )
    monkeypatch.setattr(service_module, "check_batch_acceptance", slow_draining_check)

    item = {"acceptance_criteria": ["file:../outputs/report.md exists"], "batch": {"id": "b1", "thread_id": "t1", "user_id": "u1"}}
    runner = asyncio.create_task(
        service._check_acceptance_with_lease(item, SimpleNamespace(bash_executions=None), SimpleNamespace(), _ValidLease())  # type: ignore[arg-type]
    )
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        runner.cancel()
        await asyncio.wait_for(draining.wait(), timeout=1)
        runner.cancel()
        await asyncio.sleep(0)
        assert not runner.done(), "acceptance check returned before sandbox offload finished draining"
        assert not drained.is_set()
    finally:
        release_drain.set()
        if not runner.cancelling() and not runner.done():
            runner.cancel()
        await asyncio.wait_for(asyncio.gather(runner, return_exceptions=True), timeout=1)
    assert runner.cancelled()
    assert drained.is_set()


@pytest.mark.asyncio
async def test_run_once_does_not_spawn_continuations_when_stop_starts_during_claim(monkeypatch: pytest.MonkeyPatch) -> None:
    claim_entered = asyncio.Event()
    release_claim = asyncio.Event()
    spawned: list[str] = []
    claim_items_called = False

    class _SlowContinuationClaimRepo:
        async def claim_continuations(self, **_kwargs):
            claim_entered.set()
            await release_claim.wait()
            return [{"id": "late-batch", "user_id": "user-1"}]

        async def claim_items(self, **_kwargs):
            nonlocal claim_items_called
            claim_items_called = True
            return []

    async def fake_dispatch(_batch):
        return {"status": "dispatched"}

    service = SubagentBatchService(
        repository=_SlowContinuationClaimRepo(),
        config=SubagentBatchesConfig(),
        runtime_config=SubagentRuntimeConfig(max_running=2),
        dispatch_continuation=fake_dispatch,
    )

    async def fake_continue(batch, owner):
        spawned.append(batch["id"])

    monkeypatch.setattr(service, "_continue_batch", fake_continue)

    poll_task = asyncio.create_task(service.run_once(now=service_module.datetime.now(service_module.UTC)))
    await asyncio.wait_for(claim_entered.wait(), timeout=1)

    stop_task = asyncio.create_task(service.stop())
    await asyncio.sleep(0)
    release_claim.set()

    await asyncio.wait_for(poll_task, timeout=1)
    await asyncio.wait_for(stop_task, timeout=1)
    await asyncio.sleep(0)

    assert spawned == []
    assert claim_items_called is False
    assert service._continuations == {}


@pytest.mark.asyncio
async def test_stop_cancels_each_tracked_task_only_once_so_its_cleanup_completes(monkeypatch: pytest.MonkeyPatch) -> None:
    poller_entered, item_entered, cleaning = asyncio.Event(), asyncio.Event(), asyncio.Event()
    finish_cleanup = asyncio.Event()
    cancellations = 0
    service = SubagentBatchService(repository=SimpleNamespace(), config=SubagentBatchesConfig(), runtime_config=SubagentRuntimeConfig())

    async def item_with_cleanup() -> None:
        nonlocal cancellations
        item_entered.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            cancellations += 1
            cleaning.set()
            try:
                await finish_cleanup.wait()
            except asyncio.CancelledError:
                cancellations += 1
            raise

    async def poller_outlasting_the_first_cancellation() -> None:
        poller_entered.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            await asyncio.wait_for(cleaning.wait(), timeout=2)
            raise

    monkeypatch.setattr(service, "_run", poller_outlasting_the_first_cancellation)
    await service.start()
    await asyncio.wait_for(poller_entered.wait(), timeout=2)
    item_task = asyncio.create_task(item_with_cleanup())
    service._executions["item-1"] = item_task
    await asyncio.wait_for(item_entered.wait(), timeout=2)
    poller = service._poller
    stop_task = asyncio.create_task(service.stop())
    try:
        await asyncio.wait_for(asyncio.wait({poller}), timeout=2)
        for _ in range(5):
            await asyncio.sleep(0)
        assert not stop_task.done()
        assert cancellations == 1
    finally:
        finish_cleanup.set()
        await asyncio.wait_for(stop_task, timeout=2)
    assert item_task.cancelled()
    assert cancellations == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("claim", ["claim_continuations", "claim_items"])
async def test_a_claim_that_fails_during_shutdown_is_reported_without_its_text(caplog, claim) -> None:
    held, finish = asyncio.Event(), asyncio.Event()
    repo = AsyncMock()
    repo.claim_continuations.return_value = []

    async def failing_claim(**_kwargs):
        held.set()
        await finish.wait()
        raise RuntimeError("private database detail")

    setattr(repo, claim, failing_claim)
    service = SubagentBatchService(repository=repo, config=SubagentBatchesConfig(), runtime_config=SubagentRuntimeConfig(), dispatch_continuation=AsyncMock())
    await service.start()
    await asyncio.wait_for(held.wait(), timeout=2)
    stop_task = asyncio.create_task(service.stop())
    await asyncio.wait_for(service._stop.wait(), timeout=2)
    with caplog.at_level(logging.WARNING, logger=service_module.__name__):
        finish.set()
        await asyncio.wait_for(stop_task, timeout=2)
    assert "A batch claim failed during shutdown (RuntimeError)" in caplog.text
    assert "private database detail" not in caplog.text


async def _assert_unstarted_item_requeued(repo, *, now: datetime) -> None:
    # A shutdown before launch must return the lease and leave the only attempt available.
    (item,) = await repo.list_items("batch-1", user_id="user-1")
    state = await item_state(get_session_factory(), item["id"])
    assert state["status"] == "queued"
    assert state["attempt"] == 0
    assert state["lease_owner"] is None
    assert state["lease_expires_at"] is None

    (reclaimed,) = await repo.claim_items(now=now + timedelta(seconds=60), lease_owner="worker-2", lease_seconds=30, limit=1)
    assert reclaimed["id"] == item["id"]
    assert reclaimed["attempt"] == 1


@pytest.fixture
def recorded_launches(monkeypatch):
    launched: list[str] = []

    class RecordingExecutor:
        def __init__(self, **_kwargs):
            pass

        def execute_async(self, _prompt, *, task_id):
            launched.append(task_id)
            pytest.fail("executor launched after shutdown")

    async def fake_run_assembly(fn, *args, **kwargs):
        return [] if fn.__name__ == "get_available_tools" else None

    monkeypatch.setattr(service_module, "run_assembly", fake_run_assembly)
    monkeypatch.setattr(service_module, "SubagentExecutor", RecordingExecutor)
    return launched


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_repository", ["sqlite"], indirect=True)
async def test_execute_leased_item_shutdown_fence_requeues_unstarted_sqlite_claim(batch_repository, recorded_launches) -> None:
    repo = batch_repository
    await create_batch(repo, count=1, max_live=1, max_running=1, max_attempts=1)
    t0 = datetime.now(UTC)
    claimed = await repo.claim_items(now=t0, lease_owner="worker-1", lease_seconds=30, limit=1)
    assert len(claimed) == 1
    item = claimed[0]

    class _StopDuringRenewLease:
        owner = "worker-1"
        valid = True
        owner_refused = False

        def __init__(self, svc: SubagentBatchService) -> None:
            self._svc = svc

        async def renew(self) -> bool:
            self._svc._stop.set()
            return True

    service = SubagentBatchService(
        repository=repo,
        config=SubagentBatchesConfig(lease_seconds=30),
        runtime_config=SubagentRuntimeConfig(),
        app_config=SimpleNamespace(models=[SimpleNamespace(name="test-model")]),
    )

    with pytest.raises(asyncio.CancelledError):
        await service._execute_leased_item(item, _StopDuringRenewLease(service))  # type: ignore[arg-type]

    assert recorded_launches == []
    await _assert_unstarted_item_requeued(repo, now=t0)


async def _stop_poller_after_claim_commit(service: SubagentBatchService) -> None:
    # Trigger poller cancellation before the committed claim returns to run_once.
    stop_task: asyncio.Task[None] | None = None
    stop_scheduled = asyncio.Event()

    def on_after_commit(_session) -> None:
        nonlocal stop_task
        if stop_task is None:
            stop_task = asyncio.create_task(service.stop())
            stop_scheduled.set()

    event.listen(Session, "after_commit", on_after_commit)
    try:
        await service.start()
        await asyncio.wait_for(stop_scheduled.wait(), timeout=2)
        assert stop_task is not None
        await asyncio.wait_for(stop_task, timeout=2)
    finally:
        event.remove(Session, "after_commit", on_after_commit)
        if stop_task is None or not stop_task.done():
            await asyncio.wait_for(service.stop(), timeout=2)


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_repository", ["sqlite"], indirect=True)
async def test_start_stop_after_commit_requeues_unstarted_sqlite_claims_preserving_attempt_budget(batch_repository, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = batch_repository
    await create_batch(repo, count=1, max_live=1, max_running=1, max_attempts=1)
    spawned: list[str] = []
    service = SubagentBatchService(
        repository=repo,
        config=SubagentBatchesConfig(lease_seconds=30, poll_interval_seconds=60),
        runtime_config=SubagentRuntimeConfig(max_running=1),
    )

    async def fake_execute(item, *, lease_owner):
        spawned.append(item["id"])

    monkeypatch.setattr(service, "_execute_item", fake_execute)

    await _stop_poller_after_claim_commit(service)
    assert spawned == []
    assert service._executions == {}
    await _assert_unstarted_item_requeued(repo, now=datetime.now(UTC))


@pytest.mark.asyncio
async def test_stop_before_first_item_turn_preserves_attempt(batch_repository) -> None:
    await create_batch(batch_repository, count=1, max_live=1, max_running=1, max_attempts=1)
    service = SubagentBatchService(repository=batch_repository, config=SubagentBatchesConfig(lease_seconds=30), runtime_config=SubagentRuntimeConfig())
    service._execute_item = AsyncMock(wraps=service._execute_item)
    now = datetime.now(UTC)
    await service.run_once(now=now)
    # Stop in this turn. Scheduling stop() separately would let the item start.
    await service.stop()
    service._execute_item.assert_called_once()
    service._execute_item.assert_not_awaited()
    await _assert_unstarted_item_requeued(batch_repository, now=now)


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_repository", ["sqlite"], indirect=True)
async def test_start_stop_after_commit_releases_unstarted_sqlite_continuation(batch_repository) -> None:
    repo = batch_repository
    dispatched: list[str] = []
    await create_batch(
        repo,
        count=1,
        max_live=1,
        max_running=1,
        max_attempts=1,
        continuation={"mode": "auto"},
    )
    claimed = await repo.claim_items(now=datetime.now(UTC), lease_owner="worker-0", lease_seconds=30, limit=1)
    assert len(claimed) == 1
    assert await finalize_item(repo, claimed[0]["id"], owner="worker-0", succeeded=True)

    async def fake_dispatch(batch):
        dispatched.append(batch["id"])
        return {"status": "dispatched"}

    service = SubagentBatchService(
        repository=repo,
        config=SubagentBatchesConfig(lease_seconds=30, poll_interval_seconds=60),
        runtime_config=SubagentRuntimeConfig(max_running=1),
        dispatch_continuation=fake_dispatch,
    )

    await _stop_poller_after_claim_commit(service)
    assert dispatched == []
    assert service._continuations == {}
    batch = await repo.get_batch("batch-1", user_id="user-1")
    assert batch is not None
    assert batch["continuation_status"] == "pending"


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_repository", ["sqlite"], indirect=True)
async def test_stop_drains_direct_run_once_claim_and_fences_stale_pass_across_restart(batch_repository, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = batch_repository
    await create_batch(repo, count=1, max_live=1, max_running=1, max_attempts=1)

    claim_committed = asyncio.Event()
    release_claim = asyncio.Event()
    real_claim_items = repo.claim_items
    spawned: list[str] = []

    async def slow_claim_items(**kwargs):
        claimed = await real_claim_items(**kwargs)
        claim_committed.set()
        await release_claim.wait()
        return claimed

    monkeypatch.setattr(repo, "claim_items", slow_claim_items)

    service = SubagentBatchService(
        repository=repo,
        config=SubagentBatchesConfig(lease_seconds=30, poll_interval_seconds=60),
        runtime_config=SubagentRuntimeConfig(max_running=1),
    )

    async def fake_execute(item, *, lease_owner):
        spawned.append(item["id"])

    monkeypatch.setattr(service, "_execute_item", fake_execute)

    t0 = datetime.now(UTC)
    poll_task = asyncio.create_task(service.run_once(now=t0))
    stop_task = None
    try:
        await asyncio.wait_for(claim_committed.wait(), timeout=2)
        stop_task = asyncio.create_task(service.stop())
        await asyncio.wait_for(service._stop.wait(), timeout=2)
        # Allow a cleanup that ignored the direct pass to finish before checking restart.
        await asyncio.sleep(0)
        assert not stop_task.done(), "stop() returned while direct run_once() claim was still active"
        with pytest.raises(RuntimeError, match="before stop completes"):
            await service.start()
    finally:
        release_claim.set()
        await asyncio.wait_for(poll_task, timeout=2)
        if stop_task is not None:
            await asyncio.wait_for(stop_task, timeout=2)

    assert spawned == []
    assert service._executions == {}

    await _assert_unstarted_item_requeued(repo, now=t0)


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_repository", ["sqlite"], indirect=True)
@pytest.mark.parametrize("block_on_call", [1, 2], ids=["lease_aenter", "prelaunch_renew"])
async def test_stop_while_prelaunch_lease_renew_blocked_requeues_unstarted_sqlite_claim(
    block_on_call: int,
    batch_repository,
    recorded_launches,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = batch_repository
    await create_batch(repo, count=1, max_live=1, max_running=1, max_attempts=1)
    t0 = datetime.now(UTC)
    claimed = await repo.claim_items(now=t0, lease_owner="worker-1", lease_seconds=30, limit=1)
    assert len(claimed) == 1
    item = claimed[0]

    renew_entered = asyncio.Event()
    renew_calls = 0
    real_renew = repo.renew_item_lease

    async def blocking_renew_item_lease(*args, **kwargs):
        nonlocal renew_calls
        renew_calls += 1
        if renew_calls == block_on_call:
            renew_entered.set()
            await asyncio.Future()
        return await real_renew(*args, **kwargs)

    monkeypatch.setattr(repo, "renew_item_lease", blocking_renew_item_lease)

    service = SubagentBatchService(
        repository=repo,
        config=SubagentBatchesConfig(lease_seconds=30),
        runtime_config=SubagentRuntimeConfig(),
        app_config=SimpleNamespace(models=[SimpleNamespace(name="test-model")]),
    )

    item_task = asyncio.create_task(service._execute_item(item, lease_owner="worker-1"))
    service._executions[item["id"]] = item_task

    try:
        await asyncio.wait_for(renew_entered.wait(), timeout=2)
    finally:
        await asyncio.wait_for(service.stop(), timeout=2)

    assert item_task.done()
    assert recorded_launches == []

    await _assert_unstarted_item_requeued(repo, now=t0)


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["refusal", "admission"])
async def test_shutdown_never_returns_a_refused_or_uncertain_claim(monkeypatch, stage):
    # A refusal awaiting persistence and a launch with no returned ID are
    # both outside the window where the worker may undo its claim.
    registry = _Registry()
    service, finalized = _running_item_service(monkeypatch, registry, mark_item_running=AsyncMock())
    service._repository.requeue_item_after_admission_failure = AsyncMock()
    if stage == "refusal":
        service._owner_access = AsyncMock(return_value=False)
        service._cancel_for_owner = AsyncMock(side_effect=asyncio.CancelledError)
    else:

        def launch(*args, **kwargs):
            raise asyncio.CancelledError

        monkeypatch.setattr(service_module.SubagentExecutor, "execute_async", launch)
    await service.run_once(now=datetime.now(UTC))
    (task,) = service._executions.values()
    with pytest.raises(asyncio.CancelledError):
        await task
    await service.stop()
    if stage == "refusal":
        service._cancel_for_owner.assert_awaited_once()
    service._repository.requeue_item_after_admission_failure.assert_not_awaited()
    assert finalized.kwargs is None


@pytest.mark.asyncio
async def test_cancelled_pass_drains_both_claims_without_releasing_unknown_scope():
    held, finish = asyncio.Event(), asyncio.Event()
    repo = AsyncMock()
    repo.claim_continuations.return_value = [{"id": "ordinary", "execution_spec": {}}, {"id": "unknown", "execution_spec": {"scope": None}}]

    async def claim_jobs(**kwargs):
        held.set()
        await finish.wait()
        return []

    service = SubagentBatchService(repository=repo, config=SubagentBatchesConfig(), runtime_config=SubagentRuntimeConfig(), claim_agent_jobs=claim_jobs, dispatch_continuation=AsyncMock())
    poll = asyncio.create_task(service.run_once(now=datetime.now(UTC)))
    try:
        await asyncio.wait_for(held.wait(), timeout=2)
        for _ in range(2):
            poll.cancel()
            await asyncio.sleep(0)
            assert not poll.done()
    finally:
        finish.set()
        await asyncio.gather(poll, return_exceptions=True)
        await service.stop()
    assert poll.cancelled()
    owner = repo.claim_continuations.await_args.kwargs["lease_owner"]
    repo.finish_continuation.assert_awaited_once_with("ordinary", lease_owner=owner, status="pending")
    repo.finish_bound_dispatch.assert_not_awaited()
    repo.claim_items.assert_not_awaited()
    service._dispatch_continuation.assert_not_awaited()


@pytest.mark.asyncio
async def test_shutdown_preserves_paid_attempt_and_pause_on_unstarted_retry(batch_repository, monkeypatch):
    repo = batch_repository
    await create_batch(repo, count=1, max_live=1, max_running=1, max_attempts=2)
    now = datetime.now(UTC)
    (item,) = await repo.claim_items(now=now, lease_owner="first", lease_seconds=30, limit=1)
    assert await repo.finalize_item(
        item["id"],
        lease_owner="first",
        succeeded=False,
        result=None,
        result_preview=None,
        result_truncated=False,
        error="incomplete",
        stop_reason=None,
        token_usage={"total_tokens": 12},
        model_name="model-a",
        completed_at=now,
    )
    before = await item_state(get_session_factory(), item["id"])
    assert before["attempt"] == 1 and before["token_usage"]["total_tokens"] == 12

    service = SubagentBatchService(repository=repo, config=SubagentBatchesConfig(), runtime_config=SubagentRuntimeConfig())
    held = asyncio.Event()

    async def hold_renew(*args, **kwargs):
        held.set()
        await asyncio.Future()

    monkeypatch.setattr(repo, "renew_item_lease", hold_renew)
    try:
        await service.run_once(now=now)
        await asyncio.wait_for(held.wait(), 2)
        assert await repo.pause_batch("batch-1", user_id="user-1")
    finally:
        await service.stop()

    after = await item_state(get_session_factory(), item["id"])
    assert after["attempt"] == before["attempt"]
    assert after["token_usage"] == before["token_usage"]
    assert after["status"] == "queued" and after["lease_owner"] is None and after["lease_expires_at"] is None
    assert (await repo.get_batch("batch-1", user_id="user-1"))["status"] == "paused"
    assert not await repo.claim_items(now=now, lease_owner="second", lease_seconds=30, limit=1)


@pytest.mark.asyncio
@pytest.mark.parametrize("shutdown", [False, True], ids=["mark-failed", "shutdown"])
async def test_guarded_running_batch_item_is_not_retryable_on_poller_exit(monkeypatch, isolated_assembly_pool, real_executor, shutdown):
    registry = _Registry()
    guarded = asyncio.Event()
    result = real_executor.SubagentResult("execution-1", "trace", real_executor.SubagentStatus.RUNNING)

    async def mark_item_running():
        context = real_executor._SubagentContext(result._stream_interrupted)
        context["stop_reason"] = "model_stream_interrupted"
        guarded.set()
        if shutdown:
            return True
        raise RuntimeError("mark failed")

    service, finalized = _running_item_service(monkeypatch, registry, mark_item_running=mark_item_running)
    registry.results["execution-1"] = result
    monkeypatch.setattr(service_module, "SubagentStatus", real_executor.SubagentStatus)
    await service.run_once(now=service_module.datetime.now(service_module.UTC))
    await asyncio.wait_for(guarded.wait(), timeout=2)
    if shutdown:
        await asyncio.wait_for(service.stop(), timeout=2)
    else:
        await asyncio.wait_for(asyncio.gather(*list(service._executions.values())), timeout=2)
    await _wait_until(lambda: not registry.results)
    assert finalized.kwargs is not None
    assert finalized.kwargs["stop_reason"] == "model_stream_interrupted"
    assert not finalized.kwargs["succeeded"]


@pytest.mark.asyncio
@pytest.mark.parametrize("exit_path", ["normal", "shutdown", "sibling-error"])
async def test_batch_timeout_keeps_interruption_signalled_before_execution_cleanup(monkeypatch, isolated_assembly_pool, real_executor, exit_path):
    registry = _Registry()
    result = real_executor.SubagentResult("execution-1", "trace", real_executor.SubagentStatus.RUNNING)

    async def mark_item_running():
        assert result.try_set_terminal(real_executor.SubagentStatus.TIMED_OUT, error="deadline")

        def close():
            context = real_executor._SubagentContext(result._stream_interrupted)
            context["stop_reason"] = "model_stream_interrupted"
            result.execution_done_event.set()

        asyncio.get_running_loop().call_later(0.025, close)
        if exit_path == "shutdown":
            raise asyncio.CancelledError
        if exit_path == "sibling-error":
            raise RuntimeError("mark failed")
        return True

    service, finalized = _running_item_service(monkeypatch, registry, mark_item_running=mark_item_running)
    registry.results["execution-1"] = result
    monkeypatch.setattr(service_module, "SubagentStatus", real_executor.SubagentStatus)
    await service.run_once(now=service_module.datetime.now(service_module.UTC))
    (done,) = await asyncio.wait_for(asyncio.gather(*list(service._executions.values()), return_exceptions=True), timeout=2)
    assert isinstance(done, asyncio.CancelledError) == (exit_path == "shutdown")
    assert result.status == real_executor.SubagentStatus.TIMED_OUT and result.stream_interrupted
    assert finalized.kwargs["succeeded"] is False
    if exit_path == "normal":
        assert finalized.kwargs["error"] == "deadline"
    assert finalized.kwargs["stop_reason"] == "model_stream_interrupted"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure,cleanup_error",
    [
        ("heartbeat", None),
        ("shutdown", None),
        ("partial-shutdown", None),
        ("partial-mark", None),
        ("acceptance", None),
        ("reassigned", None),
        ("cancelled", None),
        ("rollback", None),
        ("cancel-write", None),
        ("lost-reply", None),
        ("partial-shutdown", "rollback"),
        ("partial-mark", "rollback"),
        ("partial-mark", "cancel"),
    ],
)
async def test_interrupted_settlement_retains_the_original_lease_and_evidence(batch_repository, monkeypatch, real_executor, failure, cleanup_error):
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import event
    from test_batch_dependencies import claim, create

    from deerflow.subagents.batch_lease import BatchItemLease

    repo = batch_repository
    await create(repo, [{"key": "first", "prompt": "Write", "acceptance_criteria": ["file:report.txt"]}], execution_spec=_request().execution_spec, max_attempts=3)
    (item,) = await claim(repo)
    lease = BatchItemLease(repo, item_id=item["id"], owner="worker", seconds=120)
    registry = _Registry()
    result = real_executor.SubagentResult("execution-1", "trace", real_executor.SubagentStatus.RUNNING)
    mark = repo.mark_item_running
    settle = repo.finalize_item
    writes = []
    partial = failure in {"acceptance", "partial-shutdown", "partial-mark", "rollback", "cancel-write", "lost-reply"}

    def publish():
        context = real_executor._SubagentContext(result._stream_interrupted)
        context["stop_reason"] = "model_stream_interrupted"
        status = real_executor.SubagentStatus.COMPLETED if partial else real_executor.SubagentStatus.TIMED_OUT
        assert result.try_set_terminal(status, result="Partial", error=None if partial else "deadline", token_usage_records=[{"total_tokens": 11}])
        result.execution_done_event.set()
        if failure == "partial-shutdown":
            service._stop.set()

    async def running(*args, **kwargs):
        if failure == "partial-mark":
            if cleanup_error:
                assert await mark(*args, **kwargs)
            publish()
            raise RuntimeError("mark rolled back")
        assert await mark(*args, **kwargs)
        if failure == "partial-shutdown":
            asyncio.get_running_loop().call_soon(publish)
            return True
        publish()
        if failure == "acceptance" or not partial:
            monkeypatch.setattr(repo, "renew_item_lease", AsyncMock(side_effect=RuntimeError("renewal failed")))
            if failure != "acceptance":
                assert not await lease.renew()
            if failure == "shutdown":
                raise asyncio.CancelledError
            if failure == "cancelled":
                await repo.cancel_batch("batch", user_id="owner")
            if failure == "reassigned":
                (new_item,) = await repo.claim_items(now=datetime.now(UTC) + timedelta(days=1), lease_owner="new-owner", lease_seconds=120, limit=1)
                assert new_item["attempt"] == 2
        return True

    async def finish(item_id, **fields):
        writes.append(fields)
        if cleanup_error and len(writes) == 1:
            # Only the first cleanup write fails, after the real SQL updates.
            def fail_commit(session):
                session.flush()
                if cleanup_error == "cancel":
                    raise asyncio.CancelledError
                raise RuntimeError("cleanup settlement rolled back")

            session = repo._sf()
            event.listen(session.sync_session, "before_commit", fail_commit)
            with monkeypatch.context() as patch:
                patch.setattr(repo, "_sf", lambda: session)
                return await settle(item_id, **fields)
        if len(writes) == 1 and failure in {"rollback", "cancel-write", "lost-reply"}:
            if failure == "cancel-write":
                raise asyncio.CancelledError
            if failure == "lost-reply":
                assert await settle(item_id, **fields)
            raise RuntimeError("settlement failed")
        return await settle(item_id, **fields)

    service, _ = _running_item_service(monkeypatch, registry, mark_item_running=running)
    service._repository = repo
    registry.results["execution-1"] = result
    monkeypatch.setattr(service_module, "SubagentStatus", real_executor.SubagentStatus)
    monkeypatch.setattr(service_module, "check_batch_acceptance", AsyncMock(return_value=None))
    monkeypatch.setattr(repo, "mark_item_running", running)
    monkeypatch.setattr(repo, "finalize_item", finish)
    if failure in {"shutdown", "partial-shutdown", "cancel-write"} or cleanup_error == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await service._execute_leased_item(item, lease)
    else:
        await service._execute_leased_item(item, lease)

    (row,) = await repo.list_items("batch", user_id="owner", include_result=True)
    if failure in {"reassigned", "cancelled"}:
        assert row["result"] is row["result_preview"] is row["result_artifact"] is None
    if failure == "reassigned":
        assert (row["status"], row["attempt"], row["stop_reason"]) == ("leased", 2, None)
        return
    if failure == "cancelled":
        assert row["status"] == "cancelled"
        return
    assert not await claim(repo, now=datetime.now(UTC) + timedelta(days=1))
    assert (row["attempt"], row["stop_reason"], row["status"]) == (1, "model_stream_interrupted", "succeeded" if partial else "failed")
    assert row["token_usage"]["total_tokens"] == 11
    assert row["result"] == row["result_preview"] == "Partial"
    if failure in {"partial-shutdown", "partial-mark", "acceptance"}:
        service_module.check_batch_acceptance.assert_not_awaited()
    if cleanup_error or failure in {"rollback", "cancel-write", "lost-reply"}:
        assert len(writes) == 2 and writes[0] == writes[1]
        assert writes[0]["lease_owner"] == "worker"


@pytest_asyncio.fixture
async def finished_item(batch_repository, monkeypatch, real_executor):
    """An item whose agent has answered, with what is needed to settle it."""
    from test_batch_dependencies import claim, create

    from deerflow.subagents.batch_lease import BatchItemLease

    repo = batch_repository
    await create(repo, [{"key": "first", "prompt": "Write"}], execution_spec=_request().execution_spec, max_attempts=3)
    (item,) = await claim(repo)
    registry = _Registry()
    service, _ = _running_item_service(monkeypatch, registry, mark_item_running=None)
    service._repository = repo
    monkeypatch.setattr(service_module, "SubagentStatus", real_executor.SubagentStatus)

    async def settle(**answer):
        registry.results["execution-1"] = result = real_executor.SubagentResult("execution-1", "trace", real_executor.SubagentStatus.RUNNING)
        result.try_set_terminal(**answer)
        result.execution_done_event.set()
        await service._execute_leased_item(item, BatchItemLease(repo, item_id=item["id"], owner="worker", seconds=120))
        (row,) = await repo.list_items("batch", user_id="owner", include_result=True)
        return row, await claim(repo, now=datetime.now(UTC) + timedelta(days=1))

    return SimpleNamespace(repo=repo, settle=settle, status=real_executor.SubagentStatus)


@pytest.mark.asyncio
@pytest.mark.parametrize("ended", ["COMPLETED", "FAILED"])
async def test_a_nul_in_what_an_item_says_does_not_run_it_again(finished_item, ended):
    """Each run of an item is paid for, and PostgreSQL text cannot hold a NUL."""
    said = {"result": "one\x00two"} if ended == "COMPLETED" else {"error": "broken\x00 answer"}

    row, again = await finished_item.settle(status=finished_item.status[ended], **said)

    if ended == "COMPLETED":
        assert (row["status"], row["attempt"], row["error"], again) == ("succeeded", 1, None, [])
        assert row["result"] == row["result_preview"] == "onetwo"
    else:
        assert row["error"] == "broken answer"


@pytest.mark.asyncio
async def test_an_item_never_keeps_the_words_of_a_database(finished_item, monkeypatch):
    finalize, failures = finished_item.repo.finalize_item, [OperationalError("UPDATE private_table", {"prompt": "private words"}, RuntimeError("private host"))]

    async def refused_once(*args, **kwargs):
        if failures:
            raise failures.pop()
        return await finalize(*args, **kwargs)

    monkeypatch.setattr(finished_item.repo, "finalize_item", refused_once)

    row, _again = await finished_item.settle(status=finished_item.status.COMPLETED, result="done")

    assert row["error"] == "The database could not complete this."


@pytest.mark.asyncio
@pytest.mark.parametrize("exit_path", ["mark", "shutdown", "cancel-drain", "missing-first-read", "unguarded", "revoked"])
async def test_poller_exit_drains_running_worker_before_releasing_lease(batch_repository, monkeypatch, real_executor, exit_path):
    from datetime import UTC, datetime, timedelta

    from test_batch_dependencies import claim, create

    from deerflow.subagents.batch_lease import BatchItemLease

    repo = batch_repository
    await create(repo, [{"key": "first", "prompt": "Write"}], execution_spec=_request().execution_spec, max_attempts=3)
    (item,) = await claim(repo)
    lease = BatchItemLease(repo, item_id=item["id"], owner="worker", seconds=120)
    result = real_executor.SubagentResult("execution-1", "trace", real_executor.SubagentStatus.RUNNING)
    registry = _Registry()
    writes = []
    stopped = []
    finish = repo.finalize_item

    def complete():
        stopped.append(result.cancel_event.is_set())
        if exit_path != "unguarded":
            context = real_executor._SubagentContext(result._stream_interrupted)
            context["stop_reason"] = "model_stream_interrupted"
        assert result.try_set_terminal(real_executor.SubagentStatus.COMPLETED, result="Partial", token_usage_records=[{"total_tokens": 11}])
        result.execution_done_event.set()

    async def mark(*args, **kwargs):
        if exit_path == "revoked":
            await repo.cancel_batch("batch", user_id="owner")
            assert not await lease.renew()
        loop = asyncio.get_running_loop()
        loop.call_later(0.015, complete)
        if exit_path == "cancel-drain":
            loop.call_later(0.005, asyncio.current_task().cancel)
        if exit_path == "shutdown":
            raise asyncio.CancelledError
        raise RuntimeError("mark rolled back")

    async def finalize(item_id, **fields):
        writes.append(fields)
        await asyncio.sleep(0.03)
        return await finish(item_id, **fields)

    def cancel(execution_id):
        registry.cancelled.append(execution_id)
        result.cancel_event.set()

    service, _ = _running_item_service(monkeypatch, registry, mark_item_running=mark)
    service._repository = repo
    registry.results["execution-1"] = result
    monkeypatch.setattr(service_module, "SubagentStatus", real_executor.SubagentStatus)
    monkeypatch.setattr(service_module, "request_cancel_background_task", cancel)
    monkeypatch.setattr(repo, "mark_item_running", mark)
    monkeypatch.setattr(repo, "finalize_item", finalize)
    if exit_path == "missing-first-read":

        def first_read(execution_id):
            monkeypatch.setattr(service_module, "get_background_task_result", registry.get)
            asyncio.get_running_loop().call_later(0.015, complete)
            return None

        monkeypatch.setattr(service_module, "get_background_task_result", first_read)

    task = asyncio.create_task(service._execute_leased_item(item, lease))
    if exit_path in {"shutdown", "cancel-drain"}:
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 2)
    else:
        await asyncio.wait_for(task, 2)
    await _wait_until(lambda: not registry.results)
    if exit_path == "revoked":
        assert not writes
        return
    retried = await claim(repo, now=datetime.now(UTC) + timedelta(days=1))
    if exit_path == "unguarded":
        assert retried[0]["attempt"] == 2
    else:
        assert not retried
        (row,) = await repo.list_items("batch", user_id="owner", include_result=True)
        assert (row["attempt"], row["status"], row["stop_reason"]) == (1, "succeeded", "model_stream_interrupted")
        assert row["result"] == "Partial" and row["token_usage"]["total_tokens"] == 11
    assert stopped == [True]
    assert len(writes) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "owner,point",
    [
        ("refused", "lookup"),
        ("refused", "check"),
        ("refused", "drain"),
        ("allowed", "lookup"),
        ("allowed", "check"),
        ("cancelled", "check"),
    ],
)
async def test_shutdown_during_acceptance_keeps_the_owner_decision(batch_repository, monkeypatch, real_executor, owner, point):
    from datetime import UTC, datetime

    from test_batch_dependencies import create

    repo = batch_repository
    await create(repo, [{"key": "first", "prompt": "Write", "acceptance_criteria": ["file:report.txt"]}], execution_spec=_request().execution_spec, max_attempts=3)
    registry = _Registry()
    result = registry.results["execution-1"] = real_executor.SubagentResult("execution-1", "trace", real_executor.SubagentStatus.RUNNING)
    reached, never = asyncio.Event(), asyncio.Event()
    mark, settle, wait = repo.mark_item_running, repo.finalize_item, asyncio.wait
    writes = []
    lookups = 0

    async def running(*args, **kwargs):
        assert await mark(*args, **kwargs)
        real_executor._SubagentContext(result._stream_interrupted)["stop_reason"] = "model_stream_interrupted"
        assert result.try_set_terminal(real_executor.SubagentStatus.COMPLETED, result="Partial")
        result.execution_done_event.set()
        return True

    async def owner_access(_batch):
        # Before assembly, before launch, before the check, then during it.
        nonlocal lookups
        lookups += 1
        if lookups == 3 and (owner, point) == ("allowed", "lookup"):
            reached.set()
            await never.wait()
        return owner != "refused" or lookups < (3 if point == "lookup" else 4)

    async def check(*_args, **_kwargs):
        try:
            if owner != "refused":
                reached.set()
            await never.wait()
        except asyncio.CancelledError:
            if point == "drain":
                reached.set()
                await never.wait()
            raise

    async def hold_cancellation(*_args, **_kwargs):
        reached.set()
        await never.wait()

    async def supervise_now(tasks, *, timeout=None, **kwargs):
        # Reach the repeated owner lookup without waiting for its interval.
        return await wait(tasks, timeout=0 if timeout is not None and owner == "refused" else timeout, **kwargs)

    async def finish(item_id, **fields):
        writes.append(fields)
        return await settle(item_id, **fields)

    service, _ = _running_item_service(monkeypatch, registry, mark_item_running=running)
    service._repository = repo
    service._owner_access = owner_access
    registry.results["execution-1"] = result
    monkeypatch.setattr(service_module, "SubagentStatus", real_executor.SubagentStatus)
    monkeypatch.setattr(service_module, "request_cancel_background_task", registry.cancelled.append)
    monkeypatch.setattr(service_module, "check_batch_acceptance", check)
    monkeypatch.setattr(asyncio, "wait", supervise_now)
    monkeypatch.setattr(repo, "mark_item_running", running)
    monkeypatch.setattr(repo, "finalize_item", finish)
    if owner == "refused":
        monkeypatch.setattr(repo, "cancel_batch", hold_cancellation)

    await service.run_once(now=datetime.now(UTC))
    try:
        await asyncio.wait_for(reached.wait(), 10)
        if owner == "cancelled":
            assert await service.cancel_batch(batch_id="batch", user_id="owner")
    finally:
        stopping = asyncio.create_task(service.stop())
        if point == "drain":
            # Shutdown waits for the check's own cleanup instead of cancelling it twice.
            await asyncio.wait_for(service._stop.wait(), 10)
            assert not stopping.done()
            never.set()
        await asyncio.wait_for(stopping, 10)

    (row,) = await repo.list_items("batch", user_id="owner", include_result=True)
    if owner == "allowed":
        assert [write["succeeded"] for write in writes] == [True]
        assert (row["status"], row["result"], row["stop_reason"]) == ("succeeded", "Partial", "model_stream_interrupted")
        return
    if owner == "refused":
        assert not [write for write in writes if write["succeeded"]]
    assert (row["status"], row["result"], row["result_preview"]) == ("cancelled" if owner == "cancelled" else "running", None, None)


@pytest.mark.asyncio
async def test_owner_refusal_outlasts_an_uncertain_lease_renewal(monkeypatch):
    from deerflow.subagents.batch_lease import BatchItemLease

    registry = _Registry()

    async def mark():
        result = registry.results["execution-1"]
        result.status, result.result, result.stop_reason = FakeStatus.COMPLETED, "Partial", "model_stream_interrupted"
        return True

    service, finalized = _running_item_service(monkeypatch, registry, mark_item_running=mark)
    repo = service._repository
    lease = BatchItemLease(repo, item_id="item-1", owner="worker", seconds=120)
    # Allowed before assembly and before launch, then refused at acceptance.
    service._owner_access = AsyncMock(side_effect=[True, True, False])

    async def cancel(*_args, **_kwargs):
        # The heartbeat fails while the refusal is still being saved.
        monkeypatch.setattr(repo, "renew_item_lease", AsyncMock(side_effect=OSError("storage unavailable")))
        assert not await lease.renew()

    monkeypatch.setattr(repo, "cancel_batch", cancel, raising=False)
    (item,) = await repo.claim_items()
    await asyncio.wait_for(service._execute_leased_item({**item, "acceptance_criteria": ["file:report.txt"]}, lease), 10)
    assert lease.renewal_uncertain
    assert finalized.kwargs is None


@pytest.mark.asyncio
async def test_a_provider_outage_is_saved_when_the_lease_renewal_was_uncertain(monkeypatch):
    from deerflow.subagents.batch_lease import BatchItemLease

    registry = _Registry()
    done = asyncio.Event()
    done.set()

    async def mark():
        # The storage and the provider fail together, then only the storage recovers.
        monkeypatch.setattr(repo, "renew_item_lease", AsyncMock(side_effect=OSError("storage unavailable")))
        assert not await lease.renew()
        result = registry.results["execution-1"]
        result.status, result.error = FakeStatus.FAILED, "The provider is unavailable"
        result.provider_failure, result.before_tool_dispatch, result.execution_done_event = ProviderFailure.OUTAGE, True, done
        return True

    service, finalized = _running_item_service(monkeypatch, registry, mark_item_running=mark)
    repo = service._repository
    lease = BatchItemLease(repo, item_id="item-1", owner="worker", seconds=120)
    (item,) = await repo.claim_items()
    await asyncio.wait_for(service._execute_leased_item(item, lease), 10)
    assert lease.renewal_uncertain
    assert (finalized.kwargs["provider_failure"], finalized.kwargs["before_tool_dispatch"]) == ("outage", True)


@pytest.mark.asyncio
@pytest.mark.parametrize("mark_failed,interrupted,expected_writes", [(True, False, 1), (True, True, 2), (False, True, 2)])
async def test_failed_settlement_has_one_shared_retry_budget(monkeypatch, mark_failed, interrupted, expected_writes):
    registry = _Registry()

    async def mark():
        result = registry.results["execution-1"]
        result.status = FakeStatus.COMPLETED
        result.result = "Partial"
        result.stop_reason = "model_stream_interrupted" if interrupted else None
        if mark_failed:
            raise RuntimeError("mark failed")
        return True

    service, _ = _running_item_service(monkeypatch, registry, mark_item_running=mark)
    writes = AsyncMock(side_effect=RuntimeError("storage unavailable"))
    monkeypatch.setattr(service._repository, "finalize_item", writes)
    await service.run_once(now=service_module.datetime.now(service_module.UTC))
    with pytest.raises(RuntimeError, match="storage unavailable"):
        await asyncio.gather(*list(service._executions.values()))
    assert writes.await_count == expected_writes
    if interrupted:
        assert writes.await_args_list[0] == writes.await_args_list[1]
