"""Runs endpoints — create, stream, wait, cancel.

Implements the LangGraph Platform runs API on top of
:class:`deerflow.agents.runs.RunManager` and
:class:`deerflow.agents.stream_bridge.StreamBridge`.

SSE format is aligned with the LangGraph Platform protocol so that
the ``useStream`` React hook from ``@langchain/langgraph-sdk/react``
works without modification.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import stat
import uuid
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from langchain_core.messages import BaseMessage
from pydantic import BaseModel, Field, PrivateAttr
from pydantic.json_schema import SkipJsonSchema
from starlette.background import BackgroundTask

from app.gateway.agent_conversations import require_conversation
from app.gateway.artifact_archive import ArtifactArchiveError, ArtifactArchiveResult, build_artifact_archive
from app.gateway.auth_disabled import AUTH_SOURCE_INTERNAL
from app.gateway.authz import require_cancel_permission_if, require_permission
from app.gateway.channel_execution import ChannelExecutionProofError
from app.gateway.channel_execution_reads import (
    ChannelReadDenied,
    ChannelReadMissing,
    channel_lookup_unavailable,
    channel_read_headers,
    channel_read_scope,
    strict_channel_read,
    validate_channel_messages,
    validate_channel_record,
    validate_channel_run_errors,
)
from app.gateway.checkpoint_lineage import (
    CheckpointLineageError,
    CheckpointLineageTimeoutError,
    CheckpointParentMissingError,
    checkpoint_configurable,
    checkpoint_messages,
    find_checkpoint_before_message_chronologically,
    find_replay_checkpoint_before_message,
    history_parent_index,
    is_duration_only_checkpoint,
    parent_from_history_index,
    replay_lineage_timeout_http_error,
    resolve_history_versions,
    resolve_stamp_candidate_versions,
)
from app.gateway.checkpoint_mode_errors import (
    CHECKPOINT_MODE_ERRORS as _CHECKPOINT_MODE_ERRORS,
)
from app.gateway.checkpoint_mode_errors import (
    checkpoint_mode_http_error as _checkpoint_mode_http_error,
)
from app.gateway.context_usage import build_context_usage
from app.gateway.conversation_reader import (
    default_history_hidden_run_ids as _default_history_hidden_run_ids,
)
from app.gateway.conversation_reader import (
    read_visible_message_page,
)
from app.gateway.conversation_reader import (
    scan_visible_thread_messages as _scan_visible_thread_messages,
)
from app.gateway.cut_waits import CUT_WAIT_RESPONSE, waits_for
from app.gateway.deps import get_current_user, get_feedback_repo, get_run_event_store, get_run_manager, get_run_store, get_stream_bridge, is_admin_user
from app.gateway.hidden_context import administrator_session, hide_context
from app.gateway.internal_auth import INTERNAL_SYSTEM_ROLE, get_trusted_internal_owner_user_id
from app.gateway.message_senders import require_own_turn
from app.gateway.message_times import stored_time
from app.gateway.pagination import trim_run_message_page
from app.gateway.refusals import SynthUnavailable
from app.gateway.run_inputs import RunInputRequest, change_run_input, list_thread_inputs, submit_http_run_input
from app.gateway.run_models import RunCreateRequest
from app.gateway.sender_kinds import stored_sender_kind
from app.gateway.services import (
    build_thread_checkpoint_state_accessor,
    read_wait_run_result,
    retired_memory_stream_frame,
    sse_consumer,
    start_run,
    start_run_reporting_reuse,
    wait_for_run_completion,
)
from app.gateway.sse_headers import sse_response_headers
from app.gateway.utils import sanitize_log_param
from deerflow.access import channel_execution as channel_access
from deerflow.access import conversations as conversations_access
from deerflow.agent_instances import areas
from deerflow.agent_instances.contract import AgentDenied, ResidentFilesBusy
from deerflow.agent_instances.conversations import AgentExecution
from deerflow.agents.human_input import extract_unanswered_human_input_request, read_human_input_response
from deerflow.agents.middlewares.dynamic_context_middleware import strip_injected_user_message_id_suffix
from deerflow.authz.sandbox_authz import safe_app_config_async
from deerflow.config.paths import get_paths, make_safe_user_id
from deerflow.runtime import CancelOutcome, ConflictError, RunManager, RunRecord, RunStatus, StreamBridge, ThreadOperationKind
from deerflow.runtime.events.message_identity import message_identity
from deerflow.runtime.goal import is_active_goal
from deerflow.runtime.runs import RollbackRejection
from deerflow.runtime.runs.capture_io import run_capture_io
from deerflow.runtime.runs.schemas import MODEL_STREAM_INTERRUPTED_STOP_REASON
from deerflow.runtime.runs.store.base import format_run_cursor_created_at, normalize_run_created_at_iso
from deerflow.runtime.secret_context import redact_config_secrets, redact_metadata_secrets
from deerflow.runtime.user_context import get_effective_user_id
from deerflow.sandbox.exceptions import SandboxAuthorizationError
from deerflow.spaces.contract import InvalidPrincipal, SpaceConflict, SpaceDenied
from deerflow.spaces.filesystem import FilesystemUnavailable
from deerflow.spaces.service import SpaceOperationPending
from deerflow.utils.file_io import await_drained
from deerflow.utils.llm_text import strip_leading_think_blocks
from deerflow.utils.messages import ORIGINAL_USER_CONTENT_KEY, get_original_user_content_text, message_to_text, prompt_block_text, replace_content_blocks_text, resolve_original_user_content, without_imported_history
from deerflow.utils.thread_id import ThreadId
from deerflow.workspace_changes import get_workspace_changes_response

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/threads", tags=["runs"])


@router.post(
    "/{thread_id}/runs/{run_id}/inputs",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": RunInputRequest.model_json_schema()},
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["input", "files"],
                        "properties": {
                            "input": {"type": "string", "description": "JSON input with mode set to queue"},
                            "files": {"type": "array", "items": {"type": "string", "format": "binary"}},
                        },
                    },
                },
            },
        },
    },
)
@require_permission("runs", "create", owner_check=True, require_existing=True)
async def create_run_input(thread_id: ThreadId, run_id: str, request: Request):
    return await submit_http_run_input(thread_id, run_id, request)


@router.get("/{thread_id}/inputs")
@require_permission("threads", "read", owner_check=True, require_existing=True)
async def get_thread_inputs(thread_id: ThreadId, request: Request):
    return await list_thread_inputs(thread_id, request)


@router.delete("/{thread_id}/runs/{run_id}/inputs/{input_id}")
@require_permission("runs", "cancel", owner_check=True, require_existing=True)
async def remove_run_input(thread_id: ThreadId, run_id: str, input_id: str, request: Request):
    return await change_run_input(thread_id, run_id, input_id, request)


@router.post("/{thread_id}/runs/{run_id}/inputs/{input_id}/retry")
@require_permission("runs", "create", owner_check=True, require_existing=True)
async def retry_run_input(thread_id: ThreadId, run_id: str, input_id: str, request: Request):
    return await change_run_input(thread_id, run_id, input_id, request, retry=True)


REGENERATE_HISTORY_SCAN_LIMIT = 200
REGENERATE_RUN_FALLBACK_LIMIT = 10
REGENERATE_RUN_RAW_LIMIT = 50
# Doubled to keep ~200 effective checkpoints when duration-only checkpoints
# (one per successful run in steady state) consume roughly half of history.
REGENERATE_HISTORY_RAW_SCAN_LIMIT = REGENERATE_HISTORY_SCAN_LIMIT * 2
THREAD_MESSAGE_PAGE_SCAN_BATCH = 201
_artifact_archive_slots = asyncio.Semaphore(4)
_MISSING_REGENERATE_BASE_DETAIL = "Could not find an addressable checkpoint before the target user message"
_UNSAFE_REGENERATE_LINEAGE_DETAIL = "Could not safely resolve the checkpoint before the target user message"
THREAD_MESSAGE_LEGACY_SCAN_BATCH = 201
MAX_EVENT_TYPE_FILTERS = 100
# The most ``run.error`` events a chat app's strict read returns: one per chain an escaping error passed through.
CHANNEL_RUN_ERROR_LIMIT = 64
_LEGACY_IDEMPOTENCY_REQUEST_KEY = "idempotency_request"


IdempotencyKeyHeader = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        max_length=255,
        description="Retry key for idempotent run admission within this thread",
    ),
]


def _scope_http_run_idempotency_key(request: Request, thread_id: str, key: str | None, *, channel_execution: bool = False) -> str | None:
    """Namespace a caller key for the process-wide run idempotency index.

    Browser and API keys are scoped by owner and thread. A trusted internal
    caller's key is scoped by owner only: the IM channel manager derives it
    from the provider message, and a redelivery may be requested on another
    thread once ``/new`` rebound the conversation; it must then meet the run
    admitted for the first delivery (a 409) instead of starting a second one.

    A managed channel execution (``channel_execution`` on the request, or the
    channel idempotency lookup) keeps the owner-and-thread ``http-run:`` scope:
    a turn admitted before the ``internal-run:`` scope existed is stored under
    it, and a retry after the upgrade must still find that run instead of
    admitting a second one.
    """
    if not isinstance(key, str):
        return None
    key = key.strip()
    if not key:
        raise HTTPException(status_code=422, detail="Idempotency-Key must not be blank")
    owner_id = get_trusted_internal_owner_user_id(request)
    user = getattr(request.state, "user", None)
    if owner_id is None:
        user_id = getattr(user, "id", None)
        owner_id = str(user_id) if user_id is not None else get_effective_user_id()
    if not channel_execution and getattr(user, "system_role", None) == INTERNAL_SYSTEM_ROLE:
        return "internal-run:" + hashlib.sha256(f"{owner_id}\0{key}".encode()).hexdigest()
    digest = hashlib.sha256(f"{owner_id}\0{thread_id}\0{key}".encode()).hexdigest()
    return f"http-run:{digest}"


async def _refresh_store_backed_run(run_mgr: Any, record: Any) -> Any:
    """Overlay durable status/error/stop reason onto a hydrated store-only record."""
    if not getattr(record, "store_only", False):
        return record
    store = getattr(run_mgr, "_store", None)
    get = getattr(store, "get", None)
    if get is None:
        return record
    try:
        row = get(record.run_id)
        if hasattr(row, "__await__"):
            row = await row
    except Exception:
        logger.exception("Failed to refresh store-backed run %s", getattr(record, "run_id", None))
        return record
    if not isinstance(row, dict):
        return record
    raw_status = row.get("status")
    if raw_status:
        try:
            record.status = RunStatus(raw_status)
        except ValueError:
            pass
    if "error" in row:
        record.error = row.get("error")
    if "stop_reason" in row:
        record.stop_reason = row.get("stop_reason")
    return record


def _is_duration_only_checkpoint(checkpoint_tuple: Any, history_index: dict[tuple[str, str, str], Any], versions=None, parent_versions=None) -> bool:
    return is_duration_only_checkpoint(checkpoint_tuple, parent=parent_from_history_index(checkpoint_tuple, history_index), versions=versions, parent_versions=parent_versions)


def compute_run_durations(runs) -> dict[str, int]:
    """Map run_id -> duration in seconds from run timestamps."""
    from datetime import datetime

    durations: dict[str, int] = {}
    for r in runs:
        if r.created_at and r.updated_at:
            try:
                created = datetime.fromisoformat(r.created_at.replace("Z", "+00:00"))
                updated = datetime.fromisoformat(r.updated_at.replace("Z", "+00:00"))
                # Note: updated_at - created_at represents the row's total lifetime,
                # which can slightly overshoot the actual AI turn end if the row is mutated later.
                durations[r.run_id] = int((updated - created).total_seconds())
            except Exception:
                logger.warning("Failed to parse timestamps for run %s", r.run_id, exc_info=True)
    return durations


TurnOutcome = Literal["finished", "stopped", "interrupted", "running"]


def compute_turn_outcomes(runs) -> dict[str, TurnOutcome]:
    outcomes: dict[str, TurnOutcome] = {}
    for run in runs:
        if run.status in (RunStatus.pending, RunStatus.running):
            outcome = "running"
        elif run.status == RunStatus.interrupted and run.stop_reason is None and run.cancel_actor_kind in {"requester", "manager"}:
            outcome = "stopped"
        elif run.status in (RunStatus.error, RunStatus.timeout, RunStatus.interrupted) or getattr(run, "stop_reason", None) == MODEL_STREAM_INTERRUPTED_STOP_REASON:
            outcome = "interrupted"
        else:
            outcome = "finished"
        outcomes[run.run_id] = outcome
    return outcomes


def stamp_turn_duration_on_last_ai(messages, run_durations: dict[str, int], *, run_outcomes: Mapping[str, TurnOutcome] | None = None, thread_id: str | None = None) -> None:
    """Attach run outcome and finished duration to its final visible AI message.

    ``turn_duration`` is the run's wall-clock lifetime (``compute_run_durations``),
    not model thinking time — it belongs to the run, not to individual messages.
    Stamping every AI message made the UI repeat the same number once per
    message and let tool-wait time read as thinking latency (#4152).
    Middleware-caller messages (e.g. title generation) are skipped so the badge
    lands on the assistant's actual final answer.

    Accepts both message shapes that carry ``run_id``: event-store rows, which
    wrap the message payload in a ``content`` dict, and flat serialized
    checkpoint messages (``/history``), where the payload is the row itself.

    The middleware skip is only effective on the event-store shape: checkpoint
    messages replayed on ``/history`` never carry ``metadata.caller`` (they are
    plain serialized LangChain messages), so this skip is inert there. That is
    not a gap in practice — middleware writes (e.g. title generation) go to
    thread metadata, not the ``messages`` channel, so no middleware message
    reaches a checkpoint's ``messages`` list to begin with.
    """
    run_outcomes = run_outcomes or {}
    stamped: set[str] = set()
    for msg in reversed(messages):
        rid = msg.get("run_id")
        if not rid or rid in stamped:
            continue
        content = msg.get("content")
        payload = content if isinstance(content, dict) else msg
        metadata = msg.get("metadata")
        if metadata is None:
            metadata = {}
        elif not isinstance(metadata, Mapping):
            logger.warning(
                "Ignoring malformed event metadata for thread %s at row seq %s: expected a mapping, got %s",
                sanitize_log_param(thread_id or "<unknown>"),
                msg.get("seq", "<unknown>"),
                type(metadata).__name__,
            )
            metadata = {}
        is_middleware = str(metadata.get("caller", "")).startswith("middleware:")
        if payload.get("type") == "ai" and not is_middleware:
            raw_additional_kwargs = payload.get("additional_kwargs")
            if raw_additional_kwargs is None:
                additional_kwargs: dict[str, Any] = {}
            elif isinstance(raw_additional_kwargs, Mapping):
                # A Mapping is not necessarily mutable (for example, a
                # MappingProxyType from a serializer), so copy it before
                # attaching the duration.
                additional_kwargs = dict(raw_additional_kwargs)
            else:
                logger.warning(
                    "Ignoring malformed message additional_kwargs for thread %s at row seq %s: expected a mapping, got %s",
                    sanitize_log_param(thread_id or "<unknown>"),
                    msg.get("seq", "<unknown>"),
                    type(raw_additional_kwargs).__name__,
                )
                additional_kwargs = {}
            payload["additional_kwargs"] = additional_kwargs
            outcome = run_outcomes.get(rid, "finished")
            additional_kwargs["turn_outcome"] = outcome
            if outcome == "finished" and rid in run_durations:
                additional_kwargs["turn_duration"] = run_durations[rid]
            elif outcome != "finished":
                additional_kwargs.pop("turn_duration", None)
            stamped.add(rid)


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class RegeneratePrepareRequest(BaseModel):
    message_id: str = Field(..., min_length=1, description="Assistant message id to regenerate")


class ResendRequest(BaseModel):
    message_id: str = Field(min_length=1, max_length=512)


class ResendInput(BaseModel):
    text: str
    files: list[dict[str, Any]]
    knowledge_scope: dict[str, Any] | None
    #: Which new-chat row the message answered.
    # Left out of the description and, without a value, of the answer: both stay as released.
    starter: SkipJsonSchema[str | None] = Field(default=None, exclude_if=lambda value: value is None)
    # For admission in this process, which takes the time from here and never from a request.
    _accepted_at: str | None = PrivateAttr(default=None)
    _sender_kind: str | None = PrivateAttr(default=None)

    @property
    def accepted_at(self) -> str | None:
        """When the message was accepted, if that is known."""
        return self._accepted_at

    @property
    def sender_kind(self) -> str | None:
        """Who sent the original, for the run that sends it again. Never serialized."""
        return self._sender_kind


class RegeneratePrepareResponse(BaseModel):
    input: dict[str, Any]
    checkpoint: dict[str, Any]
    metadata: dict[str, Any]
    target_run_id: str


class EditRegeneratePrepareRequest(BaseModel):
    human_message_id: str = Field(..., min_length=1, description="Source human message id to edit and rerun")
    replacement_text: str = Field(..., min_length=1, description="Replacement user-visible text")


class EditRegeneratePrepareResponse(RegeneratePrepareResponse):
    replacement_human_message_id: str
    source_message_ids: list[str]


class ThreadMessagesPageResponse(BaseModel):
    data: list[dict[str, Any]]
    has_more: bool
    next_before_seq: int | None = None


class AnswerRoute(BaseModel):
    message_id: str
    row: str
    key_kind: str
    model_provider: str | None


class RunResponse(BaseModel):
    model_record: dict[str, Any] | None = None
    answers: list[AnswerRoute] | None = Field(default=None, exclude_if=lambda value: value is None)
    run_id: str
    thread_id: str
    assistant_id: str | None = None
    status: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    kwargs: dict[str, Any] = Field(default_factory=dict)
    multitask_strategy: str = "reject"
    created_at: str = ""
    updated_at: str = ""
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_tokens: int = 0
    llm_call_count: int = 0
    lead_agent_tokens: int = 0
    subagent_tokens: int = 0
    middleware_tokens: int = 0
    message_count: int = 0
    stop_reason: str | None = None


class ThreadRunsPageResponse(BaseModel):
    data: list[RunResponse]
    has_more: bool
    next_before_created_at: str | None = None
    next_before_run_id: str | None = None


class ArtifactArchiveManifestResponse(BaseModel):
    file_count: int


class ThreadTokenUsageModelBreakdown(BaseModel):
    tokens: int = 0
    runs: int = Field(
        default=0,
        description="Number of runs in which this model appeared; counts are non-exclusive for runs that used multiple models.",
    )


class ThreadTokenUsageCallerBreakdown(BaseModel):
    lead_agent: int = 0
    subagent: int = 0
    middleware: int = 0


class ThreadContextUsage(BaseModel):
    token_count: int = 0
    max_context_tokens: int | None = None
    percentage: float | None = None


class ThreadTokenUsageResponse(BaseModel):
    thread_id: str
    total_tokens: int = 0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_runs: int = 0
    total_batch_items: int = Field(
        default=0,
        description="Subagent batch items whose stored token usage is included in the totals, by_model and by_caller.subagent (they are not runs).",
    )
    by_model: dict[str, ThreadTokenUsageModelBreakdown] = Field(default_factory=dict)
    by_caller: ThreadTokenUsageCallerBreakdown = Field(default_factory=ThreadTokenUsageCallerBreakdown)
    context_usage: ThreadContextUsage | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def require_cancel_permission_when_action(request: Request, action: str | None) -> None:
    """Conditionally require ``runs:cancel`` for cancel-then-stream requests.

    ``stream_existing_run`` is gated at ``runs:read`` so action-less stream
    joins keep working with read-only credentials, but its ``action`` branch
    cancels the run — a separate permission. A read-only PAT (or any read-only
    credential) must not reach the cancel path, and decorators cannot express
    query-parameter-conditional permissions, so the check lives here. See
    ``authz.require_cancel_permission_if`` — the shared primitive for every
    request dimension that carries cancel capability.
    """
    require_cancel_permission_if(request, action is not None)


def _cancel_conflict_detail(run_id: str, record: RunRecord, action: str, outcome: CancelOutcome | RollbackRejection) -> str:
    if outcome == RollbackRejection.executor_unavailable:
        return f"Run {run_id} has an accepted rollback but its executor's lease has expired or is missing. Rollback is no longer available."
    if outcome == RollbackRejection.no_executor:
        return f"Run {run_id} has no live executor. Rollback is no longer available."
    if outcome == RollbackRejection.not_accepted:
        return f"Run {run_id} has a cancellation request without an accepted rollback. Rollback is no longer possible."
    if outcome == CancelOutcome.unknown:
        return f"Could not confirm whether {action} was accepted for run {run_id}. Check the run and thread state before retrying."
    if record.status in (RunStatus.pending, RunStatus.running):
        return f"Run {run_id} is not active on this worker and cannot be cancelled"
    return f"Run {run_id} is not cancellable (status: {record.status.value})"


def _compute_retry_after(lease_expires_at: str | None, grace_seconds: int) -> int | None:
    """Return seconds until the lease expires + grace, for ``Retry-After``.

    Returns ``None`` when the lease is NULL or unparseable so the caller
    can decide whether to send a generic 409 without the header.

    The ``max(1, ...)`` floor means a lease just about to expire yields
    ``Retry-After: 1``.  This is a lower bound, not a recommended poll
    interval — clients that honour this header should apply minimum
    backoff / jitter rather than retrying every second.
    """
    if lease_expires_at is None:
        return None
    try:
        dt = datetime.fromisoformat(lease_expires_at)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
    except (ValueError, TypeError):
        return None
    remaining = (dt - datetime.now(UTC)).total_seconds() + grace_seconds
    return max(1, int(remaining))


async def _raise_lease_valid_elsewhere(
    run_id: str,
    run_mgr,  # RunManager (avoid import for testability)
    record: RunRecord,
) -> None:
    """Re-fetch the lease and raise HTTP 409 + Retry-After.

    ``record.lease_expires_at`` may be stale (fetched at request start while
    the owner renewed between our read and the conditional UPDATE). Re-read
    from the store to get the fresh value so ``Retry-After`` is accurate.
    """
    fresh = await run_mgr.get(run_id)
    if fresh is not None:
        record = fresh
    retry_after = _compute_retry_after(record.lease_expires_at, run_mgr.grace_seconds)
    headers: dict[str, str] = {}
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    raise HTTPException(
        status_code=409,
        detail=f"Run {run_id} is active on another worker; retry after lease expiry.",
        headers=headers,
    )


def _record_to_response(record: RunRecord, *, administrator: bool = False) -> RunResponse:
    from deerflow.models.call_failures import visible_model_record

    kwargs = dict(record.kwargs or {})
    kwargs.pop("queued_input_stage", None)
    kwargs.pop("queued_input_request_hash", None)
    legacy_idempotency_request = kwargs.pop(_LEGACY_IDEMPOTENCY_REQUEST_KEY, None)
    if isinstance(legacy_idempotency_request, dict) and legacy_idempotency_request.get("kind") == "resume":
        # Readers may outlive rows written by the pre-0034 rolling-upgrade
        # fence. Keep its private digest and synthetic input out of every
        # public run response; new writers use the dedicated ORM column.
        kwargs["input"] = None
    if "config" in kwargs:
        kwargs["config"] = redact_config_secrets(kwargs["config"])

    return RunResponse(
        model_record=record.model_record if administrator else visible_model_record(record.model_record),
        run_id=record.run_id,
        thread_id=record.thread_id,
        assistant_id=record.assistant_id,
        status=record.status.value,
        metadata=redact_metadata_secrets(record.metadata),
        kwargs=kwargs,
        multitask_strategy=record.multitask_strategy,
        created_at=record.created_at,
        updated_at=record.updated_at,
        total_input_tokens=record.total_input_tokens,
        total_output_tokens=record.total_output_tokens,
        total_tokens=record.total_tokens,
        llm_call_count=record.llm_call_count,
        lead_agent_tokens=record.lead_agent_tokens,
        subagent_tokens=record.subagent_tokens,
        middleware_tokens=record.middleware_tokens,
        message_count=record.message_count,
        stop_reason=record.stop_reason,
    )


async def _run_responses(request: Request, records: list[RunRecord]) -> list[RunResponse]:
    """Batch the additional lookup only for readers allowed to see routing details."""
    ids = [record.run_id for record in records if record.model_record is not None]
    administrator = bool(ids) and await is_admin_user(request)
    responses = [_record_to_response(record, administrator=administrator) for record in records]
    if administrator:
        details = await get_run_store(request).answer_history(ids)
        for item in responses:
            if item.model_record is not None:
                item.answers = [AnswerRoute(**row) for row in details.get(item.run_id, ())]
    return responses


def _message_id(message: Any) -> str | None:
    value = getattr(message, "id", None)
    if value is None and isinstance(message, dict):
        value = message.get("id")
    return str(value) if value else None


def _message_type(message: Any) -> str | None:
    value = getattr(message, "type", None)
    if value is None and isinstance(message, dict):
        value = message.get("type") or message.get("role")
    if value == "assistant":
        return "ai"
    return str(value) if value else None


def _message_name(message: Any) -> str | None:
    value = getattr(message, "name", None)
    if value is None and isinstance(message, dict):
        value = message.get("name")
    return str(value) if value else None


def _message_content(message: Any) -> Any:
    if isinstance(message, dict):
        return message.get("content")
    return getattr(message, "content", None)


def _message_text(message: Any) -> str:
    return message_to_text(message)


def _message_additional_kwargs(message: Any) -> dict[str, Any]:
    value = getattr(message, "additional_kwargs", None)
    if value is None and isinstance(message, dict):
        value = message.get("additional_kwargs")
    return dict(value or {}) if isinstance(value, dict) else {}


def _message_tool_calls(message: Any) -> list[Any]:
    value = getattr(message, "tool_calls", None)
    if value is None and isinstance(message, dict):
        value = message.get("tool_calls")
    if value is None:
        value = _message_additional_kwargs(message).get("tool_calls")
    return list(value) if isinstance(value, list) else []


def _is_hidden_or_control_message(message: Any) -> bool:
    message_type = _message_type(message)
    additional_kwargs = _message_additional_kwargs(message)
    return message_type == "remove" or _message_name(message) == "summary" or additional_kwargs.get("hide_from_ui") is True


def _is_visible_human_message(message: Any) -> bool:
    return _message_type(message) == "human" and not _is_hidden_or_control_message(message)


def _is_regenerate_human_message(message: Any) -> bool:
    """Return whether a human message is valid input for regenerate replay.

    Human-input card replies are intentionally hidden from the transcript, but
    they are still confirmed user input. Only the structured response protocol
    distinguishes them from summaries, goal continuations, and other hidden
    control messages.
    """
    if _message_type(message) != "human" or _message_name(message) == "summary":
        return False
    additional_kwargs = _message_additional_kwargs(message)
    if additional_kwargs.get("hide_from_ui") is True:
        return read_human_input_response(additional_kwargs) is not None
    return True


def _is_visible_ai_message(message: Any) -> bool:
    return _message_type(message) == "ai" and not _is_hidden_or_control_message(message)


def _checkpoint_messages(snapshot: Any) -> list[Any]:
    return checkpoint_messages(snapshot)


def _checkpoint_values(snapshot: Any) -> dict[str, Any]:
    values = getattr(snapshot, "values", None)
    return dict(values) if isinstance(values, dict) else {}


def _checkpoint_configurable(checkpoint_tuple: Any) -> dict[str, Any]:
    return checkpoint_configurable(checkpoint_tuple)


def _checkpoint_response(checkpoint_tuple: Any) -> dict[str, Any]:
    configurable = _checkpoint_configurable(checkpoint_tuple)
    checkpoint_id = configurable.get("checkpoint_id")
    if not checkpoint_id:
        raise HTTPException(status_code=409, detail="Checkpoint is missing checkpoint_id")
    return {
        "checkpoint_ns": str(configurable.get("checkpoint_ns") or ""),
        "checkpoint_id": str(checkpoint_id),
        "checkpoint_map": configurable.get("checkpoint_map"),
    }


def _replay_source(message: Any) -> tuple[Any, str]:
    """Resolve the checkpoint content and original editable text together."""
    return resolve_original_user_content(_message_content(message), _message_additional_kwargs(message).get(ORIGINAL_USER_CONTENT_KEY))


def _replay_content(content: Any, text: str) -> list:
    if not isinstance(content, list):
        return [{"type": "text", "text": text}]
    if get_original_user_content_text(content) != text:
        content = replace_content_blocks_text(content, text)
    blocks = deepcopy(content)
    # Send provider text aliases back through the graph as canonical text.
    for block in blocks:
        if isinstance(block, dict) and prompt_block_text(block) is not None:
            block["type"] = "text"
    return blocks


def _clean_human_message_for_regenerate(message: Any) -> dict[str, Any]:
    additional_kwargs = _message_additional_kwargs(message)
    content, text = _replay_source(message)
    additional_kwargs.pop(ORIGINAL_USER_CONTENT_KEY, None)
    # The original send's conversation chips do not grant access on replay.
    additional_kwargs.pop("conversation_references", None)
    # A validated card answer must remain hidden and keep its request
    # correlation when it re-enters the graph. Other replayed user inputs are
    # made visible just as before.
    is_hidden_human_input_response = additional_kwargs.get("hide_from_ui") is True and read_human_input_response(additional_kwargs) is not None
    if not is_hidden_human_input_response:
        additional_kwargs.pop("hide_from_ui", None)

    clean_message: dict[str, Any] = {
        "type": "human",
        "content": _replay_content(content, text),
        "additional_kwargs": additional_kwargs,
    }
    # Replay the id the client originally sent. The dynamic-context reminder
    # re-keys the first user message of a thread to `{id}__user`, and replaying
    # that persisted id into a state that has no reminder yet makes the
    # middleware treat the turn as already injected, silently dropping the date
    # and memory block the original turn had.
    message_id = strip_injected_user_message_id_suffix(_message_id(message))
    if message_id:
        clean_message["id"] = message_id
    name = _message_name(message)
    if name:
        clean_message["name"] = name
    return clean_message


def _clean_human_message_for_edit(message: Any, *, replacement_id: str, replacement_text: str) -> dict[str, Any]:
    source_kwargs = _message_additional_kwargs(message)
    additional_kwargs: dict[str, Any] = {}
    # "starter": which new-chat row the message answers.
    for key in ("files", "referenced_message_contexts", "starter"):
        if key in source_kwargs:
            additional_kwargs[key] = deepcopy(source_kwargs[key])

    clean_message: dict[str, Any] = {
        "type": "human",
        "id": replacement_id,
        "content": _replay_content(_replay_source(message)[0], replacement_text),
        "additional_kwargs": additional_kwargs,
    }
    name = _message_name(message)
    if name:
        clean_message["name"] = name
    return clean_message


def _is_terminal_assistant_text_message(message: Any) -> bool:
    return _is_visible_ai_message(message) and bool(_message_text(message).strip()) and not _message_tool_calls(message)


def _has_title(values: dict[str, Any]) -> bool:
    title = values.get("title")
    return isinstance(title, str) and bool(title)


def _has_active_goal(snapshot: Any) -> bool:
    return is_active_goal(_checkpoint_values(snapshot).get("goal"))


def _latest_editable_turn(messages: list[Any], human_message_id: str) -> tuple[Any, Any, list[str]]:
    """Return the visible prompt, answer and affected message IDs."""
    latest_human_index = next((index for index in range(len(messages) - 1, -1, -1) if _is_visible_human_message(messages[index])), None)
    if latest_human_index is None or _message_id(messages[latest_human_index]) != human_message_id:
        raise HTTPException(status_code=409, detail="Only the latest completed user turn can be edited")

    source_human = messages[latest_human_index]
    last_ai_index: int | None = None
    pending_input = False
    for index, message in enumerate(messages[latest_human_index + 1 :], start=latest_human_index + 1):
        if _is_visible_ai_message(message):
            last_ai_index = index
        elif _is_regenerate_human_message(message):
            # A card reply starts another run. An edit can supersede only
            # one run, leaving the issuer's question and card on refresh.
            raise HTTPException(status_code=409, detail="Cannot edit a turn that spans multiple runs")
        elif _message_type(message) == "tool" and extract_unanswered_human_input_request([message]) is not None:
            pending_input = True

    if pending_input or last_ai_index is None or not _is_terminal_assistant_text_message(messages[last_ai_index]):
        raise HTTPException(status_code=409, detail="Only completed assistant text turns can be edited")

    source_message_ids = [message_id for message in messages[latest_human_index : last_ai_index + 1] if (message_id := _message_id(message))]
    return source_human, messages[last_ai_index], source_message_ids


def _event_message_id(row: dict[str, Any]) -> str | None:
    content = row.get("content")
    if isinstance(content, BaseMessage):
        return _message_id(content)
    if isinstance(content, dict):
        return _message_id(content)
    return None


def _source_in_scope(record: RunRecord, thread_id: str, user_id: str | None) -> bool:
    return conversations_access.run_in(record, thread_id, user_id)


async def _legacy_replay_source(run_mgr: RunManager, thread_id: str, user_id: str | None, hidden_ids: set[str], target_message: Any) -> str | None:
    """Use a summary only if the newest visible run is the sole matching success."""
    if user_id is None:
        # A shared conversation can include matching answers to other senders.
        return None
    # Both the historical raw writer and RunJournal._message_summary_text
    # clip after trimming. A shorter prefix is a different answer.
    text = message_to_text(target_message, text_attribute_fallback=True)
    summaries = {answer[:2000] for answer in (text.strip(), strip_leading_think_blocks(text)) if answer}

    def matches(record: RunRecord) -> bool:
        return record.status == RunStatus.success and record.last_ai_message in summaries

    limit = min(REGENERATE_RUN_FALLBACK_LIMIT + len(hidden_ids), REGENERATE_RUN_RAW_LIMIT)
    records = await run_mgr.list_by_thread(thread_id, user_id=user_id, limit=limit, raise_on_store_error=True)
    visible = []
    for record in records:
        # The manager also merges live records into the scoped store page.
        if not _source_in_scope(record, thread_id, user_id):
            continue
        if record.run_id in hidden_ids:
            if matches(record):
                return None
            continue
        visible.append(record)
        if len(visible) == REGENERATE_RUN_FALLBACK_LIMIT:
            break

    # A newer failure or missing summary cannot borrow an older success.
    if not visible or not matches(visible[0]) or any(matches(record) for record in visible[1:]):
        return None
    return visible[0].run_id


def _replay_stamp(source_human: Any, messages: list[Any] | None) -> str | None:
    run_id = _message_additional_kwargs(source_human).get("run_id")
    if not isinstance(run_id, str) or not run_id:
        return None
    if _is_hidden_or_control_message(source_human) and any(message is not source_human and _is_regenerate_human_message(message) and _message_additional_kwargs(message).get("run_id") == run_id for message in messages or ()):
        return None
    return run_id


async def _require_single_replay_source(
    thread_id: str,
    request: Request,
    user_id: str | None,
    hidden_ids: set[str],
    run_id: str,
    human: Any,
    message_ids: list[str],
    rows: list[dict[str, Any]],
    has_older_messages: bool,
) -> None:
    """A successful replay can supersede only one visible run."""
    ids = set(message_ids)
    prompt_id = strip_injected_user_message_id_suffix(_message_id(human))

    def conflicts(row: dict[str, Any]) -> bool:
        event_id = _event_message_id(row)
        human_input = _message_type(row.get("content")) == "human"
        same_input = human_input and prompt_id is not None and strip_injected_user_message_id_suffix(event_id) == prompt_id
        if row.get("run_id") == run_id:
            # A card reply starts a separate run, even when the question
            # predates run stamps and only its journal entry survives.
            return _is_hidden_or_control_message(human) and human_input and not same_input
        return same_input or event_id in ids

    if any(conflicts(row) for row in rows):
        raise HTTPException(status_code=409, detail="Cannot replay a turn that spans multiple runs")
    if not has_older_messages:
        return

    # A resume can re-record the prompt after an earlier step. A partial
    # journal may even lack the first copy of the prompt. Look up every
    # affected identity in batches to bound the SQL prefilter expression.
    identity = message_identity({"type": "human", "id": _message_id(human)})
    if not identity:
        raise HTTPException(status_code=409, detail="Could not confirm the original prompt's run")
    identities = {identity}
    identities.update(f"message:{message_id}" for message_id in ids if message_id != _message_id(human))
    events = get_run_event_store(request)
    positions = {}
    for batch in batched(identities, REGENERATE_HISTORY_SCAN_LIMIT):
        positions.update(await run_capture_io(lambda batch=batch: events.get_message_seqs(thread_id, batch, user_id=user_id)))
    if identity not in positions and not _is_hidden_or_control_message(human):
        raise HTTPException(status_code=409, detail="Could not confirm the original prompt's run")
    # A confirmed card reply may exist only in the checkpoint. Its own
    # run stamp or exact answer still identifies the candidate. Check the
    # earlier journal for conflicts even without a reply position.
    first = min(positions.values(), default=None)
    if first is None or first < rows[0]["seq"]:
        earlier, _ = await _scan_visible_thread_messages(
            thread_id,
            limit=1,
            before_seq=rows[0]["seq"],
            after_seq=first - 1 if first is not None else None,
            event_store=events,
            user_id=user_id,
            hidden_run_ids=hidden_ids,
            include_middleware=False,
            include_extra=False,
            batch_size=REGENERATE_HISTORY_SCAN_LIMIT,
            message_filter=conflicts,
        )
        if earlier:
            raise HTTPException(status_code=409, detail="Cannot replay a turn that spans multiple runs")


async def _find_target_run_id(
    thread_id: str,
    message_id: str,
    target_message: Any,
    source_human: Any,
    request: Request,
    *,
    messages: list[Any] | None = None,
    edit_message_ids: list[str] | None = None,
) -> str:
    user_id = await _run_scope_user_id(request, thread_id)
    run_mgr = get_run_manager(request)
    hidden_ids = await _default_history_hidden_run_ids(run_mgr, thread_id, user_id=user_id)

    def matches(row: dict[str, Any]) -> bool:
        return row.get("event_type") in {"ai_message", "llm.ai.response"} and _event_message_id(row) == message_id

    # Filter before counting the history window. Remember if the only exact
    # evidence was hidden so an unrelated text match cannot replace it.
    hidden_match = False

    def visible(row: dict[str, Any]) -> bool:
        nonlocal hidden_match
        if row.get("run_id") not in hidden_ids:
            return True
        hidden_match = hidden_match or matches(row)
        return False

    rows, has_older_messages = await _scan_visible_thread_messages(
        thread_id,
        limit=REGENERATE_HISTORY_SCAN_LIMIT,
        before_seq=None,
        after_seq=None,
        event_store=get_run_event_store(request),
        user_id=user_id,
        hidden_run_ids=set(),
        include_middleware=False,
        include_extra=edit_message_ids is not None or _is_hidden_or_control_message(source_human),
        batch_size=REGENERATE_HISTORY_SCAN_LIMIT,
        message_filter=visible,
    )
    exact = {row["run_id"] for row in rows if matches(row) and isinstance(row.get("run_id"), str) and row["run_id"]}
    source_run_id = _replay_stamp(source_human, messages)

    async def checked_source(run_id: str) -> str:
        if edit_message_ids is not None:
            await _require_single_replay_source(thread_id, request, user_id, hidden_ids, run_id, source_human, edit_message_ids, rows, has_older_messages)
            if source_run_id and source_run_id != run_id and source_run_id not in hidden_ids:
                if await _source_record(run_mgr, thread_id, source_run_id, user_id) is not None:
                    raise HTTPException(status_code=409, detail="Cannot edit a turn that spans multiple runs")
        elif _is_hidden_or_control_message(source_human):
            await _require_single_replay_source(thread_id, request, user_id, hidden_ids, run_id, source_human, [], rows, has_older_messages)
        return run_id

    if len(exact) == 1:
        return await checked_source(exact.pop())
    if exact or hidden_match:
        raise HTTPException(status_code=409, detail="Could not find source run for assistant message")

    if source_run_id:
        if source_run_id in hidden_ids:
            raise HTTPException(status_code=409, detail="Could not find source run for assistant message")
        return await checked_source(source_run_id)
    if _is_hidden_or_control_message(source_human):
        raise HTTPException(status_code=409, detail="Could not find source run for assistant message")

    fallback = await _legacy_replay_source(run_mgr, thread_id, user_id, hidden_ids, target_message)
    if fallback is not None:
        return await checked_source(fallback)
    if len(rows) >= REGENERATE_HISTORY_SCAN_LIMIT:
        logger.warning(
            "Could not find source run for regenerate message %s in recent run events for thread %s (limit=%s)",
            sanitize_log_param(message_id),
            sanitize_log_param(thread_id),
            REGENERATE_HISTORY_SCAN_LIMIT,
        )
    raise HTTPException(status_code=409, detail="Could not find source run for assistant message")


async def _find_base_checkpoint_before_human(
    thread_id: str,
    human_message_id: str,
    request: Request,
    *,
    head_checkpoint: Any | None = None,
) -> Any:
    try:
        accessor, base_config = await build_thread_checkpoint_state_accessor(request, thread_id=thread_id)
    except _CHECKPOINT_MODE_ERRORS as exc:
        raise _checkpoint_mode_http_error(exc, thread_id) from exc
    if head_checkpoint is not None:
        try:
            return await find_replay_checkpoint_before_message(accessor, head_checkpoint, human_message_id)
        except CheckpointLineageTimeoutError as exc:
            raise replay_lineage_timeout_http_error(thread_id, exc) from exc
        except _CHECKPOINT_MODE_ERRORS as exc:
            raise _checkpoint_mode_http_error(exc, thread_id) from exc
        except CheckpointParentMissingError:
            # Old checkpoints and imported histories may not have parent links.
            # Preserve the bounded chronological fallback for those records.
            logger.debug(
                "Could not resolve parent lineage for regenerate thread %s; falling back to history scan",
                sanitize_log_param(thread_id),
                exc_info=True,
            )
        except CheckpointLineageError as exc:
            logger.warning(
                "Rejected unsafe checkpoint lineage for regenerate thread %s",
                sanitize_log_param(thread_id),
                exc_info=True,
            )
            raise HTTPException(status_code=409, detail=_UNSAFE_REGENERATE_LINEAGE_DETAIL) from exc
    try:
        raw_checkpoints = await accessor.ahistory(base_config, limit=REGENERATE_HISTORY_RAW_SCAN_LIMIT)
        history_index = history_parent_index(raw_checkpoints)
        version_cache: dict[tuple[str, str, str], Any] = {}
        checkpoints = []
        for item in raw_checkpoints:
            parent = parent_from_history_index(item, history_index)
            versions, parent_versions = await resolve_stamp_candidate_versions(accessor, item, parent, version_cache)
            if not _is_duration_only_checkpoint(item, history_index, versions=versions, parent_versions=parent_versions):
                checkpoints.append(item)
    except _CHECKPOINT_MODE_ERRORS as exc:
        raise _checkpoint_mode_http_error(exc, thread_id) from exc
    except Exception as exc:
        logger.exception("Failed to list checkpoints for regenerate thread %s", thread_id)
        raise HTTPException(status_code=500, detail="Failed to inspect checkpoint history") from exc

    previous_checkpoint, target_found = find_checkpoint_before_message_chronologically(raw_checkpoints, human_message_id, history_versions=await resolve_history_versions(accessor, raw_checkpoints, cache=version_cache))
    if target_found:
        if previous_checkpoint is None:
            raise HTTPException(
                status_code=409,
                detail=_MISSING_REGENERATE_BASE_DETAIL,
            )
        return previous_checkpoint

    if len(checkpoints) >= REGENERATE_HISTORY_SCAN_LIMIT:
        logger.warning(
            "Could not locate target user message %s in recent checkpoint history for thread %s (limit=%s)",
            sanitize_log_param(human_message_id),
            sanitize_log_param(thread_id),
            REGENERATE_HISTORY_SCAN_LIMIT,
        )
    raise HTTPException(
        status_code=409,
        detail=(f"Could not locate target user message in recent checkpoint history (limit={REGENERATE_HISTORY_SCAN_LIMIT})"),
    )


def _run_status_value(record: Any) -> str | None:
    status = getattr(record, "status", None)
    if isinstance(status, RunStatus):
        return status.value
    return str(status) if status is not None else None


async def _source_record(run_mgr: RunManager, thread_id: str, run_id: str, user_id: str | None) -> RunRecord | None:
    record = await run_mgr.get(run_id, user_id=user_id, raise_on_store_error=True)
    if record is None:
        # Cover recent hydration gaps for the latest turn.
        records = await run_mgr.list_by_thread(thread_id, user_id=user_id, limit=20, raise_on_store_error=True)
        record = next((candidate for candidate in records if candidate.run_id == run_id), None)
    return record if record is not None and _source_in_scope(record, thread_id, user_id) else None


async def _require_successful_source_run(thread_id: str, run_id: str, request: Request) -> RunRecord:
    user_id = await _run_scope_user_id(request, thread_id)
    record = await _source_record(get_run_manager(request), thread_id, run_id, user_id)
    if record is None:
        raise HTTPException(status_code=409, detail="Could not find source run for assistant message")
    if _run_status_value(record) != RunStatus.success.value:
        raise HTTPException(status_code=409, detail="Only successful assistant runs can be edited and rerun")
    await _reject_multi_input_replay(run_id, request, user_id=user_id)
    return record


async def _reject_multi_input_replay(run_id: str, request: Request, *, user_id=None) -> None:
    store = getattr(get_run_manager(request), "input_store", None)
    if getattr(store, "supports_run_inputs", False) is not True:
        return
    row = await store.get(run_id, user_id=user_id)
    if row is not None and any(entry.get("mode") == "steer" and entry.get("status") != "cancelled" for entry in (row.get("run_inputs") or {}).get("items", [])):
        raise HTTPException(409, "This Run was adjusted while working; send a new message instead of replaying part of it")


async def _find_interrupted_target_run_id(
    thread_id: str,
    source_human: Any,
    request: Request,
    *,
    messages: list[Any] | None = None,
) -> str | None:
    source_run_id = _replay_stamp(source_human, messages)
    if not source_run_id:
        return None

    run_mgr = get_run_manager(request)
    user_id = await _run_scope_user_id(request, thread_id)
    record = await _source_record(run_mgr, thread_id, source_run_id, user_id)
    if record is None or _run_status_value(record) != RunStatus.interrupted.value:
        return None
    hidden_ids = await _default_history_hidden_run_ids(run_mgr, thread_id, user_id=user_id)
    if source_run_id in hidden_ids:
        return None
    if _is_hidden_or_control_message(source_human):
        rows, has_older_messages = await _scan_visible_thread_messages(
            thread_id,
            limit=REGENERATE_HISTORY_SCAN_LIMIT,
            before_seq=None,
            after_seq=None,
            event_store=get_run_event_store(request),
            user_id=user_id,
            hidden_run_ids=hidden_ids,
            include_middleware=False,
            include_extra=True,
            batch_size=REGENERATE_HISTORY_SCAN_LIMIT,
        )
        await _require_single_replay_source(thread_id, request, user_id, hidden_ids, source_run_id, source_human, [], rows, has_older_messages)
    return source_run_id


async def _require_own_turns(thread_id: str, messages: list[Any], human: Any, request: Request) -> None:
    """On a synth's thread, a replay takes back only what its caller sent: this message and any after it."""
    start = next(index for index, message in enumerate(messages) if message is human)
    for message in messages[start:]:
        if _is_regenerate_human_message(message):
            await require_own_turn(request, thread_id, message)


async def _regenerate_target(thread_id: str, message_id: str, request: Request) -> tuple[Any, Any, str, Any]:
    """The head, the message answered, the run that answered it and the checkpoint before it."""
    try:
        accessor, latest_config = await build_thread_checkpoint_state_accessor(request, thread_id=thread_id)
        latest_checkpoint = await accessor.aget(latest_config)
    except _CHECKPOINT_MODE_ERRORS as exc:
        raise _checkpoint_mode_http_error(exc, thread_id) from exc
    except HTTPException:
        # Config-loading and other route-level errors keep their status/detail.
        raise
    except Exception as exc:
        logger.exception("Failed to read latest checkpoint for regenerate thread %s", thread_id)
        raise HTTPException(status_code=500, detail="Failed to read latest checkpoint") from exc
    latest_checkpoint_id = _checkpoint_configurable(latest_checkpoint).get("checkpoint_id")
    if not latest_checkpoint_id:
        raise HTTPException(status_code=404, detail=f"Thread {thread_id} has no checkpoint")

    messages = _checkpoint_messages(latest_checkpoint)
    target_index = next((i for i, message in enumerate(messages) if _message_id(message) == message_id), None)
    if target_index is None:
        # A response interrupted during an LLM call can be visible in the live
        # stream without ever reaching a checkpoint. The server-stamped run ID
        # on the latest user message is the durable link to that partial turn.
        previous_human = next(
            (message for message in reversed(messages) if _is_regenerate_human_message(message)),
            None,
        )
        if previous_human is not None:
            await _require_own_turns(thread_id, messages, previous_human, request)
        target_run_id = await _find_interrupted_target_run_id(thread_id, previous_human, request, messages=messages) if previous_human is not None else None
        if target_run_id is None:
            raise HTTPException(status_code=404, detail=f"Message {message_id} not found")
    else:
        target_message = messages[target_index]
        if not _is_visible_ai_message(target_message):
            raise HTTPException(status_code=409, detail="Only visible assistant messages can be regenerated")

        previous_human = next((message for message in reversed(messages[:target_index]) if _is_regenerate_human_message(message)), None)
        if previous_human is not None:
            await _require_own_turns(thread_id, messages, previous_human, request)
        latest_visible_ai = next((message for message in reversed(messages) if _is_visible_ai_message(message)), None)
        if _message_id(latest_visible_ai) != message_id or any(_is_regenerate_human_message(message) for message in messages[target_index + 1 :]):
            raise HTTPException(status_code=409, detail="Only the latest assistant message can be regenerated")

        target_run_id = (
            await _find_target_run_id(
                thread_id,
                message_id,
                target_message,
                previous_human,
                request,
                messages=messages,
            )
            if previous_human is not None
            else None
        )
    if previous_human is None:
        raise HTTPException(status_code=409, detail="Could not find the user message for this assistant response")
    if target_run_id is None:
        raise HTTPException(status_code=409, detail="Could not find source run for assistant message")
    await _reject_multi_input_replay(target_run_id, request, user_id=await _run_scope_user_id(request, thread_id))
    previous_human_id = _message_id(previous_human)
    if not previous_human_id:
        raise HTTPException(status_code=409, detail="The source user message is missing an id")

    base_checkpoint_tuple = await _find_base_checkpoint_before_human(
        thread_id,
        previous_human_id,
        request,
        head_checkpoint=latest_checkpoint,
    )
    return latest_checkpoint, previous_human, target_run_id, base_checkpoint_tuple


async def _prepare_regenerate_payload(thread_id: str, message_id: str, request: Request) -> RegeneratePrepareResponse:
    latest_checkpoint, previous_human, target_run_id, base_checkpoint_tuple = await _regenerate_target(thread_id, message_id, request)
    checkpoint = _checkpoint_response(base_checkpoint_tuple)
    metadata = {
        "regenerate_from_message_id": message_id,
        "regenerate_from_run_id": target_run_id,
        "regenerate_checkpoint_id": checkpoint["checkpoint_id"],
    }
    regenerate_input: dict[str, Any] = {"messages": [_clean_human_message_for_regenerate(previous_human)]}
    latest_values = latest_checkpoint.values if isinstance(latest_checkpoint.values, dict) else {}
    latest_title = latest_values.get("title")
    if isinstance(latest_title, str) and latest_title:
        # Regenerate resumes from the checkpoint before the target human turn.
        # That checkpoint can predate a manual rename, so replay the current
        # title as graph input instead of letting checkpoint rollback restore
        # the older automatically generated title (#4457).
        regenerate_input["title"] = latest_title
    return RegeneratePrepareResponse(
        input=regenerate_input,
        checkpoint=checkpoint,
        metadata=metadata,
        target_run_id=target_run_id,
    )


async def _prepare_edit_regenerate_payload(
    thread_id: str,
    human_message_id: str,
    replacement_text: str,
    request: Request,
) -> EditRegeneratePrepareResponse:
    normalized_text = replacement_text.strip()
    if not normalized_text:
        raise HTTPException(status_code=409, detail="Edited message cannot be empty")

    try:
        accessor, latest_config = await build_thread_checkpoint_state_accessor(request, thread_id=thread_id)
        latest_checkpoint = await accessor.aget(latest_config)
    except _CHECKPOINT_MODE_ERRORS as exc:
        raise _checkpoint_mode_http_error(exc, thread_id) from exc
    except HTTPException:
        # Config-loading and other route-level errors keep their status/detail.
        raise
    except Exception as exc:
        logger.exception("Failed to read latest checkpoint for edit replay thread %s", thread_id)
        raise HTTPException(status_code=500, detail="Failed to read latest checkpoint") from exc
    latest_checkpoint_id = _checkpoint_configurable(latest_checkpoint).get("checkpoint_id")
    if not latest_checkpoint_id:
        raise HTTPException(status_code=404, detail=f"Thread {thread_id} has no checkpoint")

    messages = _checkpoint_messages(latest_checkpoint)
    if _has_active_goal(latest_checkpoint):
        raise HTTPException(status_code=409, detail="Cannot edit while a goal is active")

    edited = next((message for message in messages if _message_id(message) == human_message_id and _is_visible_human_message(message)), None)
    if edited is not None:
        await _require_own_turns(thread_id, messages, edited, request)
    source_human, source_ai, source_message_ids = _latest_editable_turn(messages, human_message_id)
    source_text = _replay_source(source_human)[1].strip()
    if normalized_text == source_text:
        raise HTTPException(status_code=409, detail="Edited message is unchanged")

    source_human_id = _message_id(source_human)
    source_ai_id = _message_id(source_ai)
    if not source_human_id:
        raise HTTPException(status_code=409, detail="The source user message is missing an id")
    if not source_ai_id:
        raise HTTPException(status_code=409, detail="The source assistant message is missing an id")

    base_checkpoint_tuple = await _find_base_checkpoint_before_human(
        thread_id,
        source_human_id,
        request,
        head_checkpoint=latest_checkpoint,
    )
    target_run_id = await _find_target_run_id(thread_id, source_ai_id, source_ai, source_human, request, edit_message_ids=source_message_ids)
    source_record = await _require_successful_source_run(thread_id, target_run_id, request)
    checkpoint = _checkpoint_response(base_checkpoint_tuple)
    replacement_human_message_id = str(uuid.uuid4())
    source_metadata = getattr(source_record, "metadata", None) or {}
    existing_group_id = source_metadata.get("edit_version_group_id") if isinstance(source_metadata, dict) else None
    # Reserved for future edit-chain grouping across repeated edits of the same
    # original prompt; current visibility still keys off regenerate_from_run_id.
    edit_version_group_id = existing_group_id if isinstance(existing_group_id, str) and existing_group_id else source_human_id
    metadata = {
        "replay_kind": "edit",
        "regenerate_from_message_id": source_ai_id,
        "regenerate_from_run_id": target_run_id,
        "regenerate_checkpoint_id": checkpoint["checkpoint_id"],
        "edit_from_message_id": source_human_id,
        "edit_message_id": replacement_human_message_id,
        "edit_version_group_id": edit_version_group_id,
    }
    edit_input: dict[str, Any] = {
        "messages": [
            _clean_human_message_for_edit(
                source_human,
                replacement_id=replacement_human_message_id,
                replacement_text=normalized_text,
            )
        ]
    }
    base_values = base_checkpoint_tuple.values if isinstance(getattr(base_checkpoint_tuple, "values", None), dict) else {}
    latest_values = latest_checkpoint.values if isinstance(latest_checkpoint.values, dict) else {}
    latest_title = latest_values.get("title")
    if _has_title(base_values) and isinstance(latest_title, str) and latest_title:
        # The replay base can predate a manual rename, so replay the current
        # title rather than letting checkpoint rollback restore the older one
        # (#4457, the same rollback regenerate already guards against). An
        # untitled base is deliberately left alone: it belongs to a thread the
        # title middleware has not named yet, and pinning the current title
        # there would keep a name generated from the prompt this edit replaced.
        edit_input["title"] = latest_title
    return EditRegeneratePrepareResponse(
        input=edit_input,
        checkpoint=checkpoint,
        metadata=metadata,
        target_run_id=target_run_id,
        replacement_human_message_id=replacement_human_message_id,
        source_message_ids=source_message_ids,
    )


@dataclass(frozen=True)
class ReplayedTurn:
    """The turn a replay would put in place of, as the prepare routes work it out."""

    human_id: str
    run_id: str
    checkpoint_id: str
    before: list[Any]


async def replayed_turn(thread_id: str, request: Request, replays: dict[str, Any]) -> ReplayedTurn:
    """The turn this replay metadata names, on a synth's thread, where only its sender replays it."""
    if replays.get("replay_kind") == "edit":
        accessor, config = await build_thread_checkpoint_state_accessor(request, thread_id=thread_id)
        head = await accessor.aget(config)
        if _has_active_goal(head):
            raise HTTPException(status_code=409, detail="Cannot edit while a goal is active")
        messages = _checkpoint_messages(head)
        human, answer, source_message_ids = _latest_editable_turn(messages, replays.get("edit_from_message_id"))
        run_id = await _find_target_run_id(thread_id, _message_id(answer), answer, human, request, edit_message_ids=source_message_ids)
        await _require_successful_source_run(thread_id, run_id, request)
        human_id = _message_id(human)
        base = await _find_base_checkpoint_before_human(thread_id, human_id, request, head_checkpoint=head)
    elif isinstance(message_id := replays.get("regenerate_from_message_id"), str):
        _head, human, run_id, base = await _regenerate_target(thread_id, message_id, request)
        human_id = _message_id(human)
    else:
        # Not a replay the product prepares.
        raise HTTPException(501, "A synth's conversation is not continued from an earlier point")
    return ReplayedTurn(human_id, run_id, _checkpoint_response(base)["checkpoint_id"], _checkpoint_messages(base))


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


def _unanswered(message: Any) -> bool:
    if not _is_visible_ai_message(message):
        return False
    data = _message_additional_kwargs(message)
    model = data.get("error_model")
    return data.get("error_type") == "model_failure" and not (data.get("error_reason") == "rejected_request" and isinstance(model, str) and model.strip())


async def _resend_source(request: Request, thread_id: str, notice: str) -> Any:
    """Read the live branch, following parents only for compacted turns."""
    accessor, config = await build_thread_checkpoint_state_accessor(request, thread_id=thread_id)
    snapshot = await accessor.aget(config)
    seen = set()
    while snapshot is not None:
        history = _checkpoint_messages(snapshot)
        for index in range(len(history) - 1, -1, -1):
            message = history[index]
            if _is_visible_human_message(message) and _message_additional_kwargs(message).get("resend_of") == notice:
                raise HTTPException(409, "Already sent")
            if not _unanswered(message):
                continue
            if _message_id(message) != notice:
                raise HTTPException(409, "This response cannot be retried")
            source = next((m for m in reversed(history[:index]) if _message_type(m) == "human"), None)
            if source is not None and _message_name(source) != "summary":
                data = _message_additional_kwargs(source)
                if not _is_visible_human_message(source) or len(without_imported_history([source, message])) != 2 or data.get("deerflow_scheduled_origin"):
                    raise HTTPException(409, "Input cannot be reused")
                await require_own_turn(request, thread_id, source)
                return source
            break
        if not any(_message_name(m) == "summary" for m in history):
            break
        parent = getattr(snapshot, "parent_config", None)
        link = parent.get("configurable") if isinstance(parent, dict) else None
        if not isinstance(link, dict) or link.get("thread_id") != thread_id or link.get("checkpoint_ns"):
            break
        key = link.get("checkpoint_id")
        if not isinstance(key, str) or not key or key in seen:
            break
        seen.add(key)
        if len(seen) % 64 == 0:
            await asyncio.sleep(0)
        snapshot = await accessor.aget({**config, "configurable": {**config.get("configurable", {}), "checkpoint_id": key}})
        actual = _checkpoint_configurable(snapshot)
        if actual.get("thread_id") != thread_id or actual.get("checkpoint_ns") or actual.get("checkpoint_id") != key:
            break
    raise HTTPException(404, "No matching input")


async def _current_uploads(request: Request, thread_id: str, names: set[str]) -> dict[str, tuple[int, str]]:
    from app.gateway.agent_conversations import execution_for_run
    from app.gateway.routers.uploads import list_uploaded_files

    # The synth's storage is asked while the person is let in; what it refuses there is access that ended, too.
    try:
        execution = await execution_for_run(request, thread_id)
    except (InvalidPrincipal, SpaceDenied, SpaceConflict):
        raise SynthUnavailable() from None
    if execution is None:
        listing = await list_uploaded_files(thread_id, request)
        return {f.filename: (f.size, f.virtual_path) for f in listing.files}
    return await _synth_uploads(execution, names)


async def _synth_uploads(execution: AgentExecution, names: set[str]) -> dict[str, tuple[int, str]]:
    """The regular files of these names in a synth conversation's uploads, read as the synth, before any run.

    One admission holds for all of them: the person may still use the conversation, and
    the Home has the generation ``execution`` was made for.
    """
    agents, home_id = execution.authority.instances, execution.instance.home_id
    folder = f"{areas.root_of(areas.CONVERSATION, execution.thread_id)}/uploads"
    paths = {name: f"{folder}/{name}" for name in names}

    async def admit(session, rows):
        if rows[home_id][0].generation != execution.home_generation:
            raise AgentDenied("These files changed place")
        await execution.authority.context_admission_in_session(session, execution)

    try:
        found = await agents.files.entry_stats(actor=execution.instance.principal, space_id=home_id, paths=paths.values(), controller_admission=admit)
    except SpaceOperationPending as exc:
        raise ResidentFilesBusy(execution.instance.name, cause=exc.cause) from None
    except FilesystemUnavailable:
        raise HTTPException(501, "File access is unavailable on this host.") from None
    # Access that ended is not a missing file, though these are kinds of OSError.
    except (AgentDenied, InvalidPrincipal, SpaceDenied):
        raise SynthUnavailable() from None
    shown = execution.thread_paths["uploads_path"]
    return {name: (info.st_size, f"{shown}/{name}") for name, path in paths.items() if (info := found[path]) is not None and stat.S_ISREG(info.st_mode)}


async def _resend_files(request: Request, thread_id: str, raw: Any) -> list[dict[str, Any]]:
    """Reuse only whole attachments still present in this conversation."""
    invalid = HTTPException(409, "Attachment unavailable")
    if not isinstance(raw, list):
        raise invalid
    files = []
    for item in raw:
        name = item.get("filename") if isinstance(item, dict) else None
        if not isinstance(name, str) or not name or name in {".", ".."} or any(c in name for c in ("/", "\\", "\x00")):
            raise invalid
        if item.get("status") != "uploaded" or type(item.get("size")) is not int or item["size"] < 0 or not isinstance(item.get("path"), str):
            raise invalid
        files.append({key: item[key] for key in ("filename", "path", "size", "status")})
    if files:
        current = await _current_uploads(request, thread_id, {f["filename"] for f in files})
        if any(current.get(f["filename"]) != (f["size"], f["path"]) for f in files):
            raise invalid
    return files


@router.post("/{thread_id}/runs/resend/prepare")
@require_permission("runs", "create", owner_check=True, require_existing=True)
@require_permission("runs", "read")
async def prepare_resend(thread_id: ThreadId, body: ResendRequest, request: Request) -> ResendInput:
    """Supply composer data only. Admission and model resolution happen on send."""
    from deerflow.knowledge_scope import KNOWLEDGE_SCOPE_KEY, canonicalize_knowledge_scope

    try:
        async with asyncio.timeout(30):
            source = await _resend_source(request, thread_id, body.message_id)
    except TimeoutError as exc:
        raise HTTPException(504, "Input lookup timed out") from exc
    except _CHECKPOINT_MODE_ERRORS as exc:
        raise _checkpoint_mode_http_error(exc, thread_id) from exc
    data = _message_additional_kwargs(source)
    text = get_original_user_content_text(_message_content(source), data)
    files = await _resend_files(request, thread_id, data.get("files", []))
    if not text.strip() and not files:
        raise HTTPException(409, "Input unavailable")
    scope = data.get(KNOWLEDGE_SCOPE_KEY)
    starter = data.get("starter")
    try:
        answer = ResendInput(text=text, files=files, starter=starter if isinstance(starter, str) and starter else None, knowledge_scope=canonicalize_knowledge_scope(scope) if scope is not None else None)
    except ValueError as exc:
        raise HTTPException(409, "Invalid knowledge selection") from exc
    answer._accepted_at = stored_time(data)
    answer._sender_kind = stored_sender_kind(data)
    return answer


@router.post("/{thread_id}/runs/regenerate/prepare", response_model=RegeneratePrepareResponse)
@require_permission("runs", "create", owner_check=True, require_existing=True)
async def prepare_regenerate_run(
    thread_id: ThreadId,
    body: RegeneratePrepareRequest,
    request: Request,
) -> RegeneratePrepareResponse:
    """Prepare input and checkpoint for regenerating the latest assistant turn."""
    return await _prepare_regenerate_payload(thread_id, body.message_id, request)


@router.post("/{thread_id}/runs/edit-regenerate/prepare", response_model=EditRegeneratePrepareResponse)
@require_permission("runs", "create", owner_check=True, require_existing=True)
async def prepare_edit_regenerate_run(
    thread_id: ThreadId,
    body: EditRegeneratePrepareRequest,
    request: Request,
) -> EditRegeneratePrepareResponse:
    """Prepare input and checkpoint for editing then rerunning the latest user turn."""
    return await _prepare_edit_regenerate_payload(thread_id, body.human_message_id, body.replacement_text, request)


@router.post("/{thread_id}/runs", response_model=RunResponse)
@require_permission("runs", "create", owner_check=True, require_existing=True)
async def create_run(
    thread_id: ThreadId,
    body: RunCreateRequest,
    request: Request,
    idempotency_key: IdempotencyKeyHeader = None,
) -> RunResponse:
    """Create a background run (returns immediately)."""
    record = await start_run(
        body,
        thread_id,
        request,
        idempotency_key=_scope_http_run_idempotency_key(request, thread_id, idempotency_key, channel_execution=body.channel_execution is not None),
    )
    return _record_to_response(record, administrator=administrator_session(request))


@router.post("/{thread_id}/runs/stream")
@require_permission("runs", "create", owner_check=True, require_existing=True)
async def stream_run(
    thread_id: ThreadId,
    body: RunCreateRequest,
    request: Request,
    idempotency_key: IdempotencyKeyHeader = None,
) -> StreamingResponse:
    """Create a run and stream events via SSE.

    The response includes a ``Content-Location`` header with the run's
    resource URL, matching the LangGraph Platform protocol.  The
    ``useStream`` React hook uses this to extract run metadata.
    """
    bridge = get_stream_bridge(request)
    run_mgr = get_run_manager(request)
    started = await start_run_reporting_reuse(
        body,
        thread_id,
        request,
        idempotency_key=_scope_http_run_idempotency_key(request, thread_id, idempotency_key, channel_execution=body.channel_execution is not None),
    )
    record = started.record

    # Same shape join already rejects: a reused store-only handle on a
    # process-local bridge has no owner stream. Subscribing would create an
    # empty log and wait forever. Terminal reuse still goes through
    # sse_consumer with emit_gap_on_missing_stream so a missing stream emits
    # gap rather than a bare end. First-time creates keep the default `end`.
    if record.store_only and not bridge.supports_cross_process and record.status in (RunStatus.pending, RunStatus.running):
        raise HTTPException(
            status_code=409,
            detail=f"Run {record.run_id} is not active on this worker and cannot be streamed",
        )

    return StreamingResponse(
        sse_consumer(
            bridge,
            record,
            request,
            run_mgr,
            apply_on_disconnect=started.created,
            emit_gap_on_missing_stream=started.reused,
        ),
        media_type="text/event-stream",
        # LangGraph Platform includes run metadata in Content-Location.
        # The SDK uses a greedy regex to extract the run id from this path,
        # so it must point at the canonical run resource without extra suffixes.
        headers=sse_response_headers(content_location=f"/api/threads/{thread_id}/runs/{record.run_id}"),
    )


@router.post("/{thread_id}/runs/wait", response_model=dict, responses=CUT_WAIT_RESPONSE)
@require_permission("runs", "create", owner_check=True, require_existing=True)
async def wait_run(
    thread_id: ThreadId,
    body: RunCreateRequest,
    request: Request,
    response: Response,
    idempotency_key: IdempotencyKeyHeader = None,
) -> dict:
    """Create a run and block until it completes, returning the final state.

    A reused in-flight run that this worker cannot observe returns the durable
    status without blocking. A reused completed run also returns durable
    status: the latest thread checkpoint may belong to a later run.
    """
    bridge = get_stream_bridge(request)
    run_mgr = get_run_manager(request)
    # created and reused describe this request, not the shared cached record,
    # whose idempotency_reused flag any overlapping retry sets.
    started = await start_run_reporting_reuse(
        body,
        thread_id,
        request,
        idempotency_key=_scope_http_run_idempotency_key(request, thread_id, idempotency_key, channel_execution=body.channel_execution is not None),
    )
    record = started.record
    waits_for(request, thread_id, record.run_id)
    response.headers["Content-Location"] = f"/api/threads/{thread_id}/runs/{record.run_id}"

    # Reused/hydrated records have no local task. Wait on the bridge when this
    # worker can observe it; otherwise return durable status rather than
    # serializing whatever checkpoint happens to exist.
    if getattr(record, "store_only", False) and not getattr(bridge, "supports_cross_process", False):
        record = await _refresh_store_backed_run(run_mgr, record)
        return await read_wait_run_result(request, thread_id, record, run_mgr, read_checkpoint=False)

    if record.task is not None or getattr(record, "store_only", False):
        # Only the creating request may cancel on disconnect; a retry that
        # dropped its connection must not interrupt the run it joined.
        completed = await wait_for_run_completion(bridge, record, request, run_mgr, apply_on_disconnect=started.created)
    else:
        completed = True
    if completed:
        record = await _refresh_store_backed_run(run_mgr, record)
    return await read_wait_run_result(request, thread_id, record, run_mgr, read_checkpoint=completed and started.created)


def _parse_run_page_created_at(value: str) -> str:
    try:
        normalized = normalize_run_created_at_iso(value)
        datetime.fromisoformat(normalized)
    except ValueError:
        raise HTTPException(status_code=422, detail="before_created_at must be an ISO-8601 timestamp") from None
    return normalized


async def _thread_ownership_established(request: Request, thread_id: str) -> bool:
    """Whether an existing meta row with a concrete owner covers ``thread_id``.

    Missing rows (legacy compatibility) and NULL-owner rows (shared/pre-auth
    data) do **not** establish ownership, even though ``owner_check=True``
    still authorizes access to them.
    """
    thread_store = getattr(request.app.state, "thread_store", None)
    if thread_store is None:
        return False
    meta = await thread_store.get(thread_id, user_id=None)
    meta_owner = meta.get("user_id") if isinstance(meta, dict) else getattr(meta, "user_id", None)
    return meta is not None and bool(meta_owner)


async def _run_scope_user_id(request: Request, thread_id: str) -> str | None:
    """Resolve the data-filter id for run and message reads, not for authorization.

    Thread visibility on these endpoints is already authorized by
    ``@require_permission(..., owner_check=True)``. Trusted internal callers
    are authorized as a synthetic internal user instead — ``id="default"``
    without an owner header, or the ``make_safe_user_id``-normalized owner
    otherwise — while ``start_run`` stamps run rows and run-event rows with
    the raw trusted-owner value. Filtering by the authorization identity
    therefore never matches the persisted rows (#5437).

    Owner isolation (#5448 review P1): ``owner_check=True`` also authorizes
    threads whose meta row is missing (legacy compatibility) or NULL-owner
    (shared/pre-auth data). On those, an unfiltered read would expose other
    users' persisted runs to the acting owner's internal caller, so the
    per-user filter is only dropped when the thread's meta row exists with an
    established owner; otherwise the raw trusted owner — the exact value
    ``start_run`` stamps — is retained as the filter. Browser/API sessions
    always keep the per-user filter. The thread token-usage aggregate is
    scoped the same way.

    Feedback note: an explicit ``None`` also skips the ``user_id`` WHERE in
    ``FeedbackRepository``, so on shared/NULL-owner threads several users'
    feedback rows collapse per run — ``FeedbackRepository.list_by_thread_grouped``
    / ``list_by_run_ids`` order deterministically (latest wins, ``feedback_id``
    breaks ties) to keep that well-defined.
    """
    if getattr(getattr(getattr(request, "app", None), "state", None), "agent_conversations", None) is not None:
        from app.gateway.agent_conversations import require_conversation

        if await require_conversation(request, thread_id):
            return None
    # Tolerate state-less request stand-ins used by focused unit tests.
    state = getattr(request, "state", None)
    user = getattr(state, "user", None)
    if getattr(user, "system_role", None) != INTERNAL_SYSTEM_ROLE:
        return await get_current_user(request)
    if await _thread_ownership_established(request, thread_id):
        return None
    # Missing or NULL-owner meta row: ownership was never established, so the
    # isolation boundary is the acting owner's raw stamp (the exact value
    # start_run writes) — or, without an owner header, the synthetic
    # "default" identity, which only matches legacy default-stamped rows.
    owner = get_trusted_internal_owner_user_id(request)
    if owner is not None:
        return owner
    return await get_current_user(request)


async def _feedback_user_id(request: Request, thread_id: str, user_id: str | None) -> str | None:
    """Whose rating a reply shows: in a conversation several people read, the caller's own."""
    from app.gateway.agent_conversations import require_conversation
    from app.gateway.routers.spaces import _actor

    return (await _actor(request)).subject_id if user_id is None and await require_conversation(request, thread_id) else user_id


async def _require_run_visible_to_scope(run_id: str, thread_id: str, request: Request) -> None:
    """Gate run-scoped sub-resource reads and writes (events, messages, join,
    stream, cancel, artifact archive).

    These routes query or mutate by ``(thread_id, run_id)``; events and
    messages add only the ``_run_scope_user_id`` data filter, which matches
    row stamps rather than gating the run itself. For trusted internal
    callers on threads without established ownership, a missing gate let an
    internal caller acting for owner A read or cancel owner B's run by id
    (#5448 review P1 follow-up).
    The run's own stamp must therefore match the acting owner's raw value (or
    the legacy ``"default"`` stamp); every other caller and every
    established-ownership thread keeps its existing semantics.
    """
    state = getattr(request, "state", None)
    user = getattr(state, "user", None)
    if getattr(user, "system_role", None) != INTERNAL_SYSTEM_ROLE:
        return
    if await _thread_ownership_established(request, thread_id):
        return
    scope = get_trusted_internal_owner_user_id(request) or "default"
    record = await get_run_manager(request).get(run_id)
    if record is None:
        return
    if not conversations_access.unclaimed_run(record, thread_id, scope):
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")


@router.get("/{thread_id}/runs", response_model=list[RunResponse])
@require_permission("runs", "read", owner_check=True)
async def list_runs(thread_id: ThreadId, request: Request) -> list[RunResponse]:
    """List the newest runs for a thread (default 100, as a bare array)."""
    run_mgr = get_run_manager(request)
    user_id = await _run_scope_user_id(request, thread_id)
    records = await run_mgr.list_by_thread(thread_id, user_id=user_id)
    return await _run_responses(request, records)


@router.get("/{thread_id}/runs/page", response_model=ThreadRunsPageResponse)
@require_permission("runs", "read", owner_check=True)
async def list_runs_page(
    thread_id: ThreadId,
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    before_created_at: str | None = Query(default=None),
    before_run_id: str | None = Query(default=None, min_length=1),
) -> ThreadRunsPageResponse | Response:
    """Return a newest-first keyset page of runs for a thread.

    Response: { data: [...], has_more: bool, next_before_created_at, next_before_run_id }
    Pass both cursor fields from the previous page's last row to continue.
    """
    if (before_created_at is None) != (before_run_id is None):
        raise HTTPException(
            status_code=422,
            detail="before_created_at and before_run_id must be provided together",
        )
    if before_created_at is not None:
        before_created_at = _parse_run_page_created_at(before_created_at)

    if strict_channel_read(request):
        async with channel_read_scope(request, thread_id) as owner:
            try:
                run_mgr = get_run_manager(request)
                records = await run_mgr.list_by_thread(thread_id, user_id=owner, limit=limit + 1, before_created_at=before_created_at, before_run_id=before_run_id, require_store=True, raise_on_store_error=True)
                for record in records:
                    validate_channel_record(record, owner=owner, thread_id=thread_id)
                has_more = len(records) > limit
                page = records[:limit]
                last = page[-1] if page and has_more else None
                result = ThreadRunsPageResponse(
                    data=[_record_to_response(record, administrator=administrator_session(request)) for record in page],
                    has_more=has_more,
                    next_before_created_at=format_run_cursor_created_at(last.created_at) if last else None,
                    next_before_run_id=last.run_id if last else None,
                )
                return JSONResponse(result.model_dump(mode="json"), headers=channel_read_headers())
            except (ChannelReadDenied, ChannelReadMissing):
                raise
            except Exception:
                raise channel_lookup_unavailable() from None
    run_mgr = get_run_manager(request)
    user_id = await _run_scope_user_id(request, thread_id)
    records = await run_mgr.list_by_thread(
        thread_id,
        user_id=user_id,
        limit=limit + 1,
        before_created_at=before_created_at,
        before_run_id=before_run_id,
    )
    has_more = len(records) > limit
    page = records[:limit]
    last = page[-1] if page and has_more else None
    return ThreadRunsPageResponse(
        data=await _run_responses(request, page),
        has_more=has_more,
        next_before_created_at=format_run_cursor_created_at(last.created_at) if last else None,
        next_before_run_id=last.run_id if last else None,
    )


@router.get("/{thread_id}/runs/by-idempotency-key", response_model=RunResponse)
@require_permission("threads", "read", owner_check=True, require_existing=True)
@require_permission("runs", "read")
async def lookup_run_by_idempotency_key(thread_id: ThreadId, request: Request, idempotency_key: IdempotencyKeyHeader = None) -> Response:
    """Resolve the original POST key without admission, paging or cache effects."""
    if not strict_channel_read(request):
        raise HTTPException(422, "Channel execution read version is required")
    if len(request.headers.getlist("Idempotency-Key")) != 1 or idempotency_key is None:
        raise HTTPException(422, "Exactly one Idempotency-Key is required")
    key = _scope_http_run_idempotency_key(request, thread_id, idempotency_key, channel_execution=True)
    async with channel_read_scope(request, thread_id) as owner:
        try:
            record = await get_run_manager(request).lookup_idempotent_run(thread_id, key, user_id=owner)
            if record is None:
                result = JSONResponse({"detail": "Run not found", "lookup": "idempotency-key"}, status_code=404, headers=channel_read_headers())
            else:
                validate_channel_record(record, owner=owner, thread_id=thread_id)
                result = JSONResponse(_record_to_response(record, administrator=administrator_session(request)).model_dump(mode="json"), headers=channel_read_headers())
        except Exception:
            # Backend HTTP errors cannot impersonate an acknowledged miss.
            raise channel_lookup_unavailable() from None
        # Authority may have changed while the indexed read or projection was
        # settling. Recheck before either buffered data or absence leaves scope.
        async with channel_read_scope(request, thread_id) as current_owner:
            if not channel_access.same_reader(current_owner, owner):
                raise ChannelReadDenied()
            return result


async def _scoped_run_record(request: Request, run_mgr: RunManager, thread_id: str, run_id: str) -> RunRecord:
    """Use the same run identity for metadata, stream observation and cancellation."""
    await _require_run_visible_to_scope(run_id, thread_id, request)
    scope = await _run_scope_user_id(request, thread_id)
    record = await run_mgr.get(run_id, user_id=scope)
    # RunManager filters store reads only. A local cache hit needs the same owner check.
    if record is None or not conversations_access.run_in(record, thread_id, scope):
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    if record.operation_kind != ThreadOperationKind.run:
        raise HTTPException(status_code=409, detail=f"Operation {run_id} is not a run")
    return record


@router.get("/{thread_id}/runs/{run_id}", response_model=RunResponse)
@require_permission("runs", "read", owner_check=True)
async def get_run(thread_id: ThreadId, run_id: str, request: Request) -> RunResponse | Response:
    """Get details of a specific run."""
    if strict_channel_read(request):
        async with channel_read_scope(request, thread_id) as owner:
            try:
                run_mgr = get_run_manager(request)
                record = await run_mgr.get(run_id, user_id=owner, require_store=True, raise_on_store_error=True)
                if record is None:
                    raise ChannelReadMissing()
                validate_channel_record(record, owner=owner, thread_id=thread_id)
                if record.run_id != run_id:
                    raise ChannelExecutionProofError()
                result = _record_to_response(record, administrator=administrator_session(request))
                return JSONResponse(result.model_dump(mode="json"), headers=channel_read_headers())
            except (ChannelReadDenied, ChannelReadMissing):
                raise
            except Exception:
                raise channel_lookup_unavailable() from None
    record = await _scoped_run_record(request, get_run_manager(request), thread_id, run_id)
    (response,) = await _run_responses(request, [record])
    # Shared access can be revoked while the run store is reading.
    if getattr(request.state, "agent_conversation_thread_id", None) == thread_id and not await require_conversation(request, thread_id):
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    return response


@router.post("/{thread_id}/runs/{run_id}/cancel")
@require_permission("runs", "cancel", owner_check=True, require_existing=True)
async def cancel_run(
    thread_id: ThreadId,
    run_id: str,
    request: Request,
    wait: bool = Query(default=False, description="Block until run completes after cancel"),
    action: Literal["interrupt", "rollback"] = Query(default="interrupt", description="Cancel action"),
) -> Response:
    """Cancel a running or pending run.

    - action=interrupt: Stop execution, keep current checkpoint (can be resumed)
    - action=rollback: Ask the worker to restore the pre-run checkpoint
    - wait=true: Return 204 when completion is observed
    - wait=false: Return 202 on acceptance

    The first accepted action wins. A rollback after an interrupt returns
    409. A peer unable to observe completion can return 202 even with
    wait=true. Verify restoration by checking the thread state.
    """
    run_mgr = get_run_manager(request)
    record = await _scoped_run_record(request, run_mgr, thread_id, run_id)

    from app.gateway.agent_conversations import require_run_cancellation

    requested_by = await require_run_cancellation(request, record, action=action)
    outcome = await run_mgr.cancel_with_reason(run_id, action=action, requested_by=requested_by or get_effective_user_id(), expected=record)

    # Success paths — the run was cancelled locally, durably requested from
    # a live owner, or taken over from a dead worker.
    if outcome in (
        CancelOutcome.cancelled,
        CancelOutcome.requested,
        CancelOutcome.taken_over,
    ):
        if wait and record.task is not None:
            try:
                await record.task
            except asyncio.CancelledError:
                pass
            return Response(status_code=204)
        if wait and outcome == CancelOutcome.requested:
            bridge = get_stream_bridge(request)
            if record.store_only and bridge.supports_cross_process:
                # Cancellation is already requested; a disconnect adds nothing.
                completed = await wait_for_run_completion(
                    bridge,
                    record,
                    request,
                    run_mgr,
                    apply_on_disconnect=False,
                )
                if completed:
                    return Response(status_code=204)
        return Response(status_code=202)

    if outcome == CancelOutcome.lease_valid_elsewhere:
        await _raise_lease_valid_elsewhere(run_id, run_mgr, record)

    # not_cancellable, not_active_locally, unknown
    raise HTTPException(status_code=409, detail=_cancel_conflict_detail(run_id, record, action, outcome))


async def _store_only_observer_response(request: Request, bridge: StreamBridge, record: RunRecord) -> StreamingResponse:
    """Recover a retired memory stream without opening a process-local subscription."""
    frame = await retired_memory_stream_frame(bridge, record, request.headers.get("Last-Event-ID"))
    if frame is None:
        raise HTTPException(status_code=409, detail=f"Run {record.run_id} is not active on this worker and cannot be streamed")

    # Keep the response under the same per-chunk conversation access check as a live join.
    async def recovery():
        yield frame

    return StreamingResponse(recovery(), media_type="text/event-stream", headers=sse_response_headers())


@router.get("/{thread_id}/runs/{run_id}/join")
@require_permission("runs", "read", owner_check=True)
async def join_run(thread_id: ThreadId, run_id: str, request: Request) -> StreamingResponse:
    """Join an existing run's SSE stream."""
    run_mgr = get_run_manager(request)
    record = await _scoped_run_record(request, run_mgr, thread_id, run_id)
    bridge = get_stream_bridge(request)
    if record.store_only and not bridge.supports_cross_process:
        return await _store_only_observer_response(request, bridge, record)

    return StreamingResponse(
        # Joins are read-only observation: the creator's cancel-on-disconnect
        # policy must not fire because an observer closed their connection.
        sse_consumer(bridge, record, request, run_mgr, apply_on_disconnect=False),
        media_type="text/event-stream",
        headers=sse_response_headers(),
    )


def _reject_get_stream_action(
    action: Literal["interrupt", "rollback"] | None = Query(default=None, include_in_schema=False),
) -> None:
    """Keep the GET join read-only before thread ownership or run lookup."""
    if action is not None:
        # SameSite=Lax still sends the session cookie on a cross-site top-level
        # safe navigation. Reject the state-changing action before the endpoint
        # wrapper performs its thread ownership lookup.
        raise HTTPException(
            status_code=405,
            detail="`action` is only supported on POST requests",
            headers={"Allow": "POST"},
        )


async def _stream_existing_run(
    thread_id: ThreadId,
    run_id: str,
    request: Request,
    *,
    action: Literal["interrupt", "rollback"] | None,
    wait: int,
) -> Response:
    """Join an existing run's SSE stream, optionally cancelling it first.

    When ``action=interrupt`` or ``action=rollback`` is present the run is
    cancelled first; the response then streams any remaining buffered events
    so the client observes a clean shutdown.
    """
    require_cancel_permission_when_action(request, action)

    run_mgr = get_run_manager(request)
    record = await _scoped_run_record(request, run_mgr, thread_id, run_id)
    bridge = get_stream_bridge(request)
    if record.store_only and action is None and not bridge.supports_cross_process:
        return await _store_only_observer_response(request, bridge, record)

    # Cancel if an action was requested (stop-button / interrupt flow)
    if action is not None:
        from app.gateway.agent_conversations import require_run_cancellation

        requested_by = await require_run_cancellation(request, record, action=action)
        outcome = await run_mgr.cancel_with_reason(run_id, action=action, requested_by=requested_by or get_effective_user_id(), expected=record)
        if outcome == CancelOutcome.taken_over:
            # The run was on another worker and is now marked ``error`` in the
            # store.  There is no local stream to drain — return immediately so
            # the client doesn't hang on an SSE subscription this worker can
            # never serve.
            return Response(status_code=202)
        if outcome not in (CancelOutcome.cancelled, CancelOutcome.requested):
            if outcome == CancelOutcome.lease_valid_elsewhere:
                await _raise_lease_valid_elsewhere(run_id, run_mgr, record)
            raise HTTPException(status_code=409, detail=_cancel_conflict_detail(run_id, record, action, outcome))
        if outcome == CancelOutcome.requested and record.store_only and not bridge.supports_cross_process:
            # The request is durable, but this bridge cannot observe the
            # owner's stream. Returning 202 is safer than hanging forever on
            # a process-local subscription.
            return Response(status_code=202)
        if wait and record.task is not None:
            try:
                await record.task
            except (asyncio.CancelledError, Exception):
                pass
            return Response(status_code=204)
        if wait and outcome == CancelOutcome.requested:
            # Cancellation is already requested; a disconnect adds nothing.
            completed = await wait_for_run_completion(
                bridge,
                record,
                request,
                run_mgr,
                apply_on_disconnect=False,
            )
            return Response(status_code=204 if completed else 202)

    return StreamingResponse(
        # Both methods of this handler are join surfaces: a POST carrying an
        # action cancels explicitly above (already gated by
        # require_cancel_permission_when_action), and an action-less join is
        # read-only observation — the creator's cancel-on-disconnect policy
        # must not fire because a joiner closed their connection.
        sse_consumer(bridge, record, request, run_mgr, apply_on_disconnect=False),
        media_type="text/event-stream",
        headers=sse_response_headers(),
    )


# Register POST before GET to preserve the historical route precedence and
# Allow header, while separate signatures keep cancel-only parameters off the
# GET schema. The shared route name keeps generated operationIds stable.
@router.post("/{thread_id}/runs/{run_id}/stream", response_model=None, name="stream_existing_run")
@require_permission("runs", "read", owner_check=True)
async def stream_existing_run(
    thread_id: ThreadId,
    run_id: str,
    request: Request,
    action: Literal["interrupt", "rollback"] | None = Query(default=None, description="Cancel action"),
    wait: int = Query(default=0, description="Block until cancelled (1) or return immediately (0)"),
) -> Response:
    """Join an existing run's SSE stream, optionally cancelling it first."""
    return await _stream_existing_run(thread_id, run_id, request, action=action, wait=wait)


@router.get(
    "/{thread_id}/runs/{run_id}/stream",
    response_model=None,
    dependencies=[Depends(_reject_get_stream_action)],
    name="stream_existing_run",
)
@require_permission("runs", "read", owner_check=True)
async def join_existing_run_stream(thread_id: ThreadId, run_id: str, request: Request) -> Response:
    """Join an existing run's observation-only SSE stream."""
    return await _stream_existing_run(thread_id, run_id, request, action=None, wait=0)


# ---------------------------------------------------------------------------
# Messages / Events / Token usage endpoints
# ---------------------------------------------------------------------------


@router.get("/{thread_id}/messages")
@require_permission("runs", "read", owner_check=True)
async def list_thread_messages(
    thread_id: ThreadId,
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    before_seq: int | None = Query(default=None, ge=1),
    after_seq: int | None = Query(default=None, ge=1),
) -> list[dict]:
    """Return displayable messages for a thread (across all runs), with feedback attached."""
    # Resolve the data-filter id once (None for internal callers on threads
    # with established ownership — see `_run_scope_user_id`); it scopes the
    # feedback query, the hidden-run lookup, the event-store scan and
    # turn-duration injection.
    user_id = await _run_scope_user_id(request, thread_id)
    run_mgr = get_run_manager(request)
    hidden_run_ids = await _default_history_hidden_run_ids(run_mgr, thread_id, user_id=user_id)
    messages, _ = await _scan_visible_thread_messages(
        thread_id,
        limit=limit,
        before_seq=before_seq,
        after_seq=after_seq,
        event_store=get_run_event_store(request),
        user_id=user_id,
        hidden_run_ids=hidden_run_ids,
        include_middleware=True,
        include_extra=False,
        batch_size=THREAD_MESSAGE_LEGACY_SCAN_BATCH,
    )

    # Find the last AI message per run_id. AI messages are persisted by
    # RunJournal with event_type "llm.ai.response" (see runtime/journal.py);
    # the event store returns that value verbatim, so match on it here.
    last_ai_per_run: dict[str, int] = {}  # run_id -> index in messages list
    for i, msg in enumerate(messages):
        if msg.get("event_type") == "llm.ai.response":
            last_ai_per_run[msg["run_id"]] = i

    # Attach feedback to the last AI message of each run. Only query when there
    # is an AI message to attach it to — threads with no completed AI turn yet
    # would otherwise pay for a grouped feedback lookup whose result is unused.
    feedback_map: dict[str, dict] = {}
    if last_ai_per_run:
        feedback_repo = get_feedback_repo(request)
        feedback_map = await feedback_repo.list_by_thread_grouped(thread_id, user_id=await _feedback_user_id(request, thread_id, user_id))

    last_ai_indices = set(last_ai_per_run.values())
    for i, msg in enumerate(messages):
        if i in last_ai_indices:
            run_id = msg["run_id"]
            fb = feedback_map.get(run_id)
            msg["feedback"] = (
                {
                    "feedback_id": fb["feedback_id"],
                    "rating": fb["rating"],
                    "comment": fb.get("comment"),
                }
                if fb
                else None
            )
        else:
            msg["feedback"] = None

    runs = await run_mgr.list_by_thread(thread_id, user_id=user_id)
    run_durations = compute_run_durations(runs)

    stamp_turn_duration_on_last_ai(messages, run_durations, run_outcomes=compute_turn_outcomes(runs), thread_id=thread_id)

    from app.gateway.model_lines import decorate

    return hide_context(request, thread_id, await decorate(get_run_event_store(request), thread_id, messages, hidden_run_ids))


async def _scan_thread_message_page(
    thread_id: str,
    *,
    limit: int,
    before_seq: int | None,
    request: Request,
    user_id: str | None,
) -> tuple[list[dict[str, Any]], bool]:
    """Select the newest ``limit + 1`` page-eligible rows before a cursor."""
    return await read_visible_message_page(
        event_store=get_run_event_store(request),
        run_manager=get_run_manager(request),
        thread_id=thread_id,
        limit=limit,
        before_seq=before_seq,
        user_id=user_id,
        batch_size=THREAD_MESSAGE_PAGE_SCAN_BATCH,
    )


async def _network_card_history(request, thread_id, data, records):
    """Decorate only authorized synth history, outside user-supplied message content."""
    if getattr(getattr(request, "state", None), "agent_conversation_thread_id", None) != thread_id:
        return
    candidate = None
    for row in data:
        row.pop("network_outcome", None)
        message = row.get("content")
        if not isinstance(message, dict):
            continue
        if _is_regenerate_human_message(message):
            reply = read_human_input_response(_message_additional_kwargs(message))
            candidate = None
            run = records.get(row.get("run_id"))
            if run and reply and reply["source"] == "sandbox_network":
                if run.status == "error" and run.stop_reason == "network-request-expired":
                    row["network_outcome"] = "expired"
                elif run.status in {"interrupted", "error"} and reply.get("option_id") == "allow_temporary":
                    if run.stop_reason == "network-allow-unapplied":
                        row["network_outcome"] = "unapplied"
                    elif run.status == "interrupted":
                        candidate = row, reply
        elif card := extract_unanswered_human_input_request([message]):
            candidate = (row, card) if card["source"] == "sandbox_network" else None
    if not candidate:
        return
    from app.gateway.agent_conversations import inspection_for_read
    from app.gateway.checkpoint_lineage import checkpoint_messages
    from app.gateway.services import _open_network_card, build_thread_checkpoint_state_accessor
    from deerflow.agent_instances.network_answers import NetworkRequestExpired, require_original
    from deerflow.sandbox.overwrite import unwrap_sandbox

    row, card = candidate
    execution = await inspection_for_read(request, thread_id)
    if execution is None:
        return
    try:
        accessor, head = await build_thread_checkpoint_state_accessor(request, thread_id=thread_id)
        snapshot = await accessor.aget(head)
        messages = checkpoint_messages(snapshot)
        saved = card.get("option_id") == "allow_temporary"
        if saved:
            # An explicit regeneration may have retired a previously interrupted
            # Allow after its run ended. History only reads that receipt.
            index = next(i for i in reversed(range(len(messages))) if _is_regenerate_human_message(messages[i]))
            fields = _message_additional_kwargs(messages[index])
            if not row.get("run_id") or fields.get("run_id") != row["run_id"] or read_human_input_response(fields) != card:
                return
            messages = messages[:index]
        _open_network_card(messages, card)
        sandbox, _ = unwrap_sandbox(snapshot.values.get("sandbox"))
        try:
            await require_original(execution, sandbox["sandbox_id"])
        except NetworkRequestExpired:
            if not saved:
                row["network_outcome"] = "expired"
            return
        if saved:
            inspect = execution.authority.instances.residents.provider.resident_network_decision
            if await await_drained(asyncio.to_thread(inspect, sandbox["sandbox_id"], card["request_id"], "allow_temporary", action="inspect")) == "retired":
                row["network_outcome"] = "unapplied"
    except Exception:
        # An older page, superseded card or unavailable check proves nothing.
        return


async def _enrich_thread_message_page(
    thread_id: str,
    rows: list[dict[str, Any]],
    *,
    request: Request,
    user_id: str | None,
) -> list[dict[str, Any]]:
    """Attach run-scoped duration and feedback without mutating store rows."""
    data = deepcopy(rows)
    if not data:
        return data

    run_ids = {row["run_id"] for row in data if isinstance(row.get("run_id"), str)}
    run_mgr = get_run_manager(request)
    records = await run_mgr.get_many_by_thread(thread_id, run_ids, user_id=user_id)
    await _network_card_history(request, thread_id, data, records)
    run_durations = compute_run_durations(records.values())

    event_store = get_run_event_store(request)
    last_ai_seq_by_run = await event_store.get_last_visible_ai_seq_by_run(thread_id, run_ids, user_id=user_id)
    feedback_map: dict[str, dict] = {}
    feedback_run_ids = {run_id for row in data if isinstance((run_id := row.get("run_id")), str) and row.get("seq") == last_ai_seq_by_run.get(run_id)}
    if feedback_run_ids:
        feedback_repo = get_feedback_repo(request)
        feedback_map = await feedback_repo.list_by_run_ids(thread_id, feedback_run_ids, user_id=await _feedback_user_id(request, thread_id, user_id))

    for row in data:
        run_id = row.get("run_id")
        row["feedback"] = None
        if row.get("seq") == last_ai_seq_by_run.get(run_id):
            feedback = feedback_map.get(run_id)
            if feedback:
                row["feedback"] = {
                    "feedback_id": feedback["feedback_id"],
                    "rating": feedback["rating"],
                    "comment": feedback.get("comment"),
                }

    # ``turn_duration`` is the run's wall-clock lifetime, not model thinking
    # time — stamp it on the run's LAST visible AI message only so the UI does
    # not repeat the same number on every intermediate AI message of a
    # multi-step turn (#4152). The legacy ``GET /messages`` and ``/history``
    # endpoints already use ``stamp_turn_duration_on_last_ai``; the page
    # endpoint was inlining the equivalent loop but stamping every AI row,
    # which #4163 fixed for the other paths and missed here.
    stamp_turn_duration_on_last_ai(data, run_durations, run_outcomes=compute_turn_outcomes(records.values()), thread_id=thread_id)
    from app.gateway.model_lines import decorate

    return await decorate(event_store, thread_id, data)


@router.get("/{thread_id}/messages/page", response_model=ThreadMessagesPageResponse)
@require_permission("runs", "read", owner_check=True)
async def list_thread_messages_page(
    thread_id: ThreadId,
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    before_seq: int | None = Query(default=None, ge=1),
) -> ThreadMessagesPageResponse:
    """Return a backward page ordered by the thread-global event sequence."""
    if "after_seq" in request.query_params:
        raise HTTPException(status_code=422, detail="after_seq is not supported by this backward-only endpoint")

    user_id = await _run_scope_user_id(request, thread_id)
    rows, has_more = await _scan_thread_message_page(
        thread_id,
        limit=limit,
        before_seq=before_seq,
        request=request,
        user_id=user_id,
    )
    return await _message_page_response(request, thread_id, rows, has_more, user_id)


async def _message_page_response(request, thread_id, rows, has_more, user_id):
    data = hide_context(request, thread_id, await _enrich_thread_message_page(thread_id, rows, request=request, user_id=user_id))
    # Access can be revoked during checkpoint or relay inspection.
    if getattr(request.state, "agent_conversation_thread_id", None) == thread_id and not await require_conversation(request, thread_id):
        raise HTTPException(status_code=404, detail=f"Thread {thread_id} not found")
    return ThreadMessagesPageResponse(
        data=data,
        has_more=has_more,
        next_before_seq=data[0]["seq"] if has_more else None,
    )


@router.get("/{thread_id}/runs/{run_id}/messages", response_model=dict)
@require_permission("runs", "read", owner_check=True)
async def list_run_messages(
    thread_id: ThreadId,
    run_id: str,
    request: Request,
    limit: int = Query(default=50, le=200, ge=1),
    before_seq: int | None = Query(default=None, ge=1),
    after_seq: int | None = Query(default=None, ge=1),
) -> dict | Response:
    """Return paginated messages for a specific run.

    Response: { data: [...], has_more: bool }
    """
    from app.gateway.model_lines import decorate_run

    if strict_channel_read(request):
        async with channel_read_scope(request, thread_id) as owner:
            try:
                record = await get_run_manager(request).get(run_id, user_id=owner, require_store=True, raise_on_store_error=True)
                if record is None:
                    raise ChannelReadMissing()
                validate_channel_record(record, owner=owner, thread_id=thread_id)
                if record.run_id != run_id:
                    raise ChannelExecutionProofError()
                rows = await await_drained(get_run_event_store(request).list_messages_by_run(thread_id, run_id, limit=limit + 1, before_seq=before_seq, after_seq=after_seq))
                validate_channel_messages(rows, owner=owner, thread_id=thread_id, run_id=run_id, limit=limit + 1, before_seq=before_seq, after_seq=after_seq)
                data, has_more = trim_run_message_page(rows, limit=limit, after_seq=after_seq)
                data = await await_drained(decorate_run(get_run_event_store(request), request, thread_id, data, owner))
                return JSONResponse({"data": hide_context(request, thread_id, data), "has_more": has_more}, headers=channel_read_headers())
            except (ChannelReadDenied, ChannelReadMissing):
                raise
            except Exception:
                raise channel_lookup_unavailable() from None
    await _require_run_visible_to_scope(run_id, thread_id, request)
    user_id = await _run_scope_user_id(request, thread_id)
    event_store = get_run_event_store(request)
    rows = await event_store.list_messages_by_run(
        thread_id,
        run_id,
        limit=limit + 1,
        before_seq=before_seq,
        after_seq=after_seq,
        user_id=user_id,
    )
    data, has_more = trim_run_message_page(rows, limit=limit, after_seq=after_seq)

    if data:
        run_mgr = get_run_manager(request)
        record = await run_mgr.get(run_id)
        records = [record] if record else []
        data = await decorate_run(event_store, request, thread_id, data, user_id)
        stamp_turn_duration_on_last_ai(data, compute_run_durations(records), run_outcomes=compute_turn_outcomes(records), thread_id=thread_id)

    return {"data": hide_context(request, thread_id, data), "has_more": has_more}


def _archive_response_chunks(result: ArtifactArchiveResult):
    try:
        while chunk := result.file.read(1024 * 1024):
            yield chunk
    finally:
        result.file.close()


async def _build_archive_without_abandoning_worker(
    outputs_dir,
    user_data_dir,
    presented_paths: list[str],
    *,
    extra_reserved_dir_names: set[str],
    descriptor_sources=None,
) -> ArtifactArchiveResult:
    if _artifact_archive_slots.locked():
        raise ArtifactArchiveError("Too many artifact archives are being created; try again shortly", 429)
    await _artifact_archive_slots.acquire()
    build_task = asyncio.create_task(
        asyncio.to_thread(
            build_artifact_archive,
            outputs_dir,
            presented_paths,
            user_data_dir=user_data_dir,
            extra_reserved_dir_names=extra_reserved_dir_names,
            **({"descriptor_sources": descriptor_sources} if descriptor_sources is not None else {}),
        )
    )
    try:
        return await asyncio.shield(build_task)
    except asyncio.CancelledError:
        while not build_task.done():
            try:
                await asyncio.shield(build_task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not build_task.cancelled():
            try:
                build_task.result().file.close()
            except Exception:
                pass
        raise
    finally:
        _artifact_archive_slots.release()


def _presented_files_from_delivery(events: list[dict]) -> list[str]:
    from deerflow.runtime.runs.delivery import presented_paths

    if len(events) != 1:
        raise HTTPException(status_code=409, detail="This response has no verified artifact delivery")
    content = events[0].get("content")
    presented = presented_paths(content) if isinstance(content, dict) else []
    if not presented:
        raise HTTPException(status_code=409, detail="This response has no verified artifact delivery")
    return presented


async def _archive_presented_paths(thread_id: ThreadId, run_id: str, request: Request) -> list[str]:
    user_id = await _run_scope_user_id(request, thread_id)
    run = await get_run_store(request).get(run_id, user_id=user_id)
    if run is None or run.get("thread_id") != thread_id or run.get("operation_kind", "run") != "run":
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    if run.get("status") in {RunStatus.pending.value, RunStatus.running.value}:
        raise HTTPException(status_code=409, detail="This run has not finished")

    events = await get_run_event_store(request).list_events(
        thread_id,
        run_id,
        event_types=["run.delivery"],
        limit=2,
        user_id=user_id,
    )
    return _presented_files_from_delivery(events)


@router.get(
    "/{thread_id}/runs/{run_id}/artifacts/archive",
    response_model=ArtifactArchiveManifestResponse,
)
@require_permission("runs", "read", owner_check=True, require_existing=True)
async def get_run_artifact_archive_manifest(
    thread_id: ThreadId,
    run_id: str,
    request: Request,
) -> ArtifactArchiveManifestResponse:
    """Return the verified terminal delivery count used by the archive."""
    await _require_run_visible_to_scope(run_id, thread_id, request)
    presented_paths = await _archive_presented_paths(thread_id, run_id, request)
    return ArtifactArchiveManifestResponse(file_count=len(dict.fromkeys(presented_paths)))


@router.post("/{thread_id}/runs/{run_id}/artifacts/archive")
@require_permission("runs", "read", owner_check=True, require_existing=True)
async def create_run_artifact_archive(
    thread_id: ThreadId,
    run_id: str,
    request: Request,
) -> StreamingResponse:
    """Download the current contents of the files presented by one terminal run."""
    if getattr(request.app.state, "storage_spaces_enabled", False) is True:
        from app.gateway.native_artifact_archive import native_run_archive

        return await native_run_archive(request, thread_id, run_id)
    from app.gateway.chat_files import require_legacy_file_operation

    await require_legacy_file_operation(request, thread_id)
    await _require_run_visible_to_scope(run_id, thread_id, request)
    presented_paths = await _archive_presented_paths(thread_id, run_id, request)

    raw_owner_user_id = get_trusted_internal_owner_user_id(request)
    effective_user_id = make_safe_user_id(raw_owner_user_id) if raw_owner_user_id else get_effective_user_id()
    try:
        app_config = await safe_app_config_async()
    except SandboxAuthorizationError as exc:
        raise HTTPException(status_code=503, detail="Artifact archive is temporarily unavailable") from exc
    custom_tool_output_dir = getattr(getattr(app_config, "tool_output", None), "storage_subdir", None)
    extra_reserved_dir_names = {custom_tool_output_dir} if isinstance(custom_tool_output_dir, str) else set()
    paths = get_paths()
    user_data_dir = paths.sandbox_user_data_dir(thread_id, user_id=effective_user_id)
    outputs_dir = paths.sandbox_outputs_dir(thread_id, user_id=effective_user_id)

    try:
        async with get_run_manager(request).reserve_thread_operation(
            thread_id,
            kind=ThreadOperationKind.artifact_archive,
            user_id=effective_user_id,
        ):
            result = await _build_archive_without_abandoning_worker(
                outputs_dir,
                user_data_dir,
                presented_paths,
                extra_reserved_dir_names=extra_reserved_dir_names,
            )
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail="Artifacts are currently being modified; try again shortly") from exc
    except ArtifactArchiveError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    safe_run_id = re.sub(r"[^A-Za-z0-9_-]", "", run_id)[:32] or "run"
    logger.info(
        "Created artifact archive thread_id=%s run_id=%s members=%d input_bytes=%d output_bytes=%d",
        sanitize_log_param(thread_id),
        sanitize_log_param(run_id),
        result.member_count,
        result.input_bytes,
        result.size,
    )
    return StreamingResponse(
        _archive_response_chunks(result),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="artifacts-{safe_run_id}.zip"',
            "Content-Length": str(result.size),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
        background=BackgroundTask(result.file.close),
    )


@router.get("/{thread_id}/runs/{run_id}/events", response_model=list[dict])
@require_permission("runs", "read", owner_check=True)
async def list_run_events(
    thread_id: ThreadId,
    run_id: str,
    request: Request,
    event_types: str | None = Query(default=None),
    task_id: str | None = Query(default=None),
    limit: int = Query(default=500, ge=1, le=2000),
    after_seq: int | None = Query(default=None, ge=1),
) -> list[dict] | Response:
    """Return the full event stream for a run (debug/audit).

    ``task_id`` + ``after_seq`` let the subtask card page through one subagent
    task's persisted steps without the run-wide ``limit`` truncating the tail (#3779).
    A chat app's strict read gets its own run's ``run.error`` events alone.
    """
    if strict_channel_read(request):
        if event_types != "run.error" or task_id is not None or after_seq is not None or limit > CHANNEL_RUN_ERROR_LIMIT:
            raise HTTPException(status_code=422, detail="A channel reads only a run's run.error events")
        async with channel_read_scope(request, thread_id) as owner:
            try:
                record = await get_run_manager(request).get(run_id, user_id=owner, require_store=True, raise_on_store_error=True)
                if record is None:
                    raise ChannelReadMissing()
                validate_channel_record(record, owner=owner, thread_id=thread_id)
                if record.run_id != run_id:
                    raise ChannelExecutionProofError()
                rows = await await_drained(get_run_event_store(request).list_events(thread_id, run_id, event_types=["run.error"], limit=limit))
                validate_channel_run_errors(rows, owner=owner, thread_id=thread_id, run_id=run_id, limit=limit)
                # The channel service classifies failures for delivery. An owner
                # requesting this same response format still gets their own view.
                service = getattr(request.state, "auth_source", None) == AUTH_SOURCE_INTERNAL and getattr(request.state.user, "system_role", None) == INTERNAL_SYSTEM_ROLE
                if not service and not administrator_session(request):
                    from deerflow.models.call_failures import person_view_of_run_events

                    rows = person_view_of_run_events(rows, None)
                kept = ("seq", "event_type", "category", "content", "metadata")
                return JSONResponse([{key: row[key] for key in kept} for row in rows], headers=channel_read_headers())
            except (ChannelReadDenied, ChannelReadMissing):
                raise
            except Exception:
                raise channel_lookup_unavailable() from None
    await _require_run_visible_to_scope(run_id, thread_id, request)
    user_id = await _run_scope_user_id(request, thread_id)
    event_store = get_run_event_store(request)
    if event_types:
        # Split on commas and normalise each entry: the value goes straight into
        # a SQL ``IN``, so a padded entry ("message, tool") would silently match
        # nothing and return a 200 with a truncated audit trail. Blank entries
        # carry no intent and are dropped; a filter that reduces to nothing is
        # the same as no filter, matching the empty-string case above.
        types = [name for entry in event_types.split(",") if (name := entry.strip())]
        if len(types) > MAX_EVENT_TYPE_FILTERS:
            raise HTTPException(
                status_code=422,
                detail=f"event_types accepts at most {MAX_EVENT_TYPE_FILTERS} values",
            )
        types = types or None
    else:
        types = None
    events = await event_store.list_events(
        thread_id,
        run_id,
        event_types=types,
        task_id=task_id,
        limit=limit,
        after_seq=after_seq,
        user_id=user_id,
    )
    events = [
        {
            **event,
            "metadata": redact_metadata_secrets(event.get("metadata")),
        }
        if isinstance(event, dict) and "metadata" in event
        else event
        for event in events
    ]
    if events and administrator_session(request):
        from deerflow.models.call_failures import without_opaque_run_messages

        events = [without_opaque_run_messages(event) for event in events]
    elif events:
        # Only an administrator's own session reads which model provider a failed call went to, or an error's own words.
        from deerflow.config.app_config import get_app_config
        from deerflow.models.call_failures import person_view_of_run_events

        app_config = None
        if any(isinstance(event, dict) and event.get("event_type") == "llm.error" for event in events):
            try:
                app_config = await asyncio.to_thread(get_app_config)
            except Exception:
                pass  # No current rows to name for a failed call.
        events = person_view_of_run_events(events, app_config)
    return hide_context(request, thread_id, events)


@router.get("/{thread_id}/runs/{run_id}/workspace-changes")
@require_permission("runs", "read", owner_check=True)
async def get_run_workspace_changes(
    thread_id: ThreadId,
    run_id: str,
    request: Request,
    include_files: bool = Query(default=True),
    include_diff: bool = Query(default=True),
) -> dict:
    """Return workspace/output file changes recorded for one run."""
    await _require_run_visible_to_scope(run_id, thread_id, request)
    user_id = await _run_scope_user_id(request, thread_id)
    event_store = get_run_event_store(request)
    return await get_workspace_changes_response(
        event_store,
        thread_id,
        run_id,
        include_files=include_files,
        include_diff=include_diff,
        user_id=user_id,
    )


async def _add_batch_item_usage(request: Request, agg: dict[str, Any], thread_id: str, user_id: str | None) -> dict[str, Any]:
    """Add the thread's subagent batch items to a run-based token aggregate.

    Batch items run outside any run, so the run store never sees their tokens.
    They count as subagent work; ``runs`` per model stays a count of runs.
    """
    repo = getattr(request.app.state, "subagent_batch_repo", None)
    if repo is None:
        return agg
    items = await repo.list_item_token_usage(user_id=user_id, thread_id=thread_id)
    if not items:
        return agg
    from app.gateway.model_usage import batch_rows
    from deerflow.config import get_app_config

    rows = None if administrator_session(request) else await batch_rows(get_app_config)
    agg = {**agg, "by_model": {model: dict(entry) for model, entry in agg.get("by_model", {}).items()}, "by_caller": dict(agg.get("by_caller", {}))}
    for item in items:
        agg["total_tokens"] = agg.get("total_tokens", 0) + item["total_tokens"]
        agg["total_input_tokens"] = agg.get("total_input_tokens", 0) + item["input_tokens"]
        agg["total_output_tokens"] = agg.get("total_output_tokens", 0) + item["output_tokens"]
        agg["by_caller"]["subagent"] = agg["by_caller"].get("subagent", 0) + item["total_tokens"]
        label = (item["model_name"] or "unknown") if rows is None else rows.get(item["model_name"])
        if label is None:
            continue
        entry = agg["by_model"].setdefault(label, {"tokens": 0, "runs": 0})
        entry["tokens"] = entry.get("tokens", 0) + item["total_tokens"]
    agg["total_batch_items"] = len({item["item_id"] for item in items})
    return agg


@router.get("/{thread_id}/token-usage", response_model=ThreadTokenUsageResponse)
@require_permission("threads", "read", owner_check=True)
async def thread_token_usage(
    thread_id: ThreadId,
    request: Request,
    include_active: bool = Query(default=False, description="Include running run progress snapshots"),
) -> ThreadTokenUsageResponse:
    """Thread-level token usage aggregation."""
    run_store = get_run_store(request)
    scope_user_id = await _run_scope_user_id(request, thread_id)
    agg = await run_store.aggregate_tokens_by_thread(thread_id, include_active=include_active, user_id=scope_user_id, by_row=not administrator_session(request))
    agg = await _add_batch_item_usage(request, agg, thread_id, scope_user_id)
    context_usage = await build_context_usage(request, thread_id, run_store, user_id=scope_user_id)
    return ThreadTokenUsageResponse(thread_id=thread_id, context_usage=context_usage, **agg)


class ConversationAcknowledgement(BaseModel):
    position: str = Field(min_length=1, max_length=2048)


@router.get("/{thread_id}/messages/view")
@require_permission("threads", "read", owner_check=True, require_existing=True)
@require_permission("runs", "read", owner_check=True, require_existing=True)
async def newest_conversation_view(thread_id: ThreadId, request: Request, limit: int = Query(default=50, ge=1, le=200)):
    """The newest page with an acknowledgement valid only for this participation."""
    from app.gateway.colleague_reads import confirm_view, position
    from deerflow.agent_instances.hidden_context import is_hidden_context

    if set(request.query_params) - {"limit"}:
        raise HTTPException(422, "A position requires the newest page")
    scope, token = await position(request, thread_id)
    user_id = await _run_scope_user_id(request, thread_id)
    rows, more = await read_visible_message_page(
        event_store=get_run_event_store(request),
        run_manager=get_run_manager(request),
        thread_id=thread_id,
        user_id=user_id,
        limit=limit,
        batch_size=THREAD_MESSAGE_PAGE_SCAN_BATCH,
        bounded_replays=True,
        message_filter=lambda row: not is_hidden_context(row),
    )
    page = await _message_page_response(request, thread_id, rows, more, user_id)
    await confirm_view(request, thread_id, scope, rows)
    return {**page.model_dump(), "position": token}


@router.post("/{thread_id}/messages/acknowledge")
@require_permission("threads", "read", owner_check=True, require_existing=True)
@require_permission("runs", "read", owner_check=True, require_existing=True)
async def acknowledge_conversation(thread_id: ThreadId, request: Request, body: ConversationAcknowledgement):
    from app.gateway.colleague_reads import acknowledge

    return await acknowledge(request, thread_id, body.position)
