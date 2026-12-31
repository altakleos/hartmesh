"""Background agent execution.

Runs an agent graph inside an ``asyncio.Task``, publishing events to
a :class:`StreamBridge` as they are produced.

Uses ``graph.astream(stream_mode=[...])`` which gives correct full-state
snapshots for ``values`` mode, proper ``{node: writes}`` for ``updates``,
and ``(chunk, metadata)`` tuples for ``messages`` mode.

Note: ``events`` mode is rejected by the gateway — it requires
``graph.astream_events()`` which cannot simultaneously produce ``values``
snapshots.  The JS open-source LangGraph API server works around this via
internal checkpoint callbacks that are not exposed in the Python public API.
"""

from __future__ import annotations

import asyncio
import copy
import gc
import inspect
import logging
import os
import sys
import threading
import time
import weakref
from collections.abc import AsyncIterator, Callable, Coroutine, Mapping
from contextlib import AbstractAsyncContextManager, AsyncExitStack
from contextvars import Context
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Final, Literal, cast
from uuid import uuid4

from deerflow_extension_api.agent_runs import AGENT_RUNS_CONTEXT_KEY
from langchain_core.messages import AIMessage, AIMessageChunk
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.errors import GraphRecursionError
from langgraph.types import Command, Overwrite, StateSnapshot

from deerflow.access import run_scope
from deerflow.access import schedules as schedules_access
from deerflow.agent_instances.thinking_view import LiveThinking
from deerflow.agents.goal_state import GoalEvaluation, GoalState
from deerflow.agents.interaction_policy import RunInteractionPolicy, resolve_run_interaction_policy
from deerflow.agents.memory.lookups import LOOKUPS_KEY, RUN_LOOKUPS_CONTEXT_KEY, RunLookups
from deerflow.agents.middlewares.input_sanitization_middleware import neutralize_untrusted_tags
from deerflow.agents.middlewares.tool_error_handling_middleware import TOOL_REFUSAL_REASON_CONTEXT_KEY
from deerflow.config.app_config import AppConfig
from deerflow.config.database_config import CheckpointChannelMode
from deerflow.constants import CONVERSATION_READER_CONTEXT_KEY, TOOL_RESULTS_DIRNAME, WHO_CAN_SEE_CONTEXT_KEY
from deerflow.knowledge_scope import KNOWLEDGE_SCOPE_RUNTIME_KEY, execution_scope
from deerflow.mcp_scope import (
    THREAD_INCARNATION_CONTEXT_KEY,
    THREAD_INCARNATION_METADATA_GUARD_KEY,
)
from deerflow.models.response_view import serialize_for_stream
from deerflow.runtime import result_history
from deerflow.runtime.checkpoint_mode import (
    aensure_checkpoint_mode_compatible,
    inject_checkpoint_mode,
)
from deerflow.runtime.checkpoint_state import (
    CheckpointStateAccessor,
    build_state_mutation_graph,
    graph_reducer_channels,
    graph_state_schema,
    graph_writable_channels,
    root_checkpoint_id,
)
from deerflow.runtime.context_keys import (
    AGENT_AUTH_CONTEXT_KEY,
    CHECKPOINT_AGENT_NAME_METADATA_KEY,
    CURRENT_RUN_PRE_EXISTING_MESSAGE_IDS_KEY,
    DEFAULT_AGENT_NAME_METADATA_VALUE,
    PROJECT_CONTEXT_KEY,
    STORAGE_PROVIDER_CONTEXT_KEY,
    checkpoint_agent_binding_metadata,
)
from deerflow.runtime.customer_administration import (
    CUSTOMER_ADMINISTRATION_CONTEXT_KEY,
    CUSTOMER_MANAGEMENT_ACTOR_CONTEXT_KEY,
    DENIED_CUSTOMER_ADMINISTRATION,
    CustomerAdministrationPolicy,
    CustomerManagementActor,
    bind_customer_administration_policy,
    bind_customer_management_actor,
    bind_customer_management_actor_role,
    customer_management_actor_role,
)
from deerflow.runtime.events.message_identity import attach_message_seq, message_identity
from deerflow.runtime.events.producer import current_producer, publisher_scope, run_producer_context
from deerflow.runtime.events.store.base import RunEventStoreNotCommittedError
from deerflow.runtime.goal import (
    DEFAULT_MAX_GOAL_CONTINUATIONS,
    DEFAULT_MAX_NO_PROGRESS_CONTINUATIONS,
    GoalEvaluationFormatError,
    GoalWriteConflict,
    _call_checkpointer_method,
    _is_visible_message,
    _message_type,
    attach_goal_evaluation,
    build_goal_outcome,
    build_goal_state,
    compute_no_progress_count,
    create_goal_evaluator_model,
    evaluate_goal_completion,
    goal_thread_lock,
    latest_visible_assistant_message_id,
    latest_visible_assistant_signature,
    make_goal_continuation_message,
    read_thread_goal,
    should_continue_goal,
    visible_assistant_text,
    visible_conversation_signature,
    wake_goal_after_external_wait,
    write_thread_goal,
)
from deerflow.runtime.goal_progress import observe_goal_operations, starts_goal_turn
from deerflow.runtime.keyed_lock import AsyncKeyedLockTable
from deerflow.runtime.presented_files import RUNTIME_PRESENTED_FILES_CONTEXT_KEY
from deerflow.runtime.run_origin import origin_kind_of
from deerflow.runtime.runs.capture_io import CaptureIOClosed, CaptureIOOwner, CaptureIOUnsupported, capture_io_scope, current_capture_io_owner, run_capture_io
from deerflow.runtime.runs.schemas import GOAL_RUN_HARD_STOP_REASONS, MODEL_STREAM_INTERRUPTED_STOP_REASON
from deerflow.runtime.runs.stream_cleanup import close_agent_stream
from deerflow.runtime.runs.terminal import MODEL_REFUSED_ERROR_REASONS, MODEL_REFUSED_STOP_REASON, failure_chain
from deerflow.runtime.stream_bridge import StreamBridge
from deerflow.runtime.stream_modes import normalize_stream_modes, to_langgraph_stream_modes
from deerflow.runtime.turn_phases import TurnPhase, TurnPhaseCallbackHandler, current_turn_phases, mark_phase, phase_span
from deerflow.runtime.user_context import get_current_user, get_effective_user_id, resolve_runtime_user_id
from deerflow.sandbox.lease import SANDBOX_SERVER_OWNED_CONTEXT_KEYS, register_sandbox_prewarm_cleanup
from deerflow.scheduler.runtime import SCHEDULER_CAPABILITY_CONTEXT_KEY, SchedulerRunCapability
from deerflow.trace_context import DEERFLOW_TRACE_METADATA_KEY, ensure_trace_id, resolve_trace_id
from deerflow.tracing import inject_langfuse_metadata
from deerflow.utils.assembly_io import run_assembly
from deerflow.utils.messages import is_unfinished_tool_reply, message_to_text
from deerflow.utils.storable_text import error_text
from deerflow.workspace_changes import capture_output_snapshot, capture_workspace_snapshot, get_changed_output_paths, record_workspace_changes
from deerflow.workspace_changes.handoff import bind_output_snapshot
from deerflow.workspace_changes.types import WorkspaceSnapshot

from .delivery import DELIVERY_INCOMPLETE_STOP_REASON, DELIVERY_SCAN_INCOMPLETE_ERROR, output_scan_incomplete, publish_delivery_failure
from .inventory_finalization import InventoryCleanupOutcome
from .manager import GATEWAY_STOP_REASON, ConflictError, RunManager, RunRecord, RunStartOutcome, RunStartupPhase
from .naming import resolve_root_run_name
from .output import OUTPUT_CAPTURE_KEY, OutputEvidenceError, TextOutputReceipt, capture_from_kwargs, receipt_from_kwargs, validate_receipt_status
from .output_capture import OutputCaptureObserver
from .output_inventory import inventory_evidence_from_kwargs, validate_inventory_pair
from .output_inventory_capture import OutputInventoryCapture, persist_output_inventory
from .output_source import read_durable_output_source
from .output_view import NoAdmittedOutputViewLease, OutputViewQualifier, OutputViewRequest
from .preview import attach_preview_span
from .schemas import GOAL_RUN_HARD_STOP_REASONS as _GOAL_RUN_HARD_STOP_REASONS
from .schemas import RunStatus, ThreadOperationKind
from .store.base import canonical_run_created_at

if TYPE_CHECKING:
    from deerflow.runtime.journal import RunJournal


logger = logging.getLogger(__name__)
_THREAD_INCARNATION_UNSET = object()
_MISSING_BRIDGE_METHOD = object()


def _declared_bridge_method(bridge: Any, name: str) -> Any | None:
    """Return a real bridge method without triggering dynamic mock attributes."""
    if inspect.getattr_static(bridge, name, _MISSING_BRIDGE_METHOD) is _MISSING_BRIDGE_METHOD:
        return None
    method = getattr(bridge, name, None)
    return method if callable(method) else None


def _log_cancelled_stream_close_failure(
    exc: asyncio.CancelledError,
    *,
    run_id: str,
    abort_requested: bool,
) -> None:
    close_failure = exc.__cause__
    if not isinstance(close_failure, Exception):
        return
    log = logger.warning if abort_requested else logger.debug
    message = "Could not close aborted agent stream for run %s" if abort_requested else "Could not close agent stream for run %s"
    log(
        message,
        run_id,
        exc_info=(type(close_failure), close_failure, close_failure.__traceback__),
    )


_checkpoint_locks = AsyncKeyedLockTable[str]()

# Completed LangGraph runs can leave callback Contexts and AsyncPregelLoop
# instances in unreachable reference cycles. They are collectable, but a busy
# Gateway may promote those cycles into older GC generations faster than the
# automatic collector revisits them, producing a rising post-GC heap floor.
# Coalesce terminal full collections so the cycles have a bounded lifetime
# without paying for a stop-the-world collection on every run.
_TERMINAL_CYCLE_COLLECTION_INTERVAL_SECONDS = 10.0
_TERMINAL_CYCLE_COLLECTION_INFO_THRESHOLD_SECONDS = 0.1
_terminal_cycle_collection_guard = threading.Lock()
_terminal_cycle_collection_last_at = time.monotonic()
_terminal_cycle_collection_scheduled_loops: weakref.WeakSet[asyncio.AbstractEventLoop] = weakref.WeakSet()


def _create_contextless_task(coro: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
    """Schedule terminal housekeeping without retaining the run's ContextVars."""
    return asyncio.create_task(coro, context=Context())


def _schedule_terminal_cycle_collection() -> None:
    """Coalesce full cyclic-GC passes after completed LangGraph runs."""
    loop = asyncio.get_running_loop()
    with _terminal_cycle_collection_guard:
        if loop in _terminal_cycle_collection_scheduled_loops:
            return
        elapsed = time.monotonic() - _terminal_cycle_collection_last_at
        delay = max(0.0, _TERMINAL_CYCLE_COLLECTION_INTERVAL_SECONDS - elapsed)
        _terminal_cycle_collection_scheduled_loops.add(loop)

    async def _collect() -> None:
        global _terminal_cycle_collection_last_at

        try:
            with _terminal_cycle_collection_guard:
                now = time.monotonic()
                if now - _terminal_cycle_collection_last_at < _TERMINAL_CYCLE_COLLECTION_INTERVAL_SECONDS:
                    return
                _terminal_cycle_collection_last_at = now

            started_at = time.perf_counter()
            # Do not run a heap walk synchronously from the event-loop timer.
            # CPython's collector can still contend for the GIL, so surface slow
            # passes below rather than claiming this removes every pause.
            collected = await loop.run_in_executor(None, gc.collect)
            duration = time.perf_counter() - started_at
            if duration >= _TERMINAL_CYCLE_COLLECTION_INFO_THRESHOLD_SECONDS:
                logger.info(
                    "Terminal cyclic GC collected %d object(s) in %.3f seconds",
                    collected,
                    duration,
                )
            else:
                logger.debug(
                    "Terminal cyclic GC collected %d object(s) in %.3f seconds",
                    collected,
                    duration,
                )
        finally:
            with _terminal_cycle_collection_guard:
                _terminal_cycle_collection_scheduled_loops.discard(loop)

    def _start_collection() -> None:
        _create_contextless_task(_collect())

    # A blank Context prevents the timer itself from retaining the completed
    # run. The loop owns the TimerHandle; the WeakSet never keeps a test or
    # short-lived embedded-client event loop alive.
    loop.call_later(delay, _start_collection, context=Context())


def _remove_callback(config: dict[str, Any], handler: Any) -> None:
    callbacks = config.get("callbacks")
    if isinstance(callbacks, list):
        callbacks[:] = [callback for callback in callbacks if callback is not handler]
        return
    remove_handler = getattr(callbacks, "remove_handler", None)
    if callable(remove_handler):
        try:
            remove_handler(handler)
        except Exception:
            logger.debug("could not detach terminal callback", exc_info=True)


def _release_run_scoped_references(
    configs: list[dict[str, Any]],
    runtime_context: dict[str, Any] | None,
    journal: Any | None,
) -> None:
    """Remove worker-owned graph references once durable finalization is done."""
    internal_context_keys = {
        CUSTOMER_ADMINISTRATION_CONTEXT_KEY,
        CUSTOMER_MANAGEMENT_ACTOR_CONTEXT_KEY,
        "__run_journal",
        "__agent_execution",
        "__run_input_control",
        CURRENT_RUN_PRE_EXISTING_MESSAGE_IDS_KEY,
        CONVERSATION_READER_CONTEXT_KEY,
        WHO_CAN_SEE_CONTEXT_KEY,
        STORAGE_PROVIDER_CONTEXT_KEY,
        SCHEDULER_CAPABILITY_CONTEXT_KEY,
        AGENT_RUNS_CONTEXT_KEY,
        AGENT_AUTH_CONTEXT_KEY,
        RUN_LOOKUPS_CONTEXT_KEY,
    }
    try:
        from deerflow.extensions import EXTENSION_SNAPSHOT_CONTEXT_KEY

        internal_context_keys.add(EXTENSION_SNAPSHOT_CONTEXT_KEY)
    except Exception:
        pass
    try:
        from deerflow_extension_api import EXTENSION_TASK_STORE_KEY

        internal_context_keys.add(EXTENSION_TASK_STORE_KEY)
    except Exception:
        pass

    seen_configs: set[int] = set()
    handlers = [journal] if journal is not None else []
    for runnable_config in configs:
        if not isinstance(runnable_config, dict) or id(runnable_config) in seen_configs:
            continue
        seen_configs.add(id(runnable_config))
        configurable = runnable_config.get("configurable")
        if isinstance(configurable, dict):
            configurable.pop("__pregel_runtime", None)
            configurable.pop("__agent_execution", None)
            configurable.pop(CONVERSATION_READER_CONTEXT_KEY, None)
            configurable.pop(WHO_CAN_SEE_CONTEXT_KEY, None)
            configurable.pop(SCHEDULER_CAPABILITY_CONTEXT_KEY, None)
            configurable.pop(AGENT_RUNS_CONTEXT_KEY, None)
            configurable.pop(AGENT_AUTH_CONTEXT_KEY, None)
        context = runnable_config.get("context")
        if isinstance(context, dict):
            for key in internal_context_keys:
                context.pop(key, None)
        for handler in handlers:
            _remove_callback(runnable_config, handler)

    if isinstance(runtime_context, dict):
        for key in internal_context_keys:
            runtime_context.pop(key, None)


def _checkpoint_thread_lock(thread_id: str) -> AbstractAsyncContextManager[None]:
    """Serialize checkpoint mutations for one thread without blocking goal commands."""
    return _checkpoint_locks.hold(thread_id)


_DELIVERY_RECEIPT_RETRY_DELAYS_SECONDS = (0.1, 0.5)
_EXTENSION_TASK_NOTIFY_TIMEOUT_SECONDS = 3.0


def _project_background_tasks(task_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build the bounded model-state projection without trusting display names."""
    return [
        {
            "task_id": row["id"],
            "task_name": neutralize_untrusted_tags(str(row["task_name"])),
            "status": row["status"],
            "updated_at": row["updated_at"],
        }
        for row in task_rows
    ]


async def _persist_delivery_receipt(
    event_store: Any,
    *,
    thread_id: str,
    run_id: str,
    content: dict[str, Any],
) -> bool:
    """Persist a terminal receipt with short bounded retries.

    The owning worker still knows the real terminal outcome and renews its
    lease while this coroutine runs. Retrying here handles transient event
    store failures without handing a successful run to orphan recovery, which
    cannot reconstruct either the terminal status or the detailed receipt.
    """
    attempts = len(_DELIVERY_RECEIPT_RETRY_DELAYS_SECONDS) + 1
    for attempt in range(attempts):
        try:
            with publisher_scope("run.delivery"):
                await event_store.put_if_absent(
                    thread_id=thread_id,
                    run_id=run_id,
                    event_type="run.delivery",
                    category="outputs",
                    content=content,
                )
            return True
        except Exception:
            if attempt == attempts - 1:
                logger.warning(
                    "Failed to persist delivery receipt for run %s after %d attempts; applying terminal delivery semantics without a receipt",
                    run_id,
                    attempts,
                    exc_info=True,
                )
                return False
            delay = _DELIVERY_RECEIPT_RETRY_DELAYS_SECONDS[attempt]
            logger.warning(
                "Failed to persist delivery receipt for run %s (attempt %d/%d); retrying in %.1fs",
                run_id,
                attempt + 1,
                attempts,
                delay,
                exc_info=True,
            )
            await asyncio.sleep(delay)

    return False  # pragma: no cover - loop always returns


_DELIVERY_INCOMPLETE_ERROR = "Artifact delivery incomplete: no produced output artifact was presented"
_DELIVERY_RECEIPT_FAILED_ERROR = "Artifact delivery verification failed: terminal delivery receipt could not be persisted"
_SCHEDULED_GOAL_CLEANUP_FAILED_ERROR = "Scheduled goal cleanup failed"
# The run's error when it used up its step budget begins with these words.
STEP_LIMIT_ERROR_PREFIX = "The run stopped at its step limit"
# The run's own fixed errors: they say nothing of what an error held.
FIXED_RUN_ERRORS = frozenset({_DELIVERY_RECEIPT_FAILED_ERROR, _SCHEDULED_GOAL_CLEANUP_FAILED_ERROR, "LLM provider failed after retries", "Rolled back by user", "Capture I/O profile is unsupported"})
_RECURSION_CAPPED_STOP_REASON = "recursion_capped"
# Stream error frames and the /wait error envelope share one name for a run that
# ends in error without an exception; the Gateway spells it the same way.
_RUN_ERROR_NAME = "RunError"
_RECURSION_CAPPED_LISTED_OUTPUTS = 5


_GRAPH_INVOCATION_KEY = "deerflow_graph_invocation_id"


async def _graph_stream_events(stream: AsyncIterator[Any], accessor: CheckpointStateAccessor, thread_id: str, invocation_id: str, journal: RunJournal | None = None) -> AsyncIterator[Any]:
    """Accept a step-boundary completion only with this invocation's idle root checkpoint."""
    try:
        async for event in stream:
            yield event
    except GraphRecursionError as error:
        completed = None
        try:
            if accessor.checkpointer is not None:
                snapshot = await accessor.aget({"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})
                if (
                    isinstance(snapshot, StateSnapshot)
                    and snapshot.metadata
                    and snapshot.metadata.get("source") == "loop"
                    and snapshot.metadata.get(_GRAPH_INVOCATION_KEY) == invocation_id
                    and not snapshot.next
                    and not snapshot.tasks
                    and not snapshot.interrupts
                ):
                    completed = snapshot
        except Exception:
            logger.debug("Could not verify the checkpoint at the graph step limit", exc_info=True)
        finally:
            if journal is not None:
                try:
                    journal.record_step_limit_outcome(error, completed)
                except Exception:
                    logger.warning("Could not journal the graph step-limit outcome", exc_info=True)
        if completed is None:
            raise


def _recursion_capped_message(recursion_limit: object, delivery_content: dict[str, Any] | None) -> str:
    """Say a run hit its step budget, listing outputs it created but never presented.

    LangGraph's own text points at a config key and a troubleshooting URL; users
    see it as an unexplained failure and assume the files they waited for are lost.
    """
    limit = f" (recursion_limit={recursion_limit})" if isinstance(recursion_limit, int) and not isinstance(recursion_limit, bool) else ""
    message = f"{STEP_LIMIT_ERROR_PREFIX}{limit} before finishing."
    content = delivery_content or {}
    presented = set(content.get("matched_paths") or [])
    unpresented = [path for path in content.get("produced_paths") or [] if path not in presented]
    if unpresented:
        listed = ", ".join(unpresented[:_RECURSION_CAPPED_LISTED_OUTPUTS])
        more = len(unpresented) - _RECURSION_CAPPED_LISTED_OUTPUTS
        message += f" Created but not presented: {listed}{f' and {more} more' if more > 0 else ''}."
    return f"{message} Send a message to continue."


def _empty_delivery_content() -> dict[str, Any]:
    return {"presented": 0, "paths": [], "by_tool": {}}


def _presented_path_covers_output(presented_path: str, produced_path: str) -> bool:
    presented_path = presented_path.rstrip("/")
    return bool(presented_path) and (produced_path == presented_path or produced_path.startswith(f"{presented_path}/"))


def _delivery_content_with_outputs(
    content: dict[str, Any],
    produced_paths: list[str] | None,
    runtime_presented: list[str] | None = None,
    *,
    pre_run_snapshot: WorkspaceSnapshot | None = None,
) -> dict[str, Any]:
    """Attach a delivery verdict when this run created or modified outputs.

    Presented means: what ``present_files`` put in ``artifacts``, what any
    tool result tagged as presented (``deerflow.runtime.presented_files``,
    for example ``bash`` with ``present``), and ``runtime_presented``, which
    is what ``RuntimeDeliveryMiddleware`` handed over inside the graph and
    reaches here through ``runtime.context``. An incomplete scan
    (``produced_paths is None``) is reported, never read as "nothing made";
    an empty scan whose pre-run snapshot was truncated says verification was skipped.
    """
    by_runtime = list(dict.fromkeys(runtime_presented or []))
    tagged = content.get("presented_files", [])
    presented_paths = list(dict.fromkeys([*content.get("by_tool", {}).get("present_files", []), *(tagged if isinstance(tagged, list) else []), *by_runtime]))
    if produced_paths is None:
        return {
            **content,
            **({"presented_by_runtime": by_runtime} if by_runtime else {}),
            "presented_paths": presented_paths,
            "verification": {"source": "outputs_changed", "scan_complete": False},
            "stage": "verification_incomplete",
            "satisfied": False,
        }
    if not produced_paths:
        if pre_run_snapshot is not None and pre_run_snapshot.truncated:
            return {**content, "verification_skipped": "truncated_pre_run_snapshot"}
        return content

    matched_paths = [produced_path for produced_path in produced_paths if any(_presented_path_covers_output(presented_path, produced_path) for presented_path in presented_paths)]
    satisfied = bool(matched_paths)
    verdict = {
        **content,
        "verification": {
            "source": "outputs_changed",
            "requirement": "verified_presentation_matches_produced_output",
        },
        "produced_paths": produced_paths,
        "presented_paths": presented_paths,
        "matched_paths": matched_paths,
        "stage": "presented" if satisfied else ("mismatched" if presented_paths else "not_started"),
        "satisfied": satisfied,
    }
    if by_runtime:
        # Who handed these over, so a reader of the receipt can tell a turn
        # the model curated from one the runtime completed.
        verdict["presented_by_runtime"] = by_runtime
    return verdict


def _runtime_presented_files(runtime_context: Any) -> list[str]:
    """What the runtime handed over inside the graph, read off the run context."""
    value = runtime_context.get(RUNTIME_PRESENTED_FILES_CONTEXT_KEY) if isinstance(runtime_context, dict) else None
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(path for path in value if isinstance(path, str) and path))


def _field_runtime_presentation(runtime):
    context = getattr(runtime, "context", None)
    return context.get(RUNTIME_PRESENTED_FILES_CONTEXT_KEY) if isinstance(context, Mapping) else None


def _delivery_error(content: dict[str, Any]) -> str | None:
    """Return the terminal error when no changed output was presented."""
    if output_scan_incomplete(content):
        return DELIVERY_SCAN_INCOMPLETE_ERROR
    if not content.get("produced_paths") or content.get("satisfied") is True:
        return None
    return _DELIVERY_INCOMPLETE_ERROR


def _workspace_excluded_dir_names(app_config: AppConfig | None) -> frozenset[str]:
    """Directory names workspace snapshots must skip for this deployment.

    The tool-output budget middleware externalizes oversized tool outputs into
    a storage subdir under outputs (default ``.tool-results``). Those files are
    process feedback referenced from the budget preview via ``read_file``, not
    deliverables: counting them as produced artifacts would fail run delivery
    verification for any run that externalized a tool output without also
    presenting a real artifact. The default name is excluded by the scanner
    itself; a custom ``tool_output.storage_subdir`` (a single-segment name,
    enforced by ``ToolOutputConfig`` so the scanner's dir-name pruning always
    matches) is threaded through the snapshot capture here so before/after
    diffs stay consistent.
    """
    storage_subdir = app_config.tool_output.storage_subdir if app_config is not None else TOOL_RESULTS_DIRNAME
    return frozenset({storage_subdir})


async def _produced_output_paths(
    before: WorkspaceSnapshot | None,
    *,
    thread_id: str,
    user_id: str | None,
    extra_excluded_dir_names: frozenset[str] | None = None,
    inventory_capture: OutputInventoryCapture | None = None,
    agent_execution: Any | None = None,
) -> list[str] | None:
    """Detect regular output files created or modified by this run."""
    if before is None or before.truncated:
        return None
    try:
        if agent_execution is not None:
            from deerflow.agent_instances.presentation import capture_instance_outputs

            after = await run_capture_io(lambda: capture_instance_outputs(agent_execution, extra_excluded_dir_names=extra_excluded_dir_names, observe_roots=True))
        else:
            after = await run_capture_io(lambda: capture_output_snapshot(thread_id, user_id=user_id, extra_excluded_dir_names=extra_excluded_dir_names, **({"observe_roots": True} if inventory_capture is not None else {})))
        if inventory_capture is not None:
            inventory_capture.observe_scan(after)
        if after.truncated:
            return None
        return get_changed_output_paths(before, after)
    except Exception:
        logger.warning("Could not detect produced output artifacts for run thread %s", thread_id, exc_info=True)
        return None


# Keep this streaming policy separate from middleware write-authorization sets.
_LARGE_FILE_TOOL_NAMES = frozenset({"str_replace", "write_file"})
_LARGE_FILE_TOOL_BATCH_SIZE = 32


@dataclass
class _PartialAssistantResponseAccumulator:
    """Collect root assistant text that was successfully streamed to clients."""

    text_by_id: dict[str, str] = field(default_factory=dict)

    def observe(self, chunk: Any) -> None:
        if not isinstance(chunk, tuple) or len(chunk) != 2:
            return
        message, _metadata = chunk
        if not isinstance(message, (AIMessage, AIMessageChunk)):
            return
        additional_kwargs = getattr(message, "additional_kwargs", None)
        if isinstance(additional_kwargs, Mapping) and additional_kwargs.get("hide_from_ui") is True:
            return
        message_id = getattr(message, "id", None)
        if not isinstance(message_id, str) or not message_id:
            return
        text = message_to_text(message, text_attribute_fallback=True)
        if not text:
            return
        self.text_by_id[message_id] = self.text_by_id.get(message_id, "") + text

    def messages(self) -> list[AIMessage]:
        return [AIMessage(id=message_id, content=text) for message_id, text in self.text_by_id.items() if text.strip()]


@dataclass
class _LargeFileToolChunkBatcher:
    """Batch file-body argument deltas to avoid quadratic browser parsing.

    Normal assistant text and non-file tool calls remain token-streamed. Large
    file arguments still update progressively, but in bounded batches instead
    of forcing the browser to reparse the growing JSON on every model token.
    """

    batch_size: int = _LARGE_FILE_TOOL_BATCH_SIZE
    tool_names: dict[tuple[str, str, str], str] = field(default_factory=dict)
    pending_identity: tuple[str, str, str] | None = None
    pending_message: Any | None = None
    pending_metadata: dict[str, Any] = field(default_factory=dict)
    pending_count: int = 0

    def push(self, chunk: Any) -> list[Any]:
        if not isinstance(chunk, tuple) or len(chunk) != 2:
            return [*self.flush(), chunk]

        message, metadata = chunk
        message_id = getattr(message, "id", None)
        tool_call_chunks = getattr(message, "tool_call_chunks", None)
        if not isinstance(message_id, str) or not message_id or not isinstance(tool_call_chunks, list) or len(tool_call_chunks) != 1:
            return [*self.flush(), chunk]

        tool_chunk = tool_call_chunks[0]
        if not isinstance(tool_chunk, dict):
            return [*self.flush(), chunk]
        index = tool_chunk.get("index")
        tool_call_id = tool_chunk.get("id")
        if isinstance(index, int):
            discriminator = f"index:{index}"
        elif isinstance(tool_call_id, str) and tool_call_id:
            discriminator = f"id:{tool_call_id}"
        else:
            discriminator = "single"
        raw_namespace = None
        if isinstance(metadata, dict):
            raw_namespace = metadata.get("langgraph_checkpoint_ns") or metadata.get("checkpoint_ns")
        namespace = raw_namespace if isinstance(raw_namespace, str) else ""
        identity = (namespace, message_id, discriminator)
        name_fragment = tool_chunk.get("name")
        tool_name = self.tool_names.get(identity, "")
        # A later call can reuse the same slot, including a private lookup.
        new_id = tool_call_id and self.pending_identity == identity and tool_call_id != self.pending_message.tool_call_chunks[0].get("id")
        if tool_name in _LARGE_FILE_TOOL_NAMES and (new_id or (name_fragment and name_fragment != tool_name)):
            self.tool_names.pop(identity)
            return [*self.flush(), chunk]
        if tool_name not in _LARGE_FILE_TOOL_NAMES and isinstance(name_fragment, str) and name_fragment:
            tool_name += name_fragment
            if any(candidate.startswith(tool_name) for candidate in _LARGE_FILE_TOOL_NAMES):
                self.tool_names[identity] = tool_name
            else:
                self.tool_names.pop(identity, None)
        # Batching starts only after the accumulated name matches; split or
        # incomplete name fragments stream per-chunk until then.
        if tool_name not in _LARGE_FILE_TOOL_NAMES:
            return [*self.flush(), chunk]

        model_copy = getattr(message, "model_copy", None)
        if not callable(model_copy):
            return [*self.flush(), chunk]
        additional_kwargs = getattr(message, "additional_kwargs", None)
        sanitized_additional_kwargs = additional_kwargs
        if isinstance(additional_kwargs, dict) and ("function_call" in additional_kwargs or "tool_calls" in additional_kwargs):
            sanitized_additional_kwargs = {key: value for key, value in additional_kwargs.items() if key not in {"function_call", "tool_calls"}}
        # An empty lookup mark vouches for ordinary arguments even when replay
        # starts after the name. Keep it on the batch without emitting a blank event.
        tool_kwargs = {}
        if isinstance(sanitized_additional_kwargs, dict) and LOOKUPS_KEY in sanitized_additional_kwargs:
            if sanitized_additional_kwargs[LOOKUPS_KEY] != []:
                return [*self.flush(), chunk]
            tool_kwargs = {LOOKUPS_KEY: []}
        has_visible_kwargs = sanitized_additional_kwargs and sanitized_additional_kwargs != tool_kwargs
        has_non_tool_payload = bool(getattr(message, "content", None) or has_visible_kwargs or getattr(message, "usage_metadata", None) or getattr(message, "response_metadata", None))
        outputs: list[Any] = []
        if self.pending_identity is not None and self.pending_identity != identity:
            outputs.extend(self.flush())
        if has_non_tool_payload:
            visible_message = model_copy(
                update={
                    "additional_kwargs": sanitized_additional_kwargs,
                    "invalid_tool_calls": [],
                    "tool_call_chunks": [],
                    "tool_calls": [],
                }
            )
            outputs.append((visible_message, metadata))

        tool_only_message = model_copy(
            update={
                "additional_kwargs": tool_kwargs,
                "content": "",
                "invalid_tool_calls": [],
                "response_metadata": {},
                "tool_calls": [],
                "usage_metadata": None,
            }
        )
        self.pending_identity = identity
        self.pending_message = tool_only_message if self.pending_message is None else self.pending_message + tool_only_message
        if isinstance(metadata, dict):
            self.pending_metadata.update(metadata)
        self.pending_count += 1
        if self.pending_count >= self.batch_size:
            outputs.extend(self.flush())
        return outputs

    def flush(self) -> list[Any]:
        if self.pending_message is None:
            return []
        chunk = (self.pending_message, self.pending_metadata)
        self.pending_identity = None
        self.pending_message = None
        self.pending_metadata = {}
        self.pending_count = 0
        return [chunk]

    def finish(self) -> list[Any]:
        """Flush and release identities at a values or end-of-stream boundary.

        A regular batch-size or interleaved-mode flush must retain identities
        because continuation chunks commonly omit the tool name.
        """
        chunks = self.flush()
        self.tool_names.clear()
        return chunks


# Runtime-context keys the worker owns outright. A same-named key in the
# caller's ``config['context']`` is dropped rather than merged: the Gateway
# strips ``__``-prefixed keys in build_run_config, but embedded harness callers
# have no such filter and ``deerflow_trace_id`` carries no prefix to be caught
# by it anyway.
_SERVER_OWNED_RUNTIME_CONTEXT_KEYS: Final[frozenset[str]] = (
    frozenset(
        {
            "app_config",
            "__agent_execution",
            CURRENT_RUN_PRE_EXISTING_MESSAGE_IDS_KEY,
            RUNTIME_PRESENTED_FILES_CONTEXT_KEY,
            DEERFLOW_TRACE_METADATA_KEY,
            CONVERSATION_READER_CONTEXT_KEY,
            WHO_CAN_SEE_CONTEXT_KEY,
            STORAGE_PROVIDER_CONTEXT_KEY,
            SCHEDULER_CAPABILITY_CONTEXT_KEY,
            AGENT_RUNS_CONTEXT_KEY,
            AGENT_AUTH_CONTEXT_KEY,
            RUN_LOOKUPS_CONTEXT_KEY,
            "__run_input_control",
            THREAD_INCARNATION_CONTEXT_KEY,
            THREAD_INCARNATION_METADATA_GUARD_KEY,
            "is_subagent",
            "agent_id",
            "__run_loop_detection_recorder",
            "__run_tool_promotion_recorder",
            "__run_tool_progress_recorder",
            "qualify_output_view",
            # The Gateway pins the run's project snapshot under this key at
            # admission (spec §7.1); a caller-supplied value in
            # ``config['context']`` must never be merged (§12).
            PROJECT_CONTEXT_KEY,
            KNOWLEDGE_SCOPE_RUNTIME_KEY,
            CUSTOMER_ADMINISTRATION_CONTEXT_KEY,
            CUSTOMER_MANAGEMENT_ACTOR_CONTEXT_KEY,
        }
    )
    | SANDBOX_SERVER_OWNED_CONTEXT_KEYS
)


def _build_runtime_context(
    thread_id: str,
    run_id: str,
    caller_context: Any | None,
    app_config: AppConfig | None = None,
    task_store: Any | None = None,
    extensions: Any | None = None,
    conversation_reader: Any | None = None,
    agent_runs: Any | None = None,
    *,
    thread_incarnation: str | None | object = _THREAD_INCARNATION_UNSET,
    customer_administration_policy: CustomerAdministrationPolicy | None = None,
    customer_management_actor: CustomerManagementActor | None = None,
    storage_provider: Any | None = None,
    agent_execution: Any | None = None,
    scheduler_capability: SchedulerRunCapability | None = None,
    agent_mcp_authority: Any | None = None,
    who_can_see: Any | None = None,
) -> dict[str, Any]:
    """Build the dict that becomes ``ToolRuntime.context`` for the run.

    Always includes ``thread_id`` and ``run_id``. Additional keys from the caller's
    ``config['context']`` (e.g. ``agent_name`` for the bootstrap flow — issue #2677)
    are merged in but never override ``thread_id``/``run_id`` or the server-owned
    keys in ``_SERVER_OWNED_RUNTIME_CONTEXT_KEYS``. The resolved ``AppConfig`` is
    added by the worker so tools can consume it without ambient global lookups.

    langgraph 1.1+ surfaces this as ``runtime.context`` via the parent runtime stored
    under ``config['configurable']['__pregel_runtime']`` — see
    ``langgraph.pregel.main`` where ``parent_runtime.merge(...)`` is invoked.
    """
    runtime_ctx: dict[str, Any] = {"thread_id": thread_id, "run_id": run_id}
    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, AgentExecution

    if isinstance(agent_execution, AgentExecution):
        runtime_ctx[AGENT_EXECUTION_CONTEXT_KEY] = agent_execution
    from deerflow.spaces.facade import HostStorageProvider

    if isinstance(storage_provider, HostStorageProvider):
        runtime_ctx[STORAGE_PROVIDER_CONTEXT_KEY] = storage_provider
    if thread_incarnation is not _THREAD_INCARNATION_UNSET:
        runtime_ctx[THREAD_INCARNATION_CONTEXT_KEY] = thread_incarnation
    if isinstance(caller_context, dict):
        for key, value in caller_context.items():
            if key in _SERVER_OWNED_RUNTIME_CONTEXT_KEYS:
                continue
            runtime_ctx.setdefault(key, value)
    if app_config is not None:
        runtime_ctx["app_config"] = app_config
    if agent_runs is not None:
        runtime_ctx[AGENT_RUNS_CONTEXT_KEY] = agent_runs
    if conversation_reader is not None:
        runtime_ctx[CONVERSATION_READER_CONTEXT_KEY] = conversation_reader
    if who_can_see is not None:
        runtime_ctx[WHO_CAN_SEE_CONTEXT_KEY] = who_can_see
    if scheduler_capability is not None:
        runtime_ctx[SCHEDULER_CAPABILITY_CONTEXT_KEY] = scheduler_capability
    if agent_mcp_authority is not None and agent_execution is None:
        runtime_ctx[AGENT_AUTH_CONTEXT_KEY] = agent_mcp_authority
    if task_store is not None:
        from deerflow_extension_api import EXTENSION_TASK_STORE_KEY

        runtime_ctx[EXTENSION_TASK_STORE_KEY] = task_store
    # Publish the run's extension snapshot so work dispatched during graph
    # execution (task delegation) binds the same generation the lead agent was
    # built with, instead of re-reading a singleton that may have been replaced
    # mid-run. Written after the caller merge and popped when absent, because a
    # caller-supplied value for this host-internal key is never authoritative.
    from deerflow.extensions import EXTENSION_SNAPSHOT_CONTEXT_KEY

    if extensions is not None:
        runtime_ctx[EXTENSION_SNAPSHOT_CONTEXT_KEY] = extensions
    else:
        runtime_ctx.pop(EXTENSION_SNAPSHOT_CONTEXT_KEY, None)
    if isinstance(customer_administration_policy, CustomerAdministrationPolicy):
        runtime_ctx[CUSTOMER_ADMINISTRATION_CONTEXT_KEY] = customer_administration_policy
    else:
        runtime_ctx.pop(CUSTOMER_ADMINISTRATION_CONTEXT_KEY, None)
    if isinstance(customer_management_actor, CustomerManagementActor):
        runtime_ctx[CUSTOMER_MANAGEMENT_ACTOR_CONTEXT_KEY] = customer_management_actor
    return runtime_ctx


def _pin_admission_project_context(config: dict, runtime_context: dict[str, Any]) -> None:
    """Re-inject the admission-pinned project snapshot into the runtime context.

    The Gateway resolves and stamps ``config['context'][PROJECT_CONTEXT_KEY]``
    after stripping client-supplied values at admission (``build_run_config``
    drops ``__``-prefixed context keys; the services pop-set covers both
    sections), so a value surviving to this point is server-authoritative.
    ``_build_runtime_context`` refuses server-owned keys from the caller
    merge, and ``_install_runtime_context`` treats the runtime context as the
    authoritative view — hoisting here is what lets middleware and tools read
    exactly the snapshot admission pinned.
    """
    caller_context = config.get("context")
    if isinstance(caller_context, dict) and PROJECT_CONTEXT_KEY in caller_context:
        runtime_context[PROJECT_CONTEXT_KEY] = caller_context[PROJECT_CONTEXT_KEY]


@dataclass(frozen=True)
class RunContext:
    """Infrastructure dependencies for a single agent run.

    Groups checkpointer, store, and persistence-related singletons so that
    ``run_agent`` (and any future callers) receive one object instead of a
    growing list of keyword arguments.
    """

    checkpointer: Any
    store: Any | None = field(default=None)
    event_store: Any | None = field(default=None)
    run_events_config: Any | None = field(default=None)
    thread_store: Any | None = field(default=None)
    mcp_task_repo: Any | None = field(default=None)
    app_config: AppConfig | None = field(default=None)
    extensions: Any | None = field(default=None)
    customer_administration_policy: CustomerAdministrationPolicy | None = None
    customer_management_actor: CustomerManagementActor | None = None
    checkpoint_channel_mode: CheckpointChannelMode = "full"
    # Delta snapshot cadence frozen at startup; ``None`` means "not frozen in
    # this process" (embedded/tests) and resolves to the config default.
    checkpoint_snapshot_frequency: int | None = None
    # Called after durable same-thread admission is active and before the first
    # checkpoint read. Failures are isolated from the run outcome.
    on_run_admitted: Any | None = field(default=None)
    on_run_completed: Any | None = field(default=None)
    # The host binds this capability to one run's authenticated reader and references.
    conversation_reader: Any | None = field(default=None)
    # Reads what "Who can see what" says to the person of this run, as others in the conversation may read it.
    who_can_see: Any | None = field(default=None)
    storage_provider: Any | None = field(default=None)
    agent_execution: Any | None = field(default=None)
    bound_batch_items: Any | None = field(default=None)
    # Trusted host scope only; never part of runtime payloads or checkpoints.
    chat_storage_scope: Callable[..., AbstractAsyncContextManager[Any]] | None = None
    # The owning app retains the task privately; never put this in run payloads.
    schedule_stream_cleanup: Callable[[str, float], None] | None = None
    # Host-only output routing qualification; never runtime/checkpoint data.
    qualify_output_view: OutputViewQualifier | None = None
    agent_runs: Any | None = field(default=None)
    scheduler_capability: SchedulerRunCapability | None = field(default=None)
    agent_mcp_authority: Any | None = field(default=None)
    previous_model: tuple[str, str] | None = None
    choice_announced: bool = False
    # Server-selected occurrence identity. Metadata alone never activates a goal.
    scheduled_task_runtime: Mapping[str, Any] | None = field(default=None)
    # Host-only preflight under durable run ownership; failures reject execution.
    verify_artifacts: Any | None = field(default=None)
    # Set only by the Gateway for an admitted ordinary web conversation.
    web_chat_lead: bool = False
    synth_web_queue: bool = False
    # Recheck a web card after acquiring the durable thread slot, before the
    # answer is journaled, a sandbox policy is changed or inference starts.
    verify_network_reply: Callable[[str], Coroutine[Any, Any, None]] | None = None
    network_answer: object | None = None


def _install_runtime_context(config: dict, runtime_context: dict[str, Any]) -> None:
    # Configurable participates in lead-agent option merging and checkpoint
    # persistence; the reader capability belongs only to host-owned context.
    configurable = config.get("configurable")
    if isinstance(configurable, dict):
        configurable.pop("__agent_execution", None)
        configurable.pop(CONVERSATION_READER_CONTEXT_KEY, None)
        configurable.pop(STORAGE_PROVIDER_CONTEXT_KEY, None)
        configurable.pop(CUSTOMER_ADMINISTRATION_CONTEXT_KEY, None)
        configurable.pop(CUSTOMER_MANAGEMENT_ACTOR_CONTEXT_KEY, None)
        configurable.pop(SCHEDULER_CAPABILITY_CONTEXT_KEY, None)
        configurable.pop(AGENT_RUNS_CONTEXT_KEY, None)
        configurable.pop(AGENT_AUTH_CONTEXT_KEY, None)
    existing_context = config.get("context")
    if isinstance(existing_context, dict):
        existing_context.setdefault("thread_id", runtime_context["thread_id"])
        existing_context.setdefault("run_id", runtime_context["run_id"])
        # Keep both context views authoritative. A server-owned value is
        # assigned from the runtime context when present and removed otherwise,
        # so an embedded caller cannot preserve a forged lifecycle identity in
        # ``config['context']`` after it was rejected by _build_runtime_context.
        for key in _SERVER_OWNED_RUNTIME_CONTEXT_KEYS:
            if key in runtime_context:
                existing_context[key] = runtime_context[key]
            else:
                existing_context.pop(key, None)
        if "app_config" in runtime_context:
            existing_context["app_config"] = runtime_context["app_config"]
        return

    config["context"] = dict(runtime_context)


def _compute_agent_factory_supports_app_config(agent_factory: Any) -> bool:
    try:
        return "app_config" in inspect.signature(agent_factory).parameters
    except (TypeError, ValueError):
        return False


@lru_cache(maxsize=128)
def _cached_agent_factory_supports_app_config(agent_factory: Any) -> bool:
    return _compute_agent_factory_supports_app_config(agent_factory)


def _agent_factory_supports_app_config(agent_factory: Any) -> bool:
    try:
        return _cached_agent_factory_supports_app_config(agent_factory)
    except TypeError:
        # Some callable instances are unhashable; fall back to a direct check.
        return _compute_agent_factory_supports_app_config(agent_factory)


def _agent_graph(agent_result: Any) -> Any:
    """Unwrap the lead assembly, leaving any other factory result untouched."""
    try:
        from deerflow.agents.lead_agent.agent import unwrap_agent_graph
    except Exception:
        # A custom factory must keep working even if importing the lead
        # assembly type fails.
        return agent_result
    return unwrap_agent_graph(agent_result)


def _assembled_model_name(agent_result: Any) -> str | None:
    """Return the selected model only for the trusted lead assembly result."""
    try:
        from deerflow.agents.lead_agent.agent import LeadAgentAssembly
    except Exception:
        return None
    if isinstance(agent_result, LeadAgentAssembly):
        return agent_result.effective_model
    return None


class _SubagentEventBuffer:
    """Buffer subagent ``task_*`` step events and flush them in one locked batch (#3779).

    The live SSE bridge already forwards these events for real-time display; this
    additionally writes them so the subtask card's step history survives a reload.

    ``RunEventStore.put`` is documented as a low-frequency path — on Postgres each
    call opens its own transaction and takes a per-thread advisory lock. A deep
    subagent (``general-purpose`` runs up to ``max_turns=150``) emits hundreds of
    ``task_running`` steps on the hot stream loop, so persisting each with
    ``put()`` would serialize against the run's own message-batch writer. This
    accumulates recognized subagent events and writes them with ``put_batch``,
    which acquires the lock once per batch, honoring the store's contract.

    Best-effort: a missing store (run_events not configured) or an unrecognized
    chunk is a no-op, flush failures are logged but never propagate into the
    stream loop, and terminal ``subagent.end`` events flush eagerly so a completed
    subagent's step history is durable promptly rather than only at run end.
    """

    #: Flush once this many events are buffered, bounding memory and reload lag on
    #: a single deep subagent without paying a per-step lock.
    FLUSH_THRESHOLD = 25
    MAX_WRITE_ATTEMPTS = 3

    def __init__(self, event_store: Any | None, thread_id: str, run_id: str) -> None:
        self._event_store = event_store
        self._thread_id = thread_id
        self._run_id = run_id
        self._pending: list[dict[str, Any]] = []
        self._persistence_stopped = False
        self._consecutive_failures = 0
        self._unconfirmed_events = 0
        self._skipped_events = 0
        self._affected_tasks: set[str] = set()

    async def add(self, chunk: Any) -> None:
        """Buffer one custom stream chunk; flush on a terminal event or threshold."""
        if self._event_store is None:
            return
        # Lazy import: importing deerflow.subagents at module load triggers its
        # package __init__ (executor → agents → tools → task_tool), which imports
        # back from deerflow.subagents and deadlocks at gateway startup. Deferring
        # it to call time (after all modules are loaded) breaks that cycle.
        from deerflow.subagents.step_events import subagent_run_event

        record = subagent_run_event(chunk)
        if record is None:
            return
        if self._persistence_stopped:
            self._skipped_events += 1
            self._remember_task(record)
            return
        self._pending.append({"thread_id": self._thread_id, "run_id": self._run_id, **record})
        if record["event_type"] == "subagent.end" or len(self._pending) >= self.FLUSH_THRESHOLD:
            await self.flush()

    async def flush(self) -> None:
        """Drain one batch; retry only a proven uncommitted write.

        A failed acknowledgement can follow a successful commit. Release that
        batch and fence this buffer's later writes
        instead of duplicating history or overtaking an unknown predecessor.
        Live SSE delivery is independent and remains best-effort throughout.
        """
        if self._event_store is None or not self._pending:
            return
        batch = self._pending
        self._pending = []
        write_task = asyncio.create_task(self._event_store.put_batch(batch))
        cancellation: asyncio.CancelledError | None = None
        while not write_task.done():
            try:
                # wait() neither cancels the owned write nor raises its outcome.
                # This distinguishes caller cancellation from store cancellation
                # even when both happen during the same event-loop iteration.
                await asyncio.wait({write_task})
            except asyncio.CancelledError as exc:
                host_task = asyncio.current_task()
                if cancellation is None:
                    cancellation = exc
                while host_task is not None and host_task.cancelling():
                    host_task.uncancel()

        try:
            write_task.result()
        except (Exception, asyncio.CancelledError) as failure:
            # Only this explicit store contract proves replay is safe. Generic
            # exceptions and store-originated cancellation are ambiguous, even
            # if they look like transient transport failures.
            self._consecutive_failures += 1
            retryable = isinstance(failure, RunEventStoreNotCommittedError)
            self._persistence_stopped = not retryable or self._consecutive_failures >= self.MAX_WRITE_ATTEMPTS
            if self._persistence_stopped:
                self._unconfirmed_events += len(batch) + len(self._pending)
                for event in batch + self._pending:
                    self._remember_task(event)
                self._pending.clear()
            else:
                self._pending = batch + self._pending
            logger.warning(
                "Run %s: failed to persist %d subagent step event(s); %s",
                self._run_id,
                len(batch),
                "persistence stopped (unknown outcome or retry limit)" if self._persistence_stopped else "not committed, retained for retry",
                exc_info=(type(failure), failure, failure.__traceback__),
            )
        else:
            self._consecutive_failures = 0
        if cancellation is not None:
            raise cancellation

    def _remember_task(self, event: dict[str, Any]) -> None:
        task_id = event.get("metadata", {}).get("task_id")
        if isinstance(task_id, str) and len(self._affected_tasks) < 20:
            self._affected_tasks.add(task_id)

    @property
    def writes_confirmed(self) -> bool:
        """Whether the producer can close after the final flush has settled."""
        return not self._persistence_stopped and not self._pending

    def log_summary(self) -> None:
        if not self.writes_confirmed:
            for event in self._pending:
                self._remember_task(event)
            logger.warning(
                "Run %s: subagent history incomplete; unconfirmed=%d skipped=%d task_ids_sample=%s",
                self._run_id,
                self._unconfirmed_events + len(self._pending),
                self._skipped_events,
                sorted(self._affected_tasks),
            )


def _bind_trace_id(config: dict[str, Any], runtime_ctx: dict[str, Any]) -> str:
    """Record the current request trace id on the runtime context and metadata.

    The ContextVar is the only source. A ``deerflow_trace_id`` the caller sent
    in ``config["metadata"]`` is overwritten rather than read: honouring it
    would let the persisted run disagree with the ``X-Trace-Id`` and the log
    lines the same request already produced, which is the correlation the id
    exists to provide in the first place.

    The two destinations serve different purposes. ``runtime_ctx`` is the
    carrier across boundaries the ContextVar does not cross -- subagent
    delegation, the memory update running on a Timer/executor thread -- while
    ``config["metadata"]`` is persisted with the checkpoint and is what makes a
    finished run traceable after the fact.
    """
    trace_id = ensure_trace_id()
    runtime_ctx[DEERFLOW_TRACE_METADATA_KEY] = trace_id
    incoming_metadata = config.get("metadata")
    # Replaced rather than mutated through: this mapping can be shared with the
    # caller's request body.
    merged_metadata = dict(incoming_metadata) if isinstance(incoming_metadata, dict) else {}
    merged_metadata[DEERFLOW_TRACE_METADATA_KEY] = trace_id
    config["metadata"] = merged_metadata
    return trace_id


def _defer_finalization_interrupt(
    deferred: BaseException | None,
    interrupt: BaseException,
) -> BaseException:
    """Preserve the first interrupt while allowing terminal awaits to finish."""
    if isinstance(interrupt, asyncio.CancelledError):
        task = asyncio.current_task()
        if task is not None:
            while task.cancelling():
                task.uncancel()
    return deferred if deferred is not None else interrupt


async def _await_task_stop_after_host_cancellation(
    task: asyncio.Task[None],
    deferred: BaseException | None,
) -> BaseException | None:
    """Wait for one task-stop fan-out despite repeated host cancellation."""
    while True:
        try:
            await asyncio.shield(task)
            return deferred
        except asyncio.CancelledError as exc:
            host = asyncio.current_task()
            if host is None or not host.cancelling():
                # The fan-out task itself was cancelled rather than the host.
                raise
            deferred = _defer_finalization_interrupt(deferred, exc)


async def _drain_run_finalization(task: asyncio.Task[None], *, on_host_cancel: Callable[[], None] | None = None) -> None:
    """Retain ownership through repeated cancellation, including failed cleanup.

    The registered worker stays alive until its finalizer settles, keeping it
    visible to shutdown. There is deliberately no timeout: abandoning an owned
    write would let resource teardown race it. Backends must bound their own I/O.
    """
    deferred: BaseException | None = None
    while True:
        try:
            await asyncio.shield(task)
            break
        except asyncio.CancelledError as exc:
            host = asyncio.current_task()
            if host is None or not host.cancelling():
                if deferred is not None:
                    raise deferred from exc
                raise
            deferred = _defer_finalization_interrupt(deferred, exc)
            if on_host_cancel is not None:
                on_host_cancel()
        except BaseException as exc:
            if deferred is not None:
                raise deferred from exc
            raise
    if deferred is not None:
        raise deferred


def _escaped_model_failure(journal: Any, exc: BaseException, app_config: Any, model_name: str | None) -> tuple[str, str] | None:
    """The sentence and the log text for a failed model call that escaped the run; None for any other error.

    A call is known as one by the product handler's own error in the chain, or
    by being an error this run's journal saw a model call fail with.
    """
    from deerflow.models.call_failures import describe, model_call_failed_in, provider_answer_in, read_failure, sentence

    failed = model_call_failed_in(exc)
    if failed is not None:
        return failed.sentence, describe(failed.failure)
    seen = journal.model_failure(exc) if journal is not None else None
    if seen is None:
        return None
    row = app_config.get_model_config(model_name) if app_config is not None and model_name else None
    # The status and code of the provider's answer wherever it sits in the escaping error.
    return sentence(seen[0], (row.display_name if row is not None else None) or model_name), describe(read_failure(provider_answer_in(exc) or exc, None))


def _run_error_frame(message: str, exc: BaseException) -> dict[str, object]:
    """Build the run ``error`` event, keeping a structured error's retry fields.

    Errors such as ``SandboxCapacityExceededError`` carry a machine-readable
    ``details`` dict. Clients get its code and retry hint as fields instead of
    parsing them out of the message.
    """
    frame: dict[str, object] = {"message": message, "name": type(exc).__name__}
    from deerflow.sandbox.exceptions import SandboxCapacityExceededError, capacity_retry_after_seconds

    details = exc.details if isinstance(exc, SandboxCapacityExceededError) else None
    if isinstance(details, dict) and details.get("code") == "SANDBOX_CAPACITY_EXCEEDED":
        frame["code"] = details["code"]
        if isinstance(details.get("retryable"), bool):
            frame["retryable"] = details["retryable"]
        retry_after = capacity_retry_after_seconds(details.get("retry_after_seconds"))
        if retry_after is not None:
            frame["retry_after_seconds"] = retry_after
    return frame


def _row_asked(config: Mapping[str, Any], agent_execution: Any = None) -> str | None:
    """The row a run's message asks for, read where the lead agent reads it; None for the default.

    The model the message names, else its agent's own: an agent instance's
    definition, the agent an MCP task runs as, or the custom agent's file
    (which this reads, so call it off the event loop).
    """
    asked = dict(config.get("configurable") or {})
    context = config.get("context")
    if isinstance(context, Mapping):
        asked.update(context)
    row = asked.get("model_name") or asked.get("model")
    if isinstance(row, str) and row:
        return row
    if asked.get("is_bootstrap"):
        return None
    try:
        own = _agent_model(config, asked, context, agent_execution)
    except Exception:  # noqa: BLE001 - an agent that cannot be read asks for the default, as the lead agent then fails on its own
        logger.debug("The agent's own model could not be read before the run", exc_info=True)
        return None
    return own if isinstance(own, str) and own else None


def _agent_model(config: Mapping[str, Any], asked: Mapping[str, Any], context: Any, agent_execution: Any) -> Any:
    from deerflow.config.agents_config import load_agent_config, validate_agent_name
    from deerflow.mcp.agent_auth import AGENT_AUTH_CONTEXT_KEY, AgentMcpAuthority
    from deerflow.runtime.user_context import resolve_config_user_id

    if agent_execution is not None:
        return (getattr(agent_execution.definition, "config", None) or {}).get("model")
    authority = context.get(AGENT_AUTH_CONTEXT_KEY) if isinstance(context, Mapping) else None
    if isinstance(authority, AgentMcpAuthority) and not asked.get("is_subagent"):
        agent_config = authority.agent_config()
    else:
        agent_config = load_agent_config(validate_agent_name(asked.get("agent_name")), user_id=resolve_config_user_id(config))
    return getattr(agent_config, "model", None)


async def _checked_before_run(ctx: RunContext, config: Mapping[str, Any]) -> RunContext:
    """Request overdue model key probes; await one only when the run would otherwise have no model to use.

    A sender exists only inside the Gateway, and only entries whose pause is
    over get probed, so a run with nothing overdue proceeds without delay.
    Concurrent runs share one probe per key, and Stop cancels this run's
    await, never the shared probe.

    Then the run's configuration is laid again over the states held now
    (``apply_company_keys``): those a check left, and those the admission
    hook read from another process. An agent instance's configuration, a copy
    with its own skills, is laid again too and keeps those skills.
    """
    from deerflow.config import key_states

    if not key_states.checking():
        return ctx
    from deerflow.config.app_config import get_app_config
    from deerflow.config.company_keys import apply_company_keys

    given = ctx.app_config
    if key_states.held_states().by_subject:
        try:
            waiting = await asyncio.to_thread(lambda: key_states.before_run(given if given is not None else get_app_config(), _row_asked(config, ctx.agent_execution)))
        except Exception:  # noqa: BLE001 - the run goes on with the states held, as with no check due
            logger.warning("Model key checks before a run could not be asked for; the run goes on with the states held.", exc_info=True)
            waiting = None
        if waiting is not None:
            try:
                # Shielded: Stop, or the bound, ends this run's wait and never the check others share.
                await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(waiting)), key_states.BEFORE_RUN_WAIT_SECONDS)
            except asyncio.CancelledError:
                raise
            except TimeoutError:
                logger.warning("A model key check before a run took longer than %.0f s; the run goes on with the states held.", key_states.BEFORE_RUN_WAIT_SECONDS)
            except Exception:  # noqa: BLE001 - a check that could not be made leaves the states as they were
                logger.warning("A model key check before a run did not finish; the run goes on with the states held.")
    if given is None:
        return ctx
    from dataclasses import replace

    rebuilt = await asyncio.to_thread(apply_company_keys, given)
    if ctx.agent_execution is not None and rebuilt is not given:
        # An agent instance runs on a copy of the Gateway's configuration with
        # its own skills (``agent_instances.runtime._prepare_client``): keep them.
        rebuilt = rebuilt.model_copy(update={"skills": given.skills})
    return replace(ctx, app_config=rebuilt)


@run_producer_context
async def run_agent(bridge: StreamBridge, run_manager: RunManager, record: RunRecord, **kwargs: Any) -> None:
    """Bind the original host lifetime without moving worker orchestration."""
    owner = run_manager.get_capture_io_owner(record)
    if owner is None:
        return await _run_agent_measured(bridge, run_manager, record, **kwargs)
    with capture_io_scope(owner):
        if owner.retired:
            await _retired_capture_entry(run_manager, record)
            return
        if record.startup_phase is RunStartupPhase.closed and record.prestart_outcome is not None and not record.prestart_outcome.confirmed:
            # A prestart controller publishes nonexecution before its exact
            # SQL seal. Do not retire that controller's owner from this task.
            async with record.start_lock:
                pass
            if owner.retired:
                await _retired_capture_entry(run_manager, record)
                return
        ctx = kwargs.get("ctx")
        supported = callable(getattr(ctx, "schedule_stream_cleanup", None)) and all(value is None or getattr(value, "supports_capture_io", False) is True for value in (getattr(ctx, "checkpointer", None), getattr(ctx, "store", None)))
        intent = capture_from_kwargs(record.kwargs)
        if intent is not None and intent.version == 2:
            from deerflow.agent_instances.conversations import AgentExecution

            # Only the host's ordinary instance chat can qualify its Home.
            # Work and untyped execution claims still refuse before preparation.
            execution = getattr(ctx, "agent_execution", None)
            supported = supported and (execution is None or type(execution) is AgentExecution and execution.work is None)
            if intent.document_version == 2:
                supported = supported and type(getattr(ctx, "qualify_output_view", None)) is OutputViewQualifier
        if not supported:
            if not record.terminal_confirmed and record.startup_phase is RunStartupPhase.unstarted:
                await run_manager.fail_start_if_pending(record.run_id, error="Capture I/O profile is unsupported")
            await run_manager.finish_capture_io(record)
            if record.terminal_confirmed:
                return
            raise CaptureIOUnsupported() from None
        # Root owns this same-client producer view; import only at real binding.
        from deerflow.runtime.stream_bridge.capture import capture_stream_producer

        producer = capture_stream_producer(bridge, owner)
        try:
            await _run_agent_measured(producer, run_manager, record, **kwargs)
        except CaptureIOClosed:
            # No new failure/cancellation outcome follows retirement.
            pass
        finally:
            await run_manager.finish_capture_io(record)


async def _retired_capture_entry(run_manager: RunManager, record: RunRecord) -> None:
    # No new phase/journal/model/metadata/bridge effects. Previously admitted
    # physical operations and registered resource closes still have to settle.
    await run_manager.finish_capture_io(record)
    if record.finalizing:
        await run_manager.set_finalizing(record.run_id, False)


async def _run_agent_measured(bridge: StreamBridge, run_manager: RunManager, record: RunRecord, **kwargs: Any) -> None:
    """Execute an agent in the background, publishing events to *bridge*.

    This wrapper exists only to measure the turn. It opens the phase journal
    before any run work so assembly is inside the same monotonic window as the
    model call, registers it under the run id so the SSE consumer -- which
    runs in the Gateway request task, not this one -- can mark the first
    outgoing assistant text, and emits it once when the run is over. Every
    argument is passed through to :func:`_run_agent` as given.
    """

    from deerflow.runtime.turn_phases import turn_phases
    from deerflow.runtime.turn_progress import TurnProgressPublisher

    owner = current_capture_io_owner()
    host_policy = getattr(kwargs.get("ctx"), "customer_administration_policy", None)
    if not isinstance(host_policy, CustomerAdministrationPolicy):
        host_policy = DENIED_CUSTOMER_ADMINISTRATION
    actor = getattr(kwargs.get("ctx"), "customer_management_actor", None)
    owner_role = customer_management_actor_role(actor)
    from deerflow.agent_instances.runtime import execution_scope

    with (
        execution_scope(getattr(kwargs.get("ctx"), "agent_execution", None)) as instance_environment,
        bind_customer_administration_policy(host_policy),
        bind_customer_management_actor(actor),
        bind_customer_management_actor_role(owner_role),
        turn_phases(correlation_id=resolve_trace_id(), run_id=record.run_id) as journal,
    ):
        # The person waiting hears the phases they can act on as they begin,
        # before any model token, as one advisory ``custom`` frame per stage
        # (``turn_progress.py``). Registered before the first mark so
        # admission itself is announced.
        progress = TurnProgressPublisher(
            loop=asyncio.get_running_loop(),
            run_id=record.run_id,
            publish=lambda payload: bridge.publish(record.run_id, "custom", payload),
        )
        if instance_environment is not None and getattr(instance_environment.execution.authority.instances, "residents", None) is not None:
            instance_environment.synth_start = progress.synth_start
            journal.observe(lambda phase, at_ms: progress(phase, at_ms) if phase != TurnPhase.SANDBOX_CREATE else None)
        else:
            journal.observe(progress)
        journal.mark(TurnPhase.ADMISSION)
        # Submit-to-first-rendered-text belongs to the browser: it includes
        # ingress, transfer and render, none of which a server timestamp can
        # stand in for. Recorded as a limitation rather than approximated.
        journal.unobservable("browser_first_text", "requires a browser measurement through public ingress")
        from deerflow.models import answer_caption

        caption = answer_caption.current.set(answer_caption.Caption(getattr(kwargs.get("ctx"), "choice_announced", False)))
        try:
            await _run_agent(bridge, run_manager, record, progress=progress, **kwargs)
        finally:
            # What the run found out about keys, models and addresses lasts as long as the run.
            from deerflow.models.run_findings import release_findings

            answer_caption.current.reset(caption)
            release_findings(record.run_id)
            execution = getattr(kwargs.get("ctx"), "agent_execution", None)
            residents = getattr(execution.authority.instances, "residents", None) if execution is not None else None
            if residents is not None:
                from deerflow.agent_instances.runtime import complete_environment

                await complete_environment(execution, instance_environment, run_manager, record)
            else:
                cleanup_settled = False
                try:
                    cleanup_known = True
                    if instance_environment is not None and instance_environment.provider is not None:
                        from deerflow.utils.file_io import await_drained, run_file_io

                        sandbox = getattr(instance_environment.provider, "sandbox", None)
                        cleanup_known = not (getattr(sandbox, "requires_container_recycle", True) or getattr(sandbox, "execution_outcome_uncertain", True))
                        await await_drained(run_file_io(instance_environment.provider.close))
                        cleanup_known = cleanup_known and not (getattr(sandbox, "requires_container_recycle", True) or getattr(sandbox, "execution_outcome_uncertain", True))
                    cleanup_settled = cleanup_known
                finally:
                    if execution is not None and execution.work is not None and not (owner is not None and owner.retired):
                        try:
                            # Promotion requires this later cleanup boundary and
                            # the already persisted terminal run outcome.
                            stored = await run_capture_io(lambda: run_manager._store.get(record.run_id, user_id=record.user_id)) if run_manager._store is not None else None
                            settled = bool(cleanup_settled and execution.work.owned_cleanup_confirmed and stored and stored.get("status") == record.status.value and stored.get("stop_reason") != "orphan_recovered")
                            await execution.work.finish(execution, record, settled=settled)
                        except CaptureIOClosed:
                            pass
                        except Exception:
                            logger.warning("Work settlement remains pending for run %s", record.run_id, exc_info=True)
            progress.close()
            journal.mark(TurnPhase.TERMINAL)
            journal.set_outcome(str(getattr(record, "status", "unknown")))
            # The SSE mark is per-process and live-window only. If the
            # provider produced text and no consumer here marked it, say so
            # rather than let the missing phase read as "no visible text".
            _snapshot = journal.snapshot()
            if _snapshot.phase_at_ms(TurnPhase.FIRST_PROVIDER_TEXT) is not None and _snapshot.phase_at_ms(TurnPhase.FIRST_STREAM_TEXT) is None:
                journal.unobservable(TurnPhase.FIRST_STREAM_TEXT, "no SSE consumer in this process marked it before terminal")
            journal.emit()


def _run_accepts_inputs(ctx: RunContext, run_manager: RunManager, config: dict, runtime_ctx: Mapping[str, Any], *, capture_requested: bool) -> bool:
    """Open interactive inputs in ordinary chats and host-admitted queue-only synth turns."""
    if ctx.agent_runs is None or run_manager.input_store is None or runtime_ctx.get("non_interactive"):
        return False
    if capture_requested or (ctx.agent_execution is not None and not getattr(ctx, "synth_web_queue", False)):
        return False
    policy = resolve_run_interaction_policy({"configurable": config.get("configurable") or {}, "context": runtime_ctx})
    return policy.allows_clarification


async def _run_agent(
    bridge: StreamBridge,
    run_manager: RunManager,
    record: RunRecord,
    *,
    ctx: RunContext,
    agent_factory: Any,
    graph_input: dict[str, Any] | Command | None,
    config: dict,
    thread_incarnation: str | None | object = _THREAD_INCARNATION_UNSET,
    stream_modes: list[str] | None = None,
    stream_subgraphs: bool = False,
    interrupt_before: list[str] | Literal["*"] | None = None,
    interrupt_after: list[str] | Literal["*"] | None = None,
    knowledge_scope: dict[str, Any] | None = None,
    progress: Any | None = None,
) -> None:
    """Execute an agent in the background, publishing events to *bridge*."""

    # Unpack infrastructure dependencies from RunContext.
    checkpointer = ctx.checkpointer
    store = ctx.store
    event_store = ctx.event_store
    run_events_config = ctx.run_events_config
    thread_store = ctx.thread_store
    capture_requested = isinstance(record.kwargs, Mapping) and OUTPUT_CAPTURE_KEY in record.kwargs
    io_owner: CaptureIOOwner | None = current_capture_io_owner() if capture_requested else None
    io_closed = False

    def io_retired():
        return io_closed or io_owner is not None and io_owner.retired

    terminal_status_kwargs = {"persist": False} if event_store is not None or capture_requested else {}
    # Staged terminal statuses commit only after receipt and duration writes;
    # keep the still-active durable row's lease renewed until then.
    record.terminal_commit_pending = event_store is not None or capture_requested
    output_capture: OutputCaptureObserver | None = None
    inventory_capture: OutputInventoryCapture | None = None
    output_view_request: OutputViewRequest | None = None
    output_view_lease: NoAdmittedOutputViewLease | None = None
    inventory_cleanup: InventoryCleanupOutcome | None = None
    output_confirmed = False
    execution_cancelled = False

    run_id = record.run_id
    thread_id = record.thread_id

    from deerflow_extension_api import ExtensionData, TaskInfo

    from deerflow.extensions import get_loaded_extensions
    from deerflow.extensions.notify import (
        lead_task_id,
        lead_task_outcome,
        lifecycle_goal_verdict,
        lifecycle_run_metadata,
        notify_task_start,
        notify_task_stop,
        stopped_task_info,
    )

    extensions = ctx.extensions if ctx.extensions is not None else get_loaded_extensions()
    # Runtime and delegated tasks retain the unmodified installation snapshot.
    lead_extensions = extensions.for_web_chat_lead() if ctx.web_chat_lead else extensions
    task_store: ExtensionData | None = None
    task_info: TaskInfo | None = None
    deferred_finalization_interrupt: BaseException | None = None
    invocation_id: str | None = None
    pre_run_checkpoint_id: str | None = None
    pre_run_workspace_snapshot: WorkspaceSnapshot | None = None
    pre_run_output_snapshot: WorkspaceSnapshot | None = None
    workspace_changes_user_id: str | None = None
    workspace_excluded_dir_names: frozenset[str] | None = None
    # Fail closed until a pre-run capture completes: a cancellation delivered
    # before or during capture leaves no rollback point, and treating that as
    # "the thread had no pre-run checkpoint" would delete a live thread's
    # checkpoints on a rollback cancel.
    snapshot_capture_failed = True
    llm_error_fallback_message: str | None = None
    checkpoint_rollback_completed = False
    terminal_stream_closed = False
    terminal_failure_published = False
    # Message ids checkpointed *before* this run started. The stream loop uses
    # this set to mask out ``deerflow_error_fallback`` markers that belong to
    # earlier runs on the same thread — without it, one stale fallback in
    # history would mark every subsequent run on this thread as ``error``.
    pre_existing_message_ids: set[str] = set()
    # First values frame replayed when the pre-run capture failed. It is an
    # emission boundary, not current output: only later message IDs can decide
    # this run's fallback.
    fallback_boundary_ids: set[str] | None = None
    fallback_boundary_frozen = False

    # Bound agent graph accessor + captured pre-run rollback point; assigned
    # inside the try block so the finally rollback path can fork the pre-run
    # checkpoint lineage (see below).
    accessor: CheckpointStateAccessor | None = None
    rollback_point: RollbackPoint | None = None
    checkpoint_resume_rejected = False
    journal = None
    partial_assistant_response: _PartialAssistantResponseAccumulator | None = None
    seq_stamper: _MessageSeqStamper | None = None
    runtime_ctx: dict[str, Any] | None = None
    runtime: Any | None = None
    agent: Any | None = None
    runnable_configs: list[dict[str, Any]] = [config]
    goal_evaluator_model: Any | None = None
    delivery_content: dict[str, Any] | None = None
    goal_completion: _GoalCompletionCandidate | None = None
    input_control = None
    scheduled_goal: GoalState | None = None
    final_goal_verdict: dict[str, Any] | None = None
    captured_instance = False
    output_scan_options: dict[str, Any] = {}
    produced_output_paths: list[str] | None = [] if ctx.agent_execution is not None else None
    terminal_error_frame: dict[str, object] | None = None
    # Journal construction moved ahead of preflight so every terminal run can
    # emit a receipt. Completion persistence keeps its prior boundary: before
    # #4272 the journal did not exist until preflight had succeeded, so early
    # checkpoint failures / cancellation while waiting did not write an empty
    # completion snapshot into RunStore.
    persist_completion = False
    evidence_execution_started = False
    completion_data: dict[str, Any] | None = None
    # Buffers subagent step events for batched persistence (#3779); assigned once
    # streaming starts and flushed in the finally block. Pre-bound to None so the
    # finally is safe even if an exception fires before streaming begins.
    subagent_events: _SubagentEventBuffer | None = None
    started = False
    chat_storage_stack = AsyncExitStack()
    chat_files_available = True
    stream_producer_lease_started = False

    async def _ensure_stream_producer_lease() -> None:
        nonlocal stream_producer_lease_started
        if stream_producer_lease_started:
            return
        start_producer_lease = _declared_bridge_method(
            bridge,
            "start_producer_lease",
        )
        if start_producer_lease is None:
            return
        tracked = await start_producer_lease(run_id)
        if not tracked:
            # A registration failure whose marker rollback was confirmed keeps
            # the historical conservative recovery behavior.
            return
        stream_producer_lease_started = True

    async def _finish_cancellation(
        action: str,
        *,
        restore_checkpoint: bool = True,
    ) -> InventoryCleanupOutcome | None:
        nonlocal checkpoint_rollback_completed, execution_cancelled, inventory_cleanup, terminal_error_frame
        if inventory_capture is not None:
            inventory_cleanup = InventoryCleanupOutcome.unconfirmed()
        if capture_requested and (io_retired() or record.terminal_confirmed):
            return
        if record.ownership_lost:
            return
        from deerflow.sandbox.lease import cancel_sandbox_execution_lease_async

        # A cancellation can win after tentative success. Discard the abandoned result.
        if not checkpoint_rollback_completed:
            record.final_checkpoint_id = None
        cleanup_error = None
        try:
            await cancel_sandbox_execution_lease_async(runtime_ctx)
        except Exception:
            cleanup_error = "Sandbox process cleanup could not be confirmed"
            logger.warning("Run %s: %s", run_id, cleanup_error, exc_info=True)
        await _ensure_stream_producer_lease()
        if inventory_capture is not None:
            inventory_capture.invalidate_scan()
        execution_cancelled = True
        await run_manager.set_finalizing(run_id, True)
        if record.shutdown_interrupt_pending:
            await run_manager.resolve_shutdown_interrupt(record, bound_batch=ctx.bound_batch_items is not None)
            action = record.abort_action
        if record.ownership_lost:
            return
        if action == "rollback":
            record.rollback_finalization_pending = run_manager.heartbeat_enabled and run_manager._store is not None
            await run_manager.set_status(
                run_id,
                RunStatus.error,
                error=f"Rolled back by user; {cleanup_error}" if cleanup_error else "Rolled back by user",
                **({"persist": False} if record.rollback_finalization_pending else terminal_status_kwargs),
            )
            if record.ownership_lost:
                return
            if not restore_checkpoint:
                return
            try:
                checkpoint_rollback_completed = await _rollback_to_pre_run_checkpoint(
                    accessor=accessor,
                    checkpointer=checkpointer,
                    thread_id=thread_id,
                    run_id=run_id,
                    rollback_point=rollback_point,
                    snapshot_capture_failed=snapshot_capture_failed,
                )
                logger.info(
                    "Run %s rolled back to pre-run checkpoint %s",
                    run_id,
                    pre_run_checkpoint_id,
                )
            except Exception:
                logger.warning(
                    "Run %s cancellation rollback failed",
                    run_id,
                    exc_info=True,
                )
        else:
            if not _is_edit_replay_run(record):
                await _pin_run_checkpoint(record, checkpointer, invocation_id)
            # A gateway stop normally permits replacement of unfinished job
            # items. Keep an observed interruption on the owned terminal write
            # even when cancellation discarded the graph's runtime context.
            shutdown_reason = None
            if ctx.bound_batch_items is not None and record.stop_reason == GATEWAY_STOP_REASON:
                shutdown_reason = MODEL_STREAM_INTERRUPTED_STOP_REASON if ctx.bound_batch_items.unsettled_interruption else GATEWAY_STOP_REASON
            if ctx.network_answer is not None and action == "interrupt" and accessor is not None:
                from deerflow.agent_instances.network_answers import interrupted_allow

                try:
                    if await interrupted_allow(ctx.agent_execution, record, accessor):
                        shutdown_reason = "network-allow-unapplied"
                except Exception:
                    logger.warning("Could not verify the interrupted website decision for run %s", run_id)
            operator_stop = record.cancel_actor_kind == "operator"
            if operator_stop:
                from deerflow.agent_instances.contract import RESIDENT_INTERRUPTED, SANDBOX_OUTCOME_UNVERIFIED, ExecutionUnavailable
                from deerflow.agent_instances.runtime import current_environment

                sandbox = getattr(getattr(current_environment(), "provider", None), "sandbox", None)
                if getattr(sandbox, "command_outcome_uncertain", False) or (terminal_error_frame or {}).get("execution_reason") == SANDBOX_OUTCOME_UNVERIFIED:
                    failure = ExecutionUnavailable(SANDBOX_OUTCOME_UNVERIFIED)
                    cleanup_error = str(failure)
                    terminal_error_frame = {"message": cleanup_error, "name": type(failure).__name__, "reason": failure.reason, "status": failure.status, **failure.extra}
                    shutdown_reason = failure.reason
                else:
                    cleanup_error = "The operator stopped this reply."
                    terminal_error_frame = {"message": cleanup_error, "name": RESIDENT_INTERRUPTED, "reason": "operator"}
            await run_manager.set_status(
                run_id,
                RunStatus.error if operator_stop else RunStatus.interrupted,
                error=cleanup_error,
                stop_reason=shutdown_reason,
                **terminal_status_kwargs,
            )
            logger.info("Run %s was cancelled", run_id)
        if inventory_capture is not None:
            inventory_cleanup = InventoryCleanupOutcome.unconfirmed()
            if (
                not io_retired()
                and not record.ownership_lost
                and output_capture is not None
                and (
                    action == "interrupt"
                    and record.status is (RunStatus.error if record.cancel_actor_kind == "operator" else RunStatus.interrupted)
                    or action == "rollback"
                    and checkpoint_rollback_completed
                    and record.status is RunStatus.error
                )
            ):
                cancelled_receipt = output_capture.receipt(status=record.status, cancelled=True)
                inventory_cleanup = InventoryCleanupOutcome.interrupt_completed(cancelled_receipt) if action == "interrupt" else InventoryCleanupOutcome.rollback_completed(cancelled_receipt)
            return inventory_cleanup

    async def _publish_terminal_stream() -> None:
        nonlocal terminal_stream_closed, terminal_failure_published
        from .terminal import UNCONFIRMED_ERROR, UNCONFIRMED_STATE

        if not terminal_failure_published:
            if record.terminal_write_unconfirmed and run_manager.heartbeat_enabled:
                deadline = run_manager._parse_lease_deadline(record.lease_expires_at)
                if deadline is None or deadline <= datetime.now(UTC):
                    record.terminal_write_unconfirmed = False
            if record.terminal_write_unconfirmed and record.ownership_lost and not record.terminal_confirmed:
                await bridge.publish(run_id, "error", {"message": UNCONFIRMED_ERROR, "reason": UNCONFIRMED_STATE})
                terminal_failure_published = True
        await bridge.publish_end(run_id)
        terminal_stream_closed = True

    async def _close_fenced_stream() -> None:
        if record.finalizing:
            await run_manager.set_finalizing(run_id, False)
        await _publish_terminal_stream()

    async def _journal_paused_prompt() -> None:
        """Record the prompt of a run that paused before its first lead model call.

        A pause settles as a success, so only this run's own pinned checkpoint
        tells it from a graph that finished without calling a model.
        """
        if journal is None or not journal.has_unrecorded_prompt or accessor is None or record.status != RunStatus.success or not record.final_checkpoint_id:
            return
        snapshot = await accessor.aget({"configurable": {"thread_id": thread_id, "checkpoint_ns": "", "checkpoint_id": record.final_checkpoint_id}})
        if snapshot.next and not record.ownership_lost:
            journal.record_initial_prompt(_graph_input_messages(graph_input))

    async def _settle_captured_output() -> None:
        """Own capture prerequisites and the one status+evidence CAS as a unit."""
        nonlocal completion_data, delivery_content, checkpoint_rollback_completed, output_confirmed, io_closed
        # Keep the real execution outcome before proof I/O or the local fence
        # can alter record.status/abort_event. Persistence failure is not a
        # newly executed model failure or human cancellation.
        outcome = record.status
        cancelled = execution_cancelled or record.abort_event.is_set()

        async def optional_write(write, what: str) -> None:
            """Neither proof reads these, so as on the ordinary path, a failure costs no answer."""
            try:
                await write
            except CaptureIOClosed:
                raise
            except Exception:
                logger.warning("Failed to record %s for run %s (non-fatal)", what, run_id, exc_info=True)

        try:
            if io_retired():
                if journal is not None:
                    await journal.close(flush=False)
                return
            if record.ownership_lost:
                if journal is not None:
                    await journal.close(flush=False)
                return
            if record.startup_phase is RunStartupPhase.closed:
                closed = record.prestart_outcome
                sealed = receipt_from_kwargs(record.kwargs)
                if closed is None or not closed.confirmed or sealed is None or sealed.kind != "unavailable" or sealed.reason != closed.reason or (sealed.owner_user_id, sealed.thread_id, sealed.run_id) != (record.user_id, thread_id, run_id):
                    raise OutputEvidenceError()
                validate_receipt_status(sealed, closed.status)
                if inventory_capture is not None:
                    validate_inventory_pair(sealed, inventory_evidence_from_kwargs(record.kwargs), status=closed.status)
                if journal is not None:
                    await journal.close(flush=False)
                output_confirmed = True
                return
            await run_manager.set_finalizing(run_id, True)
            if output_capture is None or journal is None or not run_manager.supports_output_receipts or getattr(event_store, "supports_durable_output_evidence", False) is not True:
                raise OutputEvidenceError()
            if _is_edit_replay_run(record) and outcome != RunStatus.success and not checkpoint_rollback_completed:
                record.final_checkpoint_id = None
                checkpoint_rollback_completed = await _rollback_to_pre_run_checkpoint(
                    record=record,
                    accessor=accessor,
                    checkpointer=checkpointer,
                    thread_id=thread_id,
                    run_id=run_id,
                    rollback_point=rollback_point,
                    snapshot_capture_failed=snapshot_capture_failed,
                )
                if not checkpoint_rollback_completed:
                    raise OutputEvidenceError()
                await _publish_restored_checkpoint_values(bridge=bridge, run_id=run_id, accessor=accessor, thread_id=thread_id)
            if cancelled and record.abort_action == "rollback" and not checkpoint_rollback_completed and started:
                raise OutputEvidenceError()
            if subagent_events is not None:
                await subagent_events.flush()
            if pre_run_workspace_snapshot is not None:
                await optional_write(record_workspace_changes(event_store, thread_id, run_id, pre_run_workspace_snapshot, user_id=workspace_changes_user_id, extra_excluded_dir_names=workspace_excluded_dir_names), "workspace changes")
            await optional_write(_journal_paused_prompt(), "the paused prompt")
            # Quiesce stops callbacks and drains ALL admitted flush/progress
            # work. Its frozen summaries remain available after detachment.
            await journal.quiesce_output_capture(flush=True)
            completion_data = journal.get_completion_data()
            if delivery_content is None:
                paths = [] if not persist_completion or not chat_files_available else produced_output_paths
                if paths is None:
                    paths = await _produced_output_paths(
                        pre_run_output_snapshot,
                        thread_id=thread_id,
                        user_id=workspace_changes_user_id,
                        extra_excluded_dir_names=workspace_excluded_dir_names,
                        **({"inventory_capture": inventory_capture} if inventory_capture is not None else {}),
                        **output_scan_options,
                    )
                delivery_content = _delivery_content_with_outputs(journal.get_delivery_content(), paths, _runtime_presented_files(getattr(runtime, "context", None)))
            if not await _persist_delivery_receipt(event_store, thread_id=thread_id, run_id=run_id, content=delivery_content):
                raise OutputEvidenceError()
            if persist_completion:
                await run_manager.update_finalizing_progress(run_id, **completion_data)
            if started and checkpointer is not None and outcome == RunStatus.success:
                created = datetime.fromisoformat(record.created_at.replace("Z", "+00:00"))
                updated = datetime.fromisoformat(record.updated_at.replace("Z", "+00:00"))
                await optional_write(_persist_run_duration(checkpointer=checkpointer, thread_id=thread_id, run_id=run_id, duration_seconds=max(0, int((updated - created).total_seconds()))), "the run duration")
            receipt = output_capture.receipt(status=outcome, cancelled=cancelled)
            if isinstance(receipt, TextOutputReceipt):
                audit = await read_durable_output_source(event_store, receipt=receipt)
                if audit.state != "matched":
                    raise OutputEvidenceError()
            if inventory_capture is not None:
                output_view_kwargs = {}
                if output_view_lease is not None:
                    try:
                        output_view_kwargs["output_view"] = await output_view_lease.confirm(output_view_request)
                    except OutputEvidenceError:
                        # A failed routing audit is unknown view coverage,
                        # independent of the already-audited text source.
                        # Explicit None prevents adoption of an older scan.
                        output_view_kwargs["output_view"] = None
                document = inventory_capture.document(
                    receipt,
                    status=outcome,
                    before=pre_run_output_snapshot,
                    after=inventory_capture.final_scan,
                    runtime_presented_files=_field_runtime_presentation(runtime),
                    **output_view_kwargs,
                )
                evidence = await persist_output_inventory(event_store, output_receipt=receipt, status=outcome, document=document)
                attempt = await run_manager.begin_inventory_finalization(record, outcome, output_receipt=receipt, inventory_evidence=evidence, cleanup_outcome=inventory_cleanup, error=record.error, stop_reason=record.stop_reason)

                async def cancel_inventory(decision):
                    return await _finish_cancellation(decision.action) or InventoryCleanupOutcome.unconfirmed()

                result = await run_manager.finalize_inventory(attempt, on_cancel=cancel_inventory)
                if not result.output_receipt_confirmed or not result.inventory_evidence_confirmed:
                    raise OutputEvidenceError()
                output_confirmed = True
                return
            result = await run_manager.finalize_output(run_id, outcome, output_receipt=receipt, error=record.error, stop_reason=record.stop_reason, respect_cancellation=not cancelled)
            if result.cancel_action is not None:
                # Cancellation won while the source was being verified. Keep
                # the durable row active until the actual rollback/stop settles.
                await _finish_cancellation(result.cancel_action)
                if result.cancel_action == "rollback" and started and not checkpoint_rollback_completed:
                    raise OutputEvidenceError()
                outcome = record.status
                receipt = output_capture.receipt(status=outcome, cancelled=True)
                result = await run_manager.finalize_output(run_id, outcome, output_receipt=receipt, error=record.error, stop_reason=record.stop_reason, respect_cancellation=False)
            if not result.output_receipt_confirmed:
                raise OutputEvidenceError()
            output_confirmed = True
        except CaptureIOClosed:
            io_closed = True
            if io_owner is not None:
                io_owner.retire()
            if journal is not None:
                await journal.close(flush=False)
        except BaseException as error:
            # This child may cancel its owning worker via the existing fence.
            # The caller drains it and distinguishes that induced cancellation
            # from a real executed cancellation; no status-only fallback runs.
            if not isinstance(error, asyncio.CancelledError):
                logger.error("Run %s output could not be confirmed: %s", run_id, failure_chain(error))
            if not io_retired():
                await run_manager._mark_ownership_lost(record, require_active=False, reason="Run output evidence could not be confirmed.")
            if journal is not None:
                await journal.close(flush=False)

    try:
        if capture_requested:
            intent = capture_from_kwargs(record.kwargs)
            if intent is None or not run_manager.supports_output_receipts or getattr(event_store, "supports_durable_output_evidence", False) is not True or type(record.user_id) is not str or not record.user_id:
                raise OutputEvidenceError()
            if intent.version == 2:
                if getattr(run_manager, "supports_output_inventory", False) is not True or getattr(event_store, "supports_durable_output_inventory", False) is not True:
                    raise OutputEvidenceError()
                inventory_capture = OutputInventoryCapture(document_version=intent.document_version)
                if ctx.agent_execution is not None:
                    captured_instance = True
                    output_scan_options = {"agent_execution": ctx.agent_execution}
                    produced_output_paths = None
            output_capture = OutputCaptureObserver(
                owner_user_id=record.user_id,
                thread_id=thread_id,
                run_id=run_id,
                publication_id=_preview_publication_id(record),
                hide_thinking=ctx.agent_execution is not None,
                **({"inventory": inventory_capture} if inventory_capture is not None else {}),
            )
        normalized_stream_modes = normalize_stream_modes(stream_modes)
        requested_modes: set[str] = set(normalized_stream_modes)
        lg_modes = to_langgraph_stream_modes(normalized_stream_modes)
        # The journal, the stream and the graph save and send the same message of a lookup.
        lookups = RunLookups(shown=ctx.agent_execution is None)
        # Initialize the run-scoped journal before any fallible or cancellable
        # preflight work. Every terminal run with an event store must reach the
        # shared finally block with a journal available for its run.delivery
        # receipt, including checkpoint validation failures and cancellation
        # while waiting for an earlier run to finish finalizing.
        if event_store is not None:
            from deerflow.runtime.journal import RunJournal

            journal = RunJournal(
                run_id=run_id,
                thread_id=thread_id,
                event_store=event_store,
                admitted_messages=_graph_input_messages(graph_input),
                track_token_usage=getattr(run_events_config, "track_token_usage", True),
                user_id=record.user_id,
                progress_reporter=lambda snapshot: run_manager.update_run_progress(run_id, **snapshot),
                output_capture=output_capture,
                lookups=lookups,
            )
            if "messages-tuple" in requested_modes:
                partial_assistant_response = _PartialAssistantResponseAccumulator()

        if ctx.agent_execution is not None and ctx.agent_execution.work is not None:
            await ctx.agent_execution.work.bind(ctx.agent_execution, record, thread_incarnation)

        # Keep cancellable preflight work under the worker's terminal guard so
        # cancellation cannot strand a pending RunRecord or stream subscriber.
        # Continuations keep their checkpointed projection and control input.
        if isinstance(graph_input, dict) and ctx.agent_execution is None and ctx.mcp_task_repo is not None and record.user_id is not None:
            try:
                if thread_incarnation is _THREAD_INCARNATION_UNSET:
                    raise RuntimeError("MCP task projection requires a server-owned thread incarnation")
                assert thread_incarnation is None or isinstance(thread_incarnation, str)
                task_rows = await ctx.mcp_task_repo.list_by_thread(
                    thread_id,
                    user_id=record.user_id,
                    thread_incarnation=thread_incarnation,
                    limit=20,
                )
                graph_input = {
                    **graph_input,
                    "background_tasks": _project_background_tasks(task_rows),
                }
            except Exception:
                logger.warning("Run %s: failed to project MCP task state", run_id, exc_info=True)

        await run_manager.wait_for_prior_finalizing(
            thread_id,
            run_id,
            abort_event=record.abort_event,
        )

        start_outcome = await run_manager.try_start(run_id)
        if start_outcome is not RunStartOutcome.started:
            if capture_requested and record.startup_phase is RunStartupPhase.closed and record.prestart_outcome is not None:
                # A host-authoritative prestart failure/cancel has already been
                # settled (or fenced). Report a confirmed operator stop without
                # attempting a second seal.
                if record.prestart_outcome.confirmed and record.cancel_actor_kind == "operator" and record.prestart_outcome.reason == "cancelled":
                    from deerflow.agent_instances.contract import RESIDENT_INTERRUPTED

                    terminal_error_frame = {"message": record.error, "name": RESIDENT_INTERRUPTED, "reason": "operator"}
            elif record.abort_event.is_set():
                await _finish_cancellation(
                    record.abort_action,
                    restore_checkpoint=False,
                )
            return
        started = True

        from deerflow.agent_instances.runtime import validate_bound_job

        validate_bound_job(record, ctx.agent_execution, ctx.bound_batch_items)

        async def publish_metadata():
            await bridge.publish(run_id, "metadata", {"run_id": run_id, "thread_id": thread_id})
            if progress is not None:
                await progress.open()

        published_early = False
        if ctx.agent_execution is not None:
            from deerflow.agent_instances.runtime import current_environment, prepare_environment

            environment = current_environment()
            if environment is None or environment.execution is not ctx.agent_execution:
                raise ValueError("Instance execution is missing its trusted host scope")
            environment.bound_batch_items = ctx.bound_batch_items
            environment.run_record = record
            if getattr(environment, "synth_start", None) is not None:
                await publish_metadata()
                published_early = True
            environment.network_answer = ctx.network_answer
            environment.defer_sandbox = ctx.agent_execution.work is None and ctx.bound_batch_items is None and ctx.verify_network_reply is None and getattr(ctx, "network_answer", None) is None
            environment.provider = await prepare_environment(ctx.agent_execution, app_config=ctx.app_config, run_id=record.run_id)
            if ctx.agent_execution.work is not None and getattr(ctx.agent_execution.authority.instances, "residents", None) is not None:
                await ctx.agent_execution.work.sandbox_ready(ctx.agent_execution, environment.provider.sandbox.id)
            from dataclasses import replace

            ctx = replace(ctx, app_config=environment.provider.app_config)
            revision = environment.provider.skill_revision
            config.setdefault("metadata", {})["agent_public_package_revision"] = revision
            if event_store is not None:
                await event_store.put(
                    thread_id=thread_id,
                    run_id=run_id,
                    category="system",
                    event_type="agent.environment",
                    content={
                        "instance_id": ctx.agent_execution.instance.id,
                        "principal_id": ctx.agent_execution.instance.principal.subject_id,
                        "requester_id": record.user_id,
                        "definition_revision": ctx.agent_execution.definition.revision,
                        "public_package_capture_revision": revision,
                        "home_id": ctx.agent_execution.instance.home_id,
                        "native_package_copy": "deferred" if getattr(environment.provider, "binding", None) is not None else "mutable_home_data",
                    },
                )

        if ctx.verify_network_reply is not None:
            await ctx.verify_network_reply(record.run_id)

        goal_wakeup = (record.metadata or {}).get("batch_goal_wakeup") if origin_kind_of(record.metadata) == "subagent_batch" else None
        if goal_wakeup is not None:
            if not await wake_goal_after_external_wait(checkpointer, thread_id, run_id, goal_wakeup):
                await run_manager.set_status(run_id, RunStatus.interrupted, stop_reason="goal_wakeup_superseded")
                return
        if ctx.verify_artifacts is not None:
            await ctx.verify_artifacts()

        if ctx.on_run_admitted is not None:
            try:
                await ctx.on_run_admitted(record, config)
            except Exception:
                logger.warning("Run admission hook failed for %s (non-fatal)", run_id, exc_info=True)

        ctx = await _checked_before_run(ctx, config)

        task_id = lead_task_id(run_id)
        if lead_extensions.needs_task_store:
            identity = TaskInfo(
                task_id=task_id,
                run_id=run_id,
                thread_id=thread_id,
                kind="lead",
                agent_name=record.assistant_id,
                metadata=lifecycle_run_metadata(record.metadata),
            )
            task_store = ExtensionData(task_id)
            # Seed the identity for every hook handed this store, not only
            # lifecycle contributors: compaction events are named from it.
            task_store.set(identity)
            # A lifecycle contributor always implies a task store.
            if extensions.has_task_lifecycle:
                task_info = identity
                await notify_task_start(
                    extensions,
                    task_store,
                    task_info,
                    timeout=_EXTENSION_TASK_NOTIFY_TIMEOUT_SECONDS,
                )

        if not record.ownership_lost and thread_store is not None:
            try:
                if ctx.agent_execution is not None:
                    await run_capture_io(lambda: ctx.agent_execution.authority.update_run_metadata(ctx.agent_execution, status="running"))
                else:
                    await run_capture_io(lambda: thread_store.update_status(thread_id, "running"))
            except Exception:
                logger.debug("Failed to update thread_meta status for %s (non-fatal)", thread_id)
        mode = ctx.checkpoint_channel_mode
        inject_checkpoint_mode(config, mode)
        checkpoint_config = {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": "",
            }
        }
        if checkpointer is not None:
            await aensure_checkpoint_mode_compatible(
                checkpointer,
                checkpoint_config,
                mode,
            )
            configurable = config["configurable"]
            selected_configurable = {
                "thread_id": thread_id,
                "checkpoint_ns": configurable.get("checkpoint_ns", ""),
            }
            for selector_key in ("checkpoint_id", "checkpoint_map"):
                if selector_key in configurable:
                    selected_configurable[selector_key] = configurable[selector_key]
            selected_checkpoint_config = {
                "configurable": selected_configurable,
            }
            if selected_checkpoint_config != checkpoint_config:
                await aensure_checkpoint_mode_compatible(
                    checkpointer,
                    selected_checkpoint_config,
                    mode,
                )

        persist_completion = True

        if ctx.agent_execution is None and ctx.chat_storage_scope is not None:
            prepared_chat = await chat_storage_stack.enter_async_context(ctx.chat_storage_scope(user_id=get_effective_user_id(), thread_id=thread_id))
            if prepared_chat is not None:
                chat_files_available = prepared_chat.mounts.user is not None
                if inventory_capture is not None and intent.document_version == 2:
                    from deerflow.config.paths import peek_scoped_paths

                    output_view_request = OutputViewRequest(record.user_id, thread_id, run_id, peek_scoped_paths(), prepared_chat, io_owner)
                    output_view_lease = await ctx.qualify_output_view(output_view_request)

        if event_store is not None and captured_instance:
            from deerflow.agent_instances.presentation import capture_instance_outputs

            workspace_excluded_dir_names = _workspace_excluded_dir_names(ctx.app_config)
            try:
                pre_run_output_snapshot = await run_capture_io(lambda: capture_instance_outputs(ctx.agent_execution, extra_excluded_dir_names=workspace_excluded_dir_names, observe_roots=True))
            except Exception:
                logger.warning("Could not capture pre-run Home output snapshot for run %s", run_id, exc_info=True)
        if event_store is not None and ctx.agent_execution is None and chat_files_available:
            workspace_changes_user_id = get_effective_user_id()
            workspace_excluded_dir_names = _workspace_excluded_dir_names(ctx.app_config)
            try:
                if inventory_capture is not None:
                    # Thread directories otherwise appear lazily during the run,
                    # and a scan proves nothing about a root that is not there.
                    from deerflow.config.paths import get_paths
                    from deerflow.utils.file_io import run_file_io

                    await run_capture_io(lambda: run_file_io(get_paths().ensure_thread_dirs, thread_id, user_id=workspace_changes_user_id))
                pre_run_output_snapshot = await run_capture_io(
                    lambda: capture_output_snapshot(thread_id, user_id=workspace_changes_user_id, extra_excluded_dir_names=workspace_excluded_dir_names, **({"observe_roots": True} if inventory_capture is not None else {}))
                )
            except Exception:
                logger.warning("Could not capture pre-run output snapshot for run %s", run_id, exc_info=True)
            # Resolved once per run so the pre-run snapshot, the post-run
            # delivery scan, and the workspace-changes scan all agree on the
            # same exclusion set.
            try:
                pre_run_workspace_snapshot = await run_capture_io(
                    lambda: capture_workspace_snapshot(
                        thread_id,
                        user_id=workspace_changes_user_id,
                        extra_excluded_dir_names=workspace_excluded_dir_names,
                    )
                )
            except Exception:
                logger.warning("Could not capture pre-run workspace snapshot for run %s", run_id, exc_info=True)

        # 2. Publish metadata — useStream needs both run_id AND thread_id
        if not published_early:
            await publish_metadata()

        # 3. Build the agent
        from langchain_core.runnables import RunnableConfig
        from langgraph.runtime import Runtime

        # Inject runtime context so middlewares and tools (via ToolRuntime.context) can
        # access thread-level data. langgraph-cli does this automatically; we must do it
        # manually here because we drive the graph through ``agent.astream(config=...)``
        # without passing the official ``context=`` parameter.
        runtime_ctx = _build_runtime_context(
            thread_id,
            run_id,
            config.get("context"),
            ctx.app_config,
            task_store,
            extensions,
            ctx.conversation_reader,
            ctx.agent_runs,
            thread_incarnation=thread_incarnation,
            customer_administration_policy=ctx.customer_administration_policy,
            customer_management_actor=ctx.customer_management_actor,
            storage_provider=ctx.storage_provider,
            agent_execution=ctx.agent_execution,
            scheduler_capability=ctx.scheduler_capability,
            agent_mcp_authority=ctx.agent_mcp_authority,
            who_can_see=getattr(ctx, "who_can_see", None),
        )
        runtime_ctx[RUN_LOOKUPS_CONTEXT_KEY] = lookups
        if getattr(ctx, "previous_model", None):
            from deerflow.models.run_findings import findings_for

            findings_for(run_id).previous_model = ctx.previous_model
        register_sandbox_prewarm_cleanup(runtime_ctx)
        # Bind every checkpoint produced by this run to the effective agent
        # identity that produced its state. Manual compaction uses only this
        # server-overwritten value for memory policy; request metadata cannot
        # forge it, and an explicit default sentinel distinguishes new default
        # checkpoints from unbound legacy state.
        if "agent_name" in runtime_ctx:
            checkpoint_agent_name = runtime_ctx["agent_name"]
        else:
            configurable = config.get("configurable")
            checkpoint_agent_name = configurable.get("agent_name") if isinstance(configurable, dict) else None
        checkpoint_metadata = config.get("metadata")
        if not isinstance(checkpoint_metadata, dict):
            checkpoint_metadata = {}
            config["metadata"] = checkpoint_metadata
        checkpoint_metadata[CHECKPOINT_AGENT_NAME_METADATA_KEY] = DEFAULT_AGENT_NAME_METADATA_VALUE if checkpoint_agent_name is None else checkpoint_agent_name
        _pin_admission_project_context(config, runtime_ctx)
        if knowledge_scope is not None:
            runtime_ctx[KNOWLEDGE_SCOPE_RUNTIME_KEY] = execution_scope(knowledge_scope)
        deerflow_trace_id = _bind_trace_id(config, runtime_ctx)
        # Expose the run-scoped journal under a sentinel key so middleware can
        # write audit events (e.g. SafetyFinishReasonMiddleware recording
        # suppressed tool calls). Double-underscore prefix marks it as a
        # runtime-internal channel; user code must not depend on the key name.
        if journal is not None:
            runtime_ctx["__run_journal"] = journal
        if _run_accepts_inputs(ctx, run_manager, config, runtime_ctx, capture_requested=capture_requested):
            from .input_control import RunInputControl
            from .inputs import INPUT_CONTEXT_KEY, RunInputs

            def record_deferred_result(message):
                if journal is not None and not record.ownership_lost:
                    journal.record_deferred_task_result(message)

            def record_steered_response(message):
                if journal is not None and not record.ownership_lost:
                    journal.record_steered_response(message)

            input_control = RunInputControl(
                RunInputs(run_manager.input_store, run_id, record.user_id, run_manager.worker_id),
                agent_runs=ctx.agent_runs,
                thread_id=thread_id,
                checkpointer=checkpointer,
                on_result=record_deferred_result,
                on_replan=record_steered_response,
            )
            if not ctx.synth_web_queue:
                runtime_ctx[INPUT_CONTEXT_KEY] = input_control
        _install_runtime_context(config, runtime_ctx)
        runtime = Runtime(context=cast(Any, runtime_ctx), store=store)
        config.setdefault("configurable", {})["__pregel_runtime"] = runtime

        # Inject RunJournal as a LangChain callback handler.
        # on_llm_end captures token usage; on_chain_start/end captures lifecycle.
        if journal is not None:
            config.setdefault("callbacks", []).append(journal)

        # Model-side phases ride the same callback seam, on the turn journal's
        # monotonic clock, so the model request and the provider's first text
        # are comparable with the other phases rather than with a wall clock.
        _turn_phases = current_turn_phases()
        if _turn_phases is not None:
            _turn_phases.mark(TurnPhase.ASSEMBLY)
            config.setdefault("callbacks", []).append(TurnPhaseCallbackHandler(_turn_phases))

        # Resolve after runtime context installation so context/configurable reflect
        # the agent name that this run will actually execute.
        config.setdefault("run_name", resolve_root_run_name(config, record.assistant_id))
        initial_runnable_config = RunnableConfig(**config)
        runnable_configs.append(initial_runnable_config)

        def _continuation_runnable_config() -> RunnableConfig:
            continuation_config = dict(config)
            configurable = dict(continuation_config.get("configurable", {}) or {})
            configurable["checkpoint_ns"] = ""
            configurable.pop("checkpoint_id", None)
            configurable.pop("checkpoint_map", None)
            continuation_config["configurable"] = configurable
            continuation = RunnableConfig(**continuation_config)
            runnable_configs.append(continuation)
            return continuation

        agent_factory_kwargs: dict[str, Any] = {"config": initial_runnable_config}
        if ctx.app_config is not None and _agent_factory_supports_app_config(agent_factory):
            agent_factory_kwargs["app_config"] = ctx.app_config
        from deerflow.extensions import bind_agent_build_extensions
        from deerflow.runtime.assembly_evidence import capture_assembly, project_assembly_evidence

        with bind_agent_build_extensions(lead_extensions), bind_customer_administration_policy(ctx.customer_administration_policy or DENIED_CUSTOMER_ADMINISTRATION), capture_assembly():
            # Assemble off-loop: agent construction re-enters
            # get_available_tools(), which may block on MCP cache
            # initialization — it must not stall the calling event loop
            # (issue #5172).
            with phase_span(TurnPhase.AGENT_BUILD):
                agent_result = await run_assembly(agent_factory, **agent_factory_kwargs)
            agent = _agent_graph(agent_result)
            if inventory_capture is not None and not inventory_capture.qualify(getattr(agent_result, "inventory_profile", None), agent):
                raise OutputEvidenceError()
        from deerflow.agents.lead_agent.agent import LeadAgentAssembly

        if isinstance(agent_result, LeadAgentAssembly):
            evidence = project_assembly_evidence(agent_result.descriptor, thread_id=thread_id, run_id=run_id)
            if evidence is not None:
                await run_manager.record_assembly_evidence(run_id, evidence)

        # Assembly resolves request, agent, and authorization fallbacks. Trace the
        # model that will run, rather than the model name originally requested.
        effective_model = _assembled_model_name(agent_result) or record.model_name
        for trace_config in (config, initial_runnable_config):
            inject_langfuse_metadata(
                trace_config,
                thread_id=thread_id,
                user_id=resolve_runtime_user_id(runtime),
                assistant_id=record.assistant_id,
                model_name=effective_model,
                environment=os.environ.get("DEER_FLOW_ENV") or os.environ.get("ENVIRONMENT"),
                deerflow_trace_id=deerflow_trace_id,
            )

        mark_phase(TurnPhase.CHECKPOINT_PREFLIGHT)
        accessor = CheckpointStateAccessor.bind(
            agent,
            checkpointer,
            store=store,
            mode=mode,
        )

        # Capture the pre-run rollback point (materialized state + raw pending
        # writes) before this run mutates the thread. Raw checkpoint blobs
        # cannot reconstruct Delta-channel messages (their checkpoints omit
        # channel_values), so rollback forks the pre-run lineage through the
        # graph and needs the materialized messages up front. Any capture
        # failure disables rollback: restoring an empty or partial message
        # history would silently truncate the thread.
        if checkpointer is not None:
            # A previous successful run may still be persisting duration
            # metadata after its active admission slot is released. Share its
            # checkpoint lock so the rollback snapshot and any resume rewrite
            # are one uninterrupted read/write sequence against the head.
            async with _checkpoint_thread_lock(thread_id):
                try:
                    rollback_point = await _capture_rollback_point(accessor, checkpointer, checkpoint_config)
                except Exception:
                    logger.warning("Could not capture pre-run checkpoint snapshot for run %s", run_id, exc_info=True)
                else:
                    # Only a completed capture proves what the pre-run state was.
                    # ``None`` now unambiguously means the thread had no
                    # checkpoint, so rollback may safely reset it to empty.
                    snapshot_capture_failed = False
                if rollback_point is not None:
                    pre_run_checkpoint_id = rollback_point.config.get("configurable", {}).get("checkpoint_id")
                    pre_existing_message_ids = _collect_pre_existing_message_ids({"messages": list(rollback_point.messages)})

                # Resuming from an older checkpoint is a fork, and a delta fork
                # materializes the abandoned sibling's writes back into state
                # (#4458). Rewrite it as a linear head write *after* the rollback
                # point is captured, so cancel-with-rollback still restores the
                # real pre-run head rather than the rolled-back one.
                resumed_messages = await _linearize_delta_checkpoint_resume(
                    accessor=accessor,
                    checkpointer=checkpointer,
                    config=config,
                    thread_id=thread_id,
                    run_id=run_id,
                    resume_command=graph_input is None or _is_resume_command_input(graph_input),
                )
            if resumed_messages is not None:
                # The graph now starts from the selected state, so the
                # current-run message boundary is that state, not the head we
                # captured for rollback.
                pre_existing_message_ids = _collect_pre_existing_message_ids({"messages": list(resumed_messages)})
                initial_runnable_config = RunnableConfig(**config)
                runnable_configs.append(initial_runnable_config)

        runtime_ctx[CURRENT_RUN_PRE_EXISTING_MESSAGE_IDS_KEY] = frozenset(pre_existing_message_ids)
        _install_runtime_context(config, runtime_ctx)
        if inventory_capture is not None:
            # Use the actual selected materialized state after resume handling,
            # including full mode's explicit older-checkpoint selection. A head
            # history guess cannot distinguish current offers from inherited UX.
            if checkpointer is None:
                if getattr(agent, "checkpointer", None) is not None:
                    raise OutputEvidenceError()
                inventory_capture.bind_baseline({})
            else:
                async with _checkpoint_thread_lock(thread_id):
                    selected = await accessor.aget(initial_runnable_config)
                    selected_values = getattr(selected, "values", None)
                    if not isinstance(selected_values, Mapping):
                        raise OutputEvidenceError()
                    inventory_capture.bind_baseline(selected_values)

        scheduled_objective = _scheduled_goal_objective(record, ctx.scheduled_task_runtime)
        if scheduled_objective is not None:
            # Track the instance before admitting the write: synchronous saver
            # commits are drained even if host cancellation arrives mid-write.
            scheduled_goal = build_goal_state(scheduled_objective, now=canonical_run_created_at(record.created_at))
            record.scheduled_goal_cleanup_pending = True
            terminal_status_kwargs["persist"] = False
            try:
                await _install_scheduled_goal(checkpointer=checkpointer, accessor=accessor, thread_id=thread_id, goal=scheduled_goal)
            except GoalWriteConflict:
                # Rejected before the write was admitted. Even an equal goal
                # snapshot belongs to its original writer, never this run.
                scheduled_goal = None
                record.scheduled_goal_cleanup_pending = False
                if event_store is None:
                    terminal_status_kwargs.pop("persist", None)
                raise

        if scheduled_goal is None:
            await _clear_stale_scheduled_goal(record=record, run_manager=run_manager, bridge=bridge, checkpointer=checkpointer, accessor=accessor)

        # Full-mode replay keeps its historical message fork, but the owner's
        # current goal and budget must win. Read after scheduled-goal preflight
        # so a cleaned-up occurrence goal cannot be reintroduced by the input.
        configurable = config.get("configurable", {})
        selected_checkpoint_id = configurable.get("checkpoint_id")
        if checkpointer is not None and mode == "full" and isinstance(graph_input, dict) and isinstance(selected_checkpoint_id, str) and selected_checkpoint_id and not configurable.get("checkpoint_ns"):
            async with _checkpoint_thread_lock(thread_id):
                current = await accessor.aget(checkpoint_config)
                if _checkpoint_id(current) != selected_checkpoint_id:
                    current_values = getattr(current, "values", None) or {}
                    graph_input = dict(graph_input)
                    if graph_input.get("goal") is None:
                        # merge_goal ignores plain None, including a goal that
                        # the user cleared or completed after the selected turn.
                        graph_input["goal"] = Overwrite(copy.deepcopy(current_values.get("goal")))
                    graph_input["goal_outcome"] = None

        # Persist the model assembly resolved — the default when the request
        # named none, or a fallback when the requested model is unavailable —
        # so the stored model_name reflects the actual model used (#3109).
        if effective_model and effective_model != record.model_name:
            await run_manager.update_model_name(record.run_id, effective_model)

        # 4. Attach checkpointer and store
        if checkpointer is not None:
            agent.checkpointer = checkpointer
        if store is not None:
            agent.store = store

        # 5. Set interrupt nodes
        if interrupt_before:
            agent.interrupt_before_nodes = interrupt_before
        if interrupt_after:
            agent.interrupt_after_nodes = interrupt_after

        logger.info("Run %s: streaming with modes %s (requested: %s)", run_id, lg_modes, requested_modes)

        # Buffer subagent step events and persist them in batches (#3779) instead
        # of one low-frequency put() per step on the hot stream loop. Flushed in
        # the finally block so buffered steps survive abort/exception paths too.
        subagent_events = _SubagentEventBuffer(event_store, thread_id, run_id)
        # A synth's thinking is shown to nobody, and a ``<think>`` element in the
        # answer's text can reach the stream in pieces: one memory for the run.
        live_thinking = LiveThinking() if ctx.agent_execution is not None else None

        def _get_goal_evaluator_model() -> Any:
            nonlocal goal_evaluator_model
            if goal_evaluator_model is None:
                goal_evaluator_model = create_goal_evaluator_model(
                    model_name=record.model_name,
                    app_config=ctx.app_config,
                )
            return goal_evaluator_model

        # Built once per run, not per _stream_once call: goal continuations
        # re-enter the stream and would otherwise discard the resolved seqs.
        seq_stamper = _build_seq_stamper(event_store, thread_id, journal) if "values" in requested_modes else None

        def _fallback_scope(chunk: Any, mode: str) -> set[str] | None:
            """Message IDs allowed to decide this run's fallback for one frame.

            ``None`` means this frame only establishes the boundary and must not
            latch a fallback. Without a captured pre-run snapshot, the first values
            frame can be entirely replayed history; later frames are compared
            against that baseline.
            """
            nonlocal fallback_boundary_ids, fallback_boundary_frozen
            if not snapshot_capture_failed or checkpointer is None:
                return pre_existing_message_ids
            if mode in {"checkpoints", "debug"}:
                # Introspection snapshots can contain the full pre-run state.
                # They seed the boundary but never decide the current status.
                if not fallback_boundary_frozen:
                    fallback_boundary_ids = (fallback_boundary_ids or set()) | _collect_message_ids_deep(chunk)
                return None
            if mode not in {"values", "updates"}:
                return pre_existing_message_ids
            # Inspection frames after graph output begins can contain current-run
            # errors. Only the initial replay can add IDs to the exclusion set.
            fallback_boundary_frozen = True
            if fallback_boundary_ids is None:
                # Establish the boundary even when the frame is empty: a new
                # thread's first message-bearing frame can be the current fallback.
                fallback_boundary_ids = _collect_message_ids_deep(chunk)
                return None
            return pre_existing_message_ids | fallback_boundary_ids

        history = result_history.History(run_id, getattr(rollback_point, "result_sources", None), getattr(rollback_point, "messages", ()), getattr(rollback_point, "summary", None))
        if checkpointer is not None and selected_checkpoint_config != checkpoint_config:
            history = await result_history.selected(run_id, accessor, selected_checkpoint_config, resumed_messages)
        if snapshot_capture_failed and checkpointer is not None:
            history.unknown = True
        if ctx.scheduled_task_runtime is not None:
            from deerflow.scheduler import instruction_sources

            instruction_sources.receive(history, ctx.scheduled_task_runtime, record, graph_input)
        graph_input = result_history.notification(history, getattr(record, "_notification_source", None), graph_input)

        async def _stream_once(input_payload: Any, stream_config: RunnableConfig) -> None:
            from deerflow.runtime.tool_sources import collect_sources

            with result_history.bind(thread_id, history), collect_sources(history.receive):
                await _consume(input_payload, stream_config)

        async def _consume(input_payload: Any, stream_config: RunnableConfig) -> None:
            nonlocal invocation_id, llm_error_fallback_message
            if input_control is not None:
                await input_control.inputs.reopen(queue_only=ctx.synth_web_queue)
            # Marked per attempt rather than once: a retried or resumed stream
            # is a second graph start, and a turn that paid for two says so.
            mark_phase(TurnPhase.GRAPH_START)
            file_tool_chunk_batcher = _LargeFileToolChunkBatcher() if "messages-tuple" in requested_modes else None
            # A Goal continuation is a distinct graph invocation on the same run and thread.
            invocation = uuid4()
            invocation_id = invocation.hex
            stream_config["metadata"] = {**(stream_config.get("metadata") or {}), _GRAPH_INVOCATION_KEY: invocation_id}
            # Capture and the journal share the actual LangGraph root ID.
            # Each captured continuation gets its own epoch.
            root_id = invocation if output_capture is not None else (stream_config.get("run_id") or invocation)
            if journal is not None:
                stream_config = {**stream_config, "run_id": root_id}
                runnable_configs.append(stream_config)
                journal.step_limit_root = root_id
            try:
                async with _checkpoint_thread_lock(thread_id):
                    if output_capture is not None:
                        output_capture.begin_epoch(root_id, input_payload, pre_existing_ids=pre_existing_message_ids)
                    if len(lg_modes) == 1 and not stream_subgraphs:
                        # Single mode, no subgraphs: astream yields raw chunks
                        single_mode = lg_modes[0]
                        stream = agent.astream(input_payload, config=stream_config, stream_mode=single_mode)
                        broke_on_abort = False
                        try:
                            async for chunk in _graph_stream_events(stream, accessor, thread_id, invocation_id, journal):
                                if record.abort_event.is_set():
                                    broke_on_abort = True
                                    logger.info("Run %s abort requested — stopping", run_id)
                                    break
                                if _withheld(single_mode, chunk):
                                    continue
                                if single_mode == "messages":
                                    chunk = lookups.for_stream(chunk)
                                if single_mode != "custom":
                                    # Custom frames carry task_* events whose payload can hold a delegated
                                    # subagent's messages; see the multi-mode branch below.
                                    scope_ids = _fallback_scope(chunk, single_mode)
                                    if scope_ids is not None:
                                        llm_error_fallback_message = llm_error_fallback_message or _extract_llm_error_fallback_message(chunk, scope_ids)
                                sse_event = _lg_mode_to_sse_event(single_mode)
                                single_payload = _serialize_preview_chunk(chunk, mode=single_mode, output_capture=output_capture, thinking=live_thinking)
                                if single_mode == "values" and seq_stamper is not None:
                                    single_payload = await seq_stamper.stamp(single_payload)
                                await bridge.publish(run_id, sse_event, single_payload)
                                await _withdraw_previews(bridge, run_id, live_thinking)
                                if single_mode == "messages" and partial_assistant_response is not None:
                                    partial_assistant_response.observe(chunk)
                                if single_mode == "custom":
                                    await subagent_events.add(chunk)
                        finally:
                            close_error = sys.exception()
                            try:
                                await close_agent_stream(stream)
                            except asyncio.CancelledError as exc:
                                _log_cancelled_stream_close_failure(
                                    exc,
                                    run_id=run_id,
                                    abort_requested=broke_on_abort or record.abort_event.is_set(),
                                )
                                raise
                            except Exception:
                                abort_requested = broke_on_abort or record.abort_event.is_set()
                                if close_error is None and not abort_requested:
                                    raise
                                if abort_requested:
                                    logger.warning("Could not close aborted agent stream for run %s", run_id, exc_info=True)
                                else:
                                    logger.debug("Could not close agent stream for run %s", run_id, exc_info=True)
                        return
                    # Multiple modes or subgraphs: astream yields tuples
                    stream = agent.astream(
                        input_payload,
                        config=stream_config,
                        stream_mode=lg_modes,
                        subgraphs=stream_subgraphs,
                    )
                    broke_on_abort = False
                    try:
                        async for item in _graph_stream_events(stream, accessor, thread_id, invocation_id, journal):
                            if record.abort_event.is_set():
                                broke_on_abort = True
                                logger.info("Run %s abort requested — stopping", run_id)
                                break

                            mode, chunk, namespace = _unpack_stream_item(item, lg_modes, stream_subgraphs)
                            if mode is None:
                                continue
                            if mode == "messages" and not namespace:
                                chunk = lookups.for_stream(chunk)

                            if not namespace and mode != "custom":
                                # Only root-graph frames may decide the parent run's error
                                # fallback: a delegated subagent's marked fallback is the
                                # executor's to map (task_failed), not this run's. That
                                # includes the child messages task_running custom events
                                # carry, which are root frames too.
                                scope_ids = _fallback_scope(chunk, mode)
                                if scope_ids is not None:
                                    llm_error_fallback_message = llm_error_fallback_message or _extract_llm_error_fallback_message(chunk, scope_ids)
                            await _publish_stream_item(
                                bridge=bridge,
                                run_id=run_id,
                                mode=mode,
                                chunk=chunk,
                                namespace=namespace,
                                file_tool_chunk_batcher=file_tool_chunk_batcher,
                                subagent_events=subagent_events,
                                seq_stamper=seq_stamper,
                                output_capture=output_capture,
                                thinking=live_thinking,
                            )
                            if not namespace and mode == "messages" and partial_assistant_response is not None:
                                partial_assistant_response.observe(chunk)
                    finally:
                        close_error = sys.exception()
                        try:
                            await close_agent_stream(stream)
                        except asyncio.CancelledError as exc:
                            _log_cancelled_stream_close_failure(
                                exc,
                                run_id=run_id,
                                abort_requested=broke_on_abort or record.abort_event.is_set(),
                            )
                            raise
                        except Exception:
                            abort_requested = broke_on_abort or record.abort_event.is_set()
                            if close_error is None and not abort_requested:
                                raise
                            if abort_requested:
                                logger.warning("Could not close aborted agent stream for run %s", run_id, exc_info=True)
                            else:
                                logger.debug("Could not close agent stream for run %s", run_id, exc_info=True)
            finally:
                if journal is not None:
                    journal.step_limit_root = None
                stream_error = sys.exception()
                if file_tool_chunk_batcher is not None:
                    try:
                        for publish_chunk in file_tool_chunk_batcher.finish():
                            await bridge.publish(run_id, "messages", _serialize_preview_chunk(publish_chunk, mode="messages", thinking=live_thinking))
                    except Exception:
                        if stream_error is None:
                            raise
                        logger.debug("Could not flush pending file-tool chunks for run %s", run_id, exc_info=True)

        # 7. Stream the requested turn, then optionally continue hidden goal turns.
        # Clear any stale stop_reason before the first (user-visible) turn only.
        # Continuation turns preserve a cap reason from the user turn: a run that
        # hits a cap during the user turn IS capped even if hidden goal-evaluator
        # turns complete cleanly afterward (#4176 review).
        if isinstance(runtime.context, dict):
            runtime.context.pop("stop_reason", None)
            runtime.context.pop(TOOL_REFUSAL_REASON_CONTEXT_KEY, None)

        def capture_goal_verdict(evaluated_goal: GoalState, evaluation: GoalEvaluation, stand_down_reason: str | None) -> None:
            nonlocal final_goal_verdict
            if scheduled_goal is not None and not _goal_instance_matches(scheduled_goal, evaluated_goal):
                return
            final_goal_verdict = dict(evaluation)
            final_goal_verdict["relied_on_assumption"] = bool(evaluation.get("relied_on_assumption", False)) if evaluation["satisfied"] else False
            # Hidden goal turns this run took; the task page shows the count.
            final_goal_verdict["continuations"] = int(evaluated_goal.get("continuation_count", 0))
            if stand_down_reason:
                final_goal_verdict["stand_down_reason"] = stand_down_reason
                if stand_down_reason.startswith("thread_changed"):
                    final_goal_verdict.update(satisfied=False, blocker="missing_evidence", relied_on_assumption=False)

        evidence_execution_started = True
        with bind_output_snapshot(
            pre_run_output_snapshot,
            thread_id=thread_id,
            run_id=run_id,
            user_id=workspace_changes_user_id,
            extra_excluded_dir_names=workspace_excluded_dir_names,
        ):
            await _stream_once(graph_input, initial_runnable_config)
        if input_control is not None:
            await input_control.confirm_checkpoint()
        while not record.abort_event.is_set() and not llm_error_fallback_message and (journal is None or not journal.had_llm_error_fallback):
            continuation_input = await _prepare_goal_continuation_input(
                bridge=bridge,
                accessor=accessor,
                checkpointer=checkpointer,
                thread_id=thread_id,
                run_id=run_id,
                model_name=record.model_name,
                app_config=ctx.app_config,
                evaluator_model_factory=_get_goal_evaluator_model,
                abort_event=record.abort_event,
                user_id=resolve_runtime_user_id(runtime),
                deerflow_trace_id=deerflow_trace_id,
                task_store=task_store,
                extensions=extensions,
                run_stop_reason=runtime.context.get("stop_reason") if isinstance(runtime.context, dict) else None,
                interaction_policy=resolve_run_interaction_policy(config),
                expected_goal=scheduled_goal,
                verdict_callback=capture_goal_verdict,
                usage_callback=journal.record_external_llm_usage_records if journal is not None else None,
            )
            if isinstance(continuation_input, _GoalCompletionCandidate):
                goal_completion = continuation_input
                break
            if continuation_input is None or record.abort_event.is_set():
                break
            await _stream_once(continuation_input, _continuation_runnable_config())

        record.goal_verdict = final_goal_verdict

        # 8. Final status
        await _ensure_stream_producer_lease()
        stop_reason = runtime_ctx.get("stop_reason")
        if record.abort_event.is_set():
            await _finish_cancellation(record.abort_action)
        elif llm_error_fallback_message or (journal is not None and journal.had_llm_error_fallback):
            # Deliberately no `error` frame here, unlike the delivery check below.
            # The fallback was streamed and stored as a visible assistant message
            # carrying the provider failure (tagged `deerflow_error_fallback`), so
            # this turn never looked like a silent success; a frame would only
            # duplicate that notice. The record still commits `error` for
            # accounting and retry purposes.
            error_msg = llm_error_fallback_message
            if error_msg is None and journal is not None:
                error_msg = journal.llm_error_fallback_message
            error_reason = getattr(llm_error_fallback_message, "reason", None)
            error_msg = error_msg or "LLM provider failed after retries"
            if journal is not None and isinstance(error_reason, str):
                # The run's failure by its class, which readers such as chat apps tell in their own words.
                journal.record_model_failure(error_reason, getattr(llm_error_fallback_message, "model", None))
                if notice := getattr(llm_error_fallback_message, "notice", None):
                    journal.record_failure_notice(notice, graph_input)
            if stop_reason in GOAL_RUN_HARD_STOP_REASONS:
                from deerflow.sandbox.lease import cancel_sandbox_execution_lease_async

                try:
                    await cancel_sandbox_execution_lease_async(runtime_ctx)
                except Exception:
                    logger.warning("Failed to stop commands after provider fallback for run %s", run_id, exc_info=True)
            await _ensure_finalizing_before_edit_failure(run_manager, record)
            cancel_action = await run_manager.set_status_if_not_cancelled(
                run_id,
                RunStatus.error,
                error=error_msg,
                stop_reason=stop_reason if stop_reason in GOAL_RUN_HARD_STOP_REASONS else MODEL_REFUSED_STOP_REASON if error_reason in MODEL_REFUSED_ERROR_REASONS else None,
                **terminal_status_kwargs,
            )
            if cancel_action is not None:
                await _finish_cancellation(cancel_action)
        else:
            runtime_context = runtime.context if isinstance(runtime.context, dict) else None
            # Guard middlewares that hard-stop a run by stripping tool_calls
            # stamp stop_reason into runtime.context so the worker can surface
            # it on the run record:
            #   loop_detection      -> "loop_capped"
            #   token_budget        -> "token_capped"
            #   safety_finish_reason -> "safety_capped"
            #   subagent_limit       -> "subagent_limit_capped"
            #   model_length_finish_reason -> "model_length_capped" / "model_stream_interrupted"
            #
            # If more guards grow stop_reason semantics, consider a publish/
            # collect pattern (e.g. each guard middleware publishes its cap
            # reason to a dedicated runtime.context channel, and the worker
            # collects the most severe / first / all reasons) instead of each
            # guard writing directly to the same key.
            if stop_reason in GOAL_RUN_HARD_STOP_REASONS:
                from deerflow.sandbox.lease import cancel_sandbox_execution_lease_async

                await cancel_sandbox_execution_lease_async(runtime_ctx)
            if stop_reason is None and runtime_context is not None:
                # A service wanted a person's approval and none was attending:
                # the call had no effect. Imported here: deerflow.mcp's package
                # import reaches back into the config modules.
                from deerflow.mcp.service_questions import VENDOR_CONTEXT_KEY, unattended_stop_reason

                if runtime_context.get(VENDOR_CONTEXT_KEY):
                    stop_reason = unattended_stop_reason(runtime_context[VENDOR_CONTEXT_KEY])
            if stop_reason is None and runtime_context is not None and runtime_context.get("sandbox_id") is None:
                # A refused sandbox call the run survived, and no later call got
                # the sandbox: the turn's sandboxed work never ran. A guard's stop
                # wins, and a turn whose retry found a slot is not refused. This
                # is the lead agent's context; a delegated task has its own.
                stop_reason = runtime_context.get(TOOL_REFUSAL_REASON_CONTEXT_KEY)
            produced_output_paths = (
                await _produced_output_paths(
                    pre_run_output_snapshot,
                    thread_id=thread_id,
                    user_id=workspace_changes_user_id,
                    extra_excluded_dir_names=workspace_excluded_dir_names,
                    **({"inventory_capture": inventory_capture} if inventory_capture is not None else {}),
                    **output_scan_options,
                )
                if event_store is not None and (ctx.agent_execution is None or captured_instance) and chat_files_available
                else []
            )
            delivery_content = _delivery_content_with_outputs(
                journal.get_delivery_content() if journal is not None else _empty_delivery_content(),
                produced_output_paths,
                _runtime_presented_files(runtime_context),
                pre_run_snapshot=pre_run_workspace_snapshot,
            )
            delivery_error = _delivery_error(delivery_content)
            terminal_error = delivery_error
            if delivery_error is not None:
                # The terminal status being reported is the delivery error, so
                # the reason has to explain that one; without it a client that
                # reloads cannot tell this run from any other failed run.
                if stop_reason in GOAL_RUN_HARD_STOP_REASONS:
                    record.source_hard_stop = stop_reason
                stop_reason = DELIVERY_INCOMPLETE_STOP_REASON
            elif stop_reason == MODEL_STREAM_INTERRUPTED_STOP_REASON and ctx.agent_execution is not None and ctx.agent_execution.work is not None:
                # Work settlement and failure notices require a matching failed
                # run. The guard has already delivered the interruption notice.
                from deerflow.agents.middlewares.model_length_finish_reason_middleware import interrupted_reply_notice

                terminal_error = interrupted_reply_notice(runtime_ctx.get("locale"))
            else:
                await _pin_run_checkpoint(record, checkpointer, invocation_id)
            cancel_action = await run_manager.set_status_if_not_cancelled(
                run_id,
                RunStatus.error if terminal_error else RunStatus.success,
                error=terminal_error,
                stop_reason=stop_reason,
                goal_verdict=record.goal_verdict,
                **terminal_status_kwargs,
            )
            if cancel_action is not None:
                await _finish_cancellation(cancel_action)
            elif delivery_error is not None and not record.ownership_lost:
                await publish_delivery_failure(bridge, run_id, message=delivery_error, content=delivery_content)

    except CaptureIOClosed:
        io_closed = True
        if io_owner is not None:
            io_owner.retire()
    except asyncio.CancelledError:
        if not io_retired():
            await _finish_cancellation(record.abort_action)

    except Exception as exc:
        if io_retired():
            # A late graph/close exception is not evidence of an executed
            # failure after the host has withdrawn all new I/O authority.
            return

        try:
            from deerflow.sandbox.lease import cancel_sandbox_execution_lease_async

            await cancel_sandbox_execution_lease_async(runtime_ctx)
        except Exception:
            logger.warning("Failed to stop commands after run failure", exc_info=True)
        checkpoint_resume_rejected = isinstance(exc, CheckpointResumeRejected)
        error_msg = error_text(exc)
        # A failed model call's text can quote the call's key: the record,
        # the stream and the log get its sentence and its status instead.
        model_failure = _escaped_model_failure(journal, exc, ctx.app_config, record.model_name)
        if model_failure is not None:
            error_msg = model_failure[0]
        guard_reason = (runtime_ctx or {}).get("stop_reason") if evidence_execution_started else None
        stop_status_kwargs: dict[str, Any] = {"stop_reason": guard_reason} if guard_reason in GOAL_RUN_HARD_STOP_REASONS else {}
        if isinstance(exc, GraphRecursionError) and evidence_execution_started and not stop_status_kwargs:
            # The run used up its step budget: an expected stop, not a crash.
            # Report it plainly with the outputs it never presented, and stand
            # the goal down without an evaluator call.
            logger.warning("Run %s stopped at its step limit: %s", run_id, error_msg)
            produced_output_paths = await _produced_output_paths(
                pre_run_output_snapshot,
                thread_id=thread_id,
                user_id=workspace_changes_user_id,
                extra_excluded_dir_names=workspace_excluded_dir_names,
                **output_scan_options,
            )
            delivery_content = _delivery_content_with_outputs(
                journal.get_delivery_content() if journal is not None else _empty_delivery_content(),
                produced_output_paths,
                _runtime_presented_files(getattr(runtime, "context", None)),
                pre_run_snapshot=pre_run_output_snapshot,
            )
            error_msg = _recursion_capped_message(config.get("recursion_limit"), delivery_content)
            if not record.abort_event.is_set():
                await _prepare_goal_continuation_input(
                    bridge=bridge,
                    accessor=accessor,
                    checkpointer=checkpointer,
                    thread_id=thread_id,
                    run_id=run_id,
                    model_name=record.model_name,
                    app_config=ctx.app_config,
                    abort_event=record.abort_event,
                    user_id=resolve_runtime_user_id(runtime),
                    deerflow_trace_id=deerflow_trace_id,
                    task_store=task_store,
                    extensions=extensions,
                    run_stop_reason=_RECURSION_CAPPED_STOP_REASON,
                    interaction_policy=resolve_run_interaction_policy(config),
                    expected_goal=scheduled_goal,
                    verdict_callback=capture_goal_verdict,
                )
                record.goal_verdict = final_goal_verdict
            stop_status_kwargs = {"stop_reason": _RECURSION_CAPPED_STOP_REASON, "goal_verdict": record.goal_verdict}
        elif model_failure is not None:
            logger.error("Run %s failed: a model call failed (%s)", run_id, model_failure[1])
        else:
            logger.exception("Run %s failed: %s", run_id, error_msg)
        from deerflow.agent_instances.runtime import run_error

        await _ensure_stream_producer_lease()
        try:
            facts = await run_error(ctx.agent_execution, record, exc)
            # A lost command receipt can supersede the exception that unwound the
            # graph. Persist and stream that refusal with its own retry semantics.
            reported_error = facts.pop("refusal", exc)
            if reported_error is not exc:
                error_msg = str(reported_error)
            reason_kwargs = {"stop_reason": facts["stop_reason"]} if facts["stop_reason"] is not None else {}
            # An expected step-limit stop keeps its own stop reason.
            status_kwargs = {**reason_kwargs, **stop_status_kwargs}
            await _ensure_finalizing_before_edit_failure(run_manager, record)
            cancel_action = await run_manager.set_status_if_not_cancelled(
                run_id,
                RunStatus.error,
                error=error_msg,
                **status_kwargs,
                **terminal_status_kwargs,
            )
        except asyncio.CancelledError:
            await _finish_cancellation(record.abort_action)
        else:
            if cancel_action is not None:
                await _finish_cancellation(cancel_action, restore_checkpoint=not checkpoint_resume_rejected)
            elif not record.ownership_lost:
                from deerflow.agent_instances.contract import Refusal

                refusal = {"reason": reported_error.reason, "status": reported_error.status, **reported_error.extra} if isinstance(reported_error, Refusal) else {}
                mapped = {key: value for key, value in facts.items() if key not in {"stop_reason", "reason"}}
                if facts["reason"] is not None:
                    mapped["reason"] = facts["reason"]
                error_frame = {**_run_error_frame(error_msg, reported_error), **refusal, **mapped}
                if record.status not in (RunStatus.pending, RunStatus.running) and getattr(record, "terminal_status_persisted", True):
                    await bridge.publish(run_id, "error", error_frame)
                else:
                    terminal_error_frame = error_frame

    finally:
        completion_hook_task: asyncio.Task[None] | None = None
        host_interrupted = False

        def interrupt_completion_hook() -> None:
            nonlocal host_interrupted
            host_interrupted = True
            if completion_hook_task is not None:
                completion_hook_task.cancel()

        async def finalize() -> None:
            nonlocal completion_hook_task
            nonlocal journal, seq_stamper
            nonlocal accessor, agent, agent_result, cancel_action, checkpoint_rollback_completed
            nonlocal completion_data, deferred_finalization_interrupt, delivery_content, goal_completion, goal_evaluator_model
            nonlocal graph_input, pre_run_workspace_snapshot, produced_output_paths, rollback_point, runtime
            nonlocal runtime_ctx, subagent_events, task_info, task_store, terminal_error_frame
            nonlocal pre_run_output_snapshot

            try:
                if input_control is not None:
                    try:
                        await input_control.close()
                        if not record.ownership_lost:
                            await input_control.confirm_checkpoint()
                            if record.status != RunStatus.success or record.stop_reason:
                                await input_control.inputs.pause()
                    except Exception:
                        logger.warning("Could not finalize Run input receipts for %s", run_id, exc_info=True)
                try:
                    if capture_requested and not io_retired():
                        from deerflow.utils.file_io import await_drained

                        try:
                            await await_drained(_settle_captured_output())
                        except asyncio.CancelledError as exc:
                            if not record.ownership_lost:
                                deferred_finalization_interrupt = _defer_finalization_interrupt(deferred_finalization_interrupt, exc)
                    if record.ownership_lost:
                        logger.warning(
                            "Skipping durable finalization for run %s because this worker no longer owns its lease",
                            run_id,
                        )

                    # A rejected resume has not written state; compensating it through
                    # the state-only graph would itself discard the pending Sends.
                    if not capture_requested and not record.ownership_lost and _is_edit_replay_run(record) and record.status != RunStatus.success and not checkpoint_resume_rejected:
                        if not record.finalizing:
                            await run_manager.set_finalizing(run_id, True)
                        try:
                            if not checkpoint_rollback_completed:
                                record.final_checkpoint_id = None
                                checkpoint_rollback_completed = await _rollback_to_pre_run_checkpoint(
                                    record=record,
                                    accessor=accessor,
                                    checkpointer=checkpointer,
                                    thread_id=thread_id,
                                    run_id=run_id,
                                    rollback_point=rollback_point,
                                    snapshot_capture_failed=snapshot_capture_failed,
                                )
                            if checkpoint_rollback_completed:
                                await _publish_restored_checkpoint_values(
                                    bridge=bridge,
                                    run_id=run_id,
                                    accessor=accessor,
                                    thread_id=thread_id,
                                )
                                logger.info("Run %s edit replay restored pre-run checkpoint %s", run_id, pre_run_checkpoint_id)
                        except Exception:
                            logger.warning("Run %s edit replay rollback failed", run_id, exc_info=True)

                    # Persist any subagent step events still buffered (#3779) — including on
                    # abort/exception paths, where the stream loop broke before its own flush.
                    if not capture_requested and not record.ownership_lost and subagent_events is not None:
                        try:
                            await subagent_events.flush()
                        finally:
                            subagent_events.log_summary()

                    if not capture_requested and not record.ownership_lost and event_store is not None and pre_run_workspace_snapshot is not None:
                        try:
                            await record_workspace_changes(
                                event_store,
                                thread_id,
                                run_id,
                                pre_run_workspace_snapshot,
                                user_id=workspace_changes_user_id,
                                extra_excluded_dir_names=workspace_excluded_dir_names,
                            )
                        except Exception:
                            logger.warning("Failed to record workspace changes for run %s", run_id, exc_info=True)

                    # Flush buffered journal events before the terminal receipt. The
                    # receipt uses a run-scoped idempotent write shared with recovery, then
                    # the staged terminal status is persisted. This ordering closes the
                    # crash window where a terminal run could otherwise outlive its receipt.
                    # A fenced worker leaves receipt recovery to the peer that claimed it.
                    if not capture_requested and not record.ownership_lost and journal is not None:
                        if record.status == RunStatus.interrupted and partial_assistant_response is not None:
                            journal.record_interrupted_ai_responses(partial_assistant_response.messages())
                        try:
                            await _journal_paused_prompt()
                        except Exception:
                            logger.warning("Failed to journal the paused prompt for run %s", run_id, exc_info=True)
                        try:
                            await journal.flush()
                        except Exception:
                            logger.warning("Failed to flush journal for run %s", run_id, exc_info=True)

                        if delivery_content is None:
                            if not persist_completion or not chat_files_available:
                                # Preflight/admission failed before execution started;
                                # no output scan was due for this run.
                                produced_output_paths = []
                            elif produced_output_paths is None:
                                produced_output_paths = await _produced_output_paths(pre_run_output_snapshot, thread_id=thread_id, user_id=workspace_changes_user_id, extra_excluded_dir_names=workspace_excluded_dir_names)
                            delivery_content = _delivery_content_with_outputs(
                                journal.get_delivery_content(),
                                produced_output_paths,
                                _runtime_presented_files(getattr(runtime, "context", None)),
                                pre_run_snapshot=pre_run_output_snapshot,
                            )
                        receipt_persisted = await _persist_delivery_receipt(event_store, thread_id=thread_id, run_id=run_id, content=delivery_content)
                        if produced_output_paths and record.status == RunStatus.success and not receipt_persisted:
                            await run_manager.set_status(run_id, RunStatus.error, error=_DELIVERY_RECEIPT_FAILED_ERROR, persist=False)
                            # A receipt failure has no specialized incomplete-output
                            # verdict. Publish the terminal error after confirmation so
                            # clients never observe a silent successful END.
                            terminal_error_frame = {"message": _DELIVERY_RECEIPT_FAILED_ERROR, "name": _RUN_ERROR_NAME}

                    if not capture_requested and not record.ownership_lost and journal is not None and persist_completion:
                        try:
                            # Advance the final completion fields and timestamp without
                            # terminalizing the durable row. That active row continues to
                            # fence peer checkpoint writers through the duration write.
                            completion_data = journal.get_completion_data()
                            await run_manager.update_finalizing_progress(run_id, **completion_data)
                        except Exception:
                            logger.warning("Failed to persist finalizing run progress for %s (non-fatal)", run_id, exc_info=True)

                    # Keep the durable run row active through its final duration checkpoint
                    # write. A peer Gateway admits history migration from the durable row,
                    # not this worker's staged terminal status; terminalizing first would
                    # let that migration read an unfinished lifetime and race this write.
                    if not capture_requested and started and not record.ownership_lost and checkpointer is not None and record.status == RunStatus.success:
                        try:
                            created = datetime.fromisoformat(record.created_at.replace("Z", "+00:00"))
                            updated = datetime.fromisoformat(record.updated_at.replace("Z", "+00:00"))
                            # Match legacy history semantics: turn_duration is the whole
                            # RunRecord lifetime in integer seconds, including admission
                            # delay. Persist zero for sub-second successful turns.
                            duration = max(0, int((updated - created).total_seconds()))
                            await _persist_run_duration(checkpointer=checkpointer, thread_id=thread_id, run_id=run_id, duration_seconds=duration)
                        except Exception:
                            logger.debug("Failed to persist run duration for thread %s run %s (non-fatal)", thread_id, run_id)

                    if scheduled_goal is not None and not record.ownership_lost and checkpointer is not None:
                        if record.abort_event.is_set() and record.abort_action == "rollback" and not checkpoint_rollback_completed:
                            await _finish_cancellation("rollback")
                        # Scheduled goals are occurrence-scoped. Keep the real run slot
                        # active through cleanup so a peer's next user turn cannot
                        # inherit this goal. Ordinary goals retain terminal-first cleanup.
                        cleanup_task = asyncio.create_task(
                            _clear_scheduled_goal(goal=scheduled_goal, record=record, run_manager=run_manager, bridge=bridge, checkpointer=checkpointer, owned_admission=True, invocation_id=invocation_id, accessor=accessor),
                            name=f"scheduled-goal-cleanup-{run_id}",
                        )
                        try:
                            deferred_finalization_interrupt = await _await_task_stop_after_host_cancellation(cleanup_task, deferred_finalization_interrupt)
                        except Exception:
                            logger.warning("Could not remove scheduled goal for run %s", run_id, exc_info=True)
                            await run_manager.set_status(run_id, RunStatus.error, error=_SCHEDULED_GOAL_CLEANUP_FAILED_ERROR, persist=False)
                            terminal_error_frame = {"message": _SCHEDULED_GOAL_CLEANUP_FAILED_ERROR, "name": _RUN_ERROR_NAME}

                    if not capture_requested and not record.ownership_lost and (event_store is not None or scheduled_goal is not None or record.rollback_finalization_pending):
                        try:
                            # Even after bounded receipt retries are exhausted, persist the
                            # real worker outcome. Leaving a successful row inflight would
                            # let lease recovery rewrite it as an error with a synthetic
                            # zero receipt.
                            if record.abort_event.is_set():
                                if scheduled_goal is not None or record.status == RunStatus.success:
                                    # A cancel may arrive while receipt or scheduled
                                    # cleanup is awaiting I/O. Apply the accepted action
                                    # to a still-staged success, including
                                    # rollback, before committing any terminal outcome.
                                    await _finish_cancellation(record.abort_action, restore_checkpoint=not checkpoint_rollback_completed)
                                await run_manager.persist_current_status(run_id)
                            else:
                                cancel_action = await run_manager.set_status_if_not_cancelled(run_id, record.status, error=record.error, stop_reason=record.stop_reason, goal_verdict=record.goal_verdict)
                                if cancel_action is not None:
                                    await _finish_cancellation(cancel_action)
                                    await run_manager.persist_current_status(run_id)
                        except Exception:
                            logger.warning("Failed to persist terminal status for run %s after delivery receipt attempts", run_id, exc_info=True)
                    # Only a confirmed terminal write or ownership loss releases the
                    # renewal barrier in multi-worker mode. A returned/aborted call is
                    # not evidence that this worker committed its terminal outcome.
                    if record.terminal_commit_pending and run_manager.can_release_terminal_barrier(record):
                        record.terminal_commit_pending = False

                    # Captured runs run their follow-ups only after output evidence is confirmed.
                    followups_confirmed = (not capture_requested or output_confirmed) and not io_retired()
                    if followups_confirmed and not record.ownership_lost and journal is not None and persist_completion:
                        try:
                            # Persist token usage + convenience fields to RunStore
                            completion_data = completion_data or journal.get_completion_data()
                            from deerflow.models.run_findings import model_completion

                            await run_manager.update_run_completion(run_id, status=record.status.value, **completion_data, **model_completion(run_id, journal, ctx.app_config))
                        except Exception:
                            logger.warning("Failed to persist run completion for %s (non-fatal)", run_id, exc_info=True)

                    if scheduled_goal is not None and not record.ownership_lost:
                        status_confirmed = await run_manager.persist_current_status(run_id)
                        if not status_confirmed:
                            await run_manager._mark_ownership_lost(record, reason="Scheduled run terminal status could not be confirmed after goal cleanup.", require_active=False)
                        # Late cancellation can still drain a rollback after goal
                        # cleanup. Retain admission/heartbeat protection through that
                        # rollback and the actual durable terminal acknowledgement.
                        record.scheduled_goal_cleanup_pending = False

                    # A satisfied evaluator is only a candidate until artifact delivery,
                    # receipt persistence and durable cancellation arbitration have ended.
                    # Status writes are best-effort in single-worker mode: confirm the
                    # existing outcome before deleting recoverable goal state.
                    if followups_confirmed and scheduled_goal is None and goal_completion is not None and record.status == RunStatus.success and not record.abort_event.is_set() and not record.ownership_lost:
                        try:
                            status_confirmed = output_confirmed if capture_requested else await run_manager.persist_current_status(run_id)
                            if status_confirmed:
                                await _clear_completed_goal(
                                    candidate=goal_completion,
                                    invocation_id=invocation_id,
                                    record=record,
                                    run_manager=run_manager,
                                    bridge=bridge,
                                    accessor=accessor,
                                    checkpointer=checkpointer,
                                    **({"finalizing_run": record} if record.finalizing else {}),
                                )
                        except Exception:
                            logger.warning("Could not finalize satisfied goal for thread %s", thread_id, exc_info=True)

                    if (
                        followups_confirmed
                        and started
                        and not record.ownership_lost
                        and checkpointer is not None
                        and (record.status == RunStatus.interrupted or (record.status == RunStatus.error and record.stop_reason == _RECURSION_CAPPED_STOP_REASON))
                        and not _is_edit_replay_run(record)
                    ):
                        try:
                            await run_manager.wait_for_prior_finalizing(thread_id, run_id)
                            if not await run_manager.has_later_started_run(thread_id, run_id):
                                await _ensure_interrupted_title(checkpointer=checkpointer, thread_id=thread_id, app_config=ctx.app_config, graph_input=graph_input, accessor=accessor, record=record)
                        except Exception:
                            logger.debug("Failed to generate interrupted title for thread %s (non-fatal)", thread_id)

                    # Sync title from checkpoint to threads_meta.display_name
                    if followups_confirmed and started and not record.ownership_lost and checkpointer is not None and thread_store is not None:
                        try:
                            ckpt_config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
                            ckpt_tuple = await checkpointer.aget_tuple(ckpt_config)
                            if ckpt_tuple is not None:
                                ckpt = getattr(ckpt_tuple, "checkpoint", {}) or {}
                                title = ckpt.get("channel_values", {}).get("title")
                                if title:
                                    if ctx.agent_execution is not None:
                                        await run_capture_io(lambda: ctx.agent_execution.authority.update_run_metadata(ctx.agent_execution, display_name=title))
                                    else:
                                        await run_capture_io(lambda: thread_store.update_display_name(thread_id, title))
                        except Exception:
                            logger.debug("Failed to sync title for thread %s (non-fatal)", thread_id)

                    # Update threads_meta status based on run outcome
                    if followups_confirmed and started and not record.ownership_lost and thread_store is not None:
                        try:
                            final_status = "idle" if record.status == RunStatus.success else record.status.value
                            if ctx.agent_execution is not None:
                                await run_capture_io(lambda: ctx.agent_execution.authority.update_run_metadata(ctx.agent_execution, status=final_status, ended=True))
                            else:
                                await run_capture_io(lambda: thread_store.update_status(thread_id, final_status))
                        except Exception:
                            logger.debug("Failed to update thread_meta status for %s (non-fatal)", thread_id)

                    if started and not record.ownership_lost and accessor is not None and record.status == RunStatus.success and not record.abort_event.is_set() and record.human_input_request is None:
                        try:
                            from deerflow.agents.human_input import extract_unanswered_human_input_request

                            record.human_input_request = extract_unanswered_human_input_request(await _materialized_checkpoint_messages(accessor, thread_id))
                        except Exception:
                            logger.debug("Failed to inspect trailing human_input_request for run %s (non-fatal)", run_id, exc_info=True)

                    # A captured run's terminal is owned by its fenced output commit; never fall back.
                    if not capture_requested and not record.ownership_lost and not getattr(record, "terminal_status_persisted", True):
                        try:
                            await run_manager.persist_current_status(run_id)
                        except Exception:
                            logger.warning("Failed to confirm terminal status for run %s before completion hook", run_id, exc_info=True)

                    if followups_confirmed and not record.ownership_lost and getattr(record, "terminal_status_persisted", True) and ctx.on_run_completed is not None:
                        try:
                            # Preserve hook liveness without forwarding cancellation
                            # to the finalizer's durable writes or resource cleanup.
                            async def invoke_completion_hook() -> None:
                                await ctx.on_run_completed(record)

                            completion_hook_task = asyncio.create_task(invoke_completion_hook(), name=f"run-completion-hook-{run_id}")
                            if host_interrupted:
                                await asyncio.sleep(0)
                                completion_hook_task.cancel()
                            await completion_hook_task
                        except Exception:
                            logger.warning("Run completion hook failed for %s (non-fatal)", run_id, exc_info=True)
                        except BaseException as exc:
                            # A terminal hook must not leave replacement runs blocked or
                            # stream consumers waiting indefinitely.
                            deferred_finalization_interrupt = _defer_finalization_interrupt(
                                deferred_finalization_interrupt,
                                exc,
                            )
                            logger.warning(
                                "Run completion hook interrupted for %s; completing finalization first",
                                run_id,
                            )
                        finally:
                            completion_hook_task = None

                    if task_info is not None and task_store is not None and not io_retired():
                        # Keep the finalizing barrier held until stop observers finish, so
                        # a same-thread replacement cannot overlap this task's lifecycle.
                        task_stop = asyncio.create_task(
                            notify_task_stop(
                                extensions,
                                task_store,
                                stopped_task_info(
                                    task_info,
                                    status=record.status.value,
                                    has_error=bool(record.error),
                                    step_limit_reached=record.stop_reason == _RECURSION_CAPPED_STOP_REASON,
                                    goal_verdict=lifecycle_goal_verdict(record.goal_verdict),
                                    persisted=not record.ownership_lost and record.terminal_status_persisted,
                                ),
                                lead_task_outcome(
                                    aborted=(record.abort_event.is_set() or record.status == RunStatus.interrupted),
                                    succeeded=record.status == RunStatus.success,
                                ),
                                timeout=_EXTENSION_TASK_NOTIFY_TIMEOUT_SECONDS,
                            ),
                            name=f"extension-task-stop-{run_id}",
                        )
                        try:
                            deferred_finalization_interrupt = await _await_task_stop_after_host_cancellation(
                                task_stop,
                                deferred_finalization_interrupt,
                            )
                        except Exception:
                            logger.warning(
                                "Extension task-stop notification failed for run %s (non-fatal)",
                                run_id,
                                exc_info=True,
                            )
                        except BaseException as exc:
                            # Cancellation here must not strand the finalizing barrier or
                            # leave stream consumers waiting for the end frame.
                            deferred_finalization_interrupt = _defer_finalization_interrupt(
                                deferred_finalization_interrupt,
                                exc,
                            )
                            logger.warning(
                                "Extension task-stop notification interrupted for run %s; completing cleanup first",
                                run_id,
                            )
                    if not record.ownership_lost and journal is not None and not io_retired():
                        evidence_failure = None
                        try:

                            async def confirm_terminal() -> None:
                                nonlocal evidence_failure
                                from deerflow.runtime.events.terminal import confirm_terminal_event

                                status = run_manager.terminal_event_status(record)
                                if status is None:
                                    evidence_failure = "Terminal event lacks an attributable final commit ACK"
                                    raise RuntimeError(evidence_failure)
                                confirmation = await confirm_terminal_event(
                                    event_store,
                                    thread_id=thread_id,
                                    run_id=run_id,
                                    status=status,
                                    user_id=record.user_id,
                                    authorized=lambda: run_manager.terminal_event_status(record) == status,
                                )
                                if not confirmation.confirmed:
                                    evidence_failure = f"Terminal event confirmation: {confirmation.value}."
                                    raise RuntimeError(evidence_failure)

                            evidence_receipt = await journal.finish_evidence(before_receipt=confirm_terminal)
                            if subagent_events is not None and not subagent_events.writes_confirmed:
                                evidence_failure = "Subagent event writes could not be confirmed."
                            elif evidence_receipt is not None:
                                from deerflow.runtime.events.store.db import DbRunEventStore

                                if isinstance(event_store, DbRunEventStore) and current_producer() is not None:
                                    if not await event_store.close_producer(current_producer()):
                                        raise RuntimeError("Run evidence producer could not be closed")
                                if not evidence_execution_started:
                                    evidence_failure = "Lead graph execution did not begin; producer coverage is partial."
                                elif not await run_manager.seal_completed_evidence(run_id, evidence_receipt):
                                    evidence_failure = "The owning worker could not persist the journal seal."
                        except BaseException as exc:
                            evidence_failure = evidence_failure or f"Journal seal failed ({type(exc).__name__})."
                            if not isinstance(exc, Exception):
                                deferred_finalization_interrupt = _defer_finalization_interrupt(deferred_finalization_interrupt, exc)
                            logger.warning("Failed to seal completed-run evidence for %s (non-fatal)", run_id, exc_info=True)
                        if evidence_failure is not None:
                            try:
                                await run_manager.mark_evidence_partial(run_id, error=evidence_failure)
                            except Exception:
                                logger.warning("Failed to persist partial evidence for %s (non-fatal)", run_id, exc_info=True)
                            except BaseException as exc:
                                deferred_finalization_interrupt = _defer_finalization_interrupt(deferred_finalization_interrupt, exc)
                                logger.warning("Partial evidence persistence interrupted for %s; completing cleanup first", run_id)

                except asyncio.CancelledError:
                    # The local fence stops a finalizer stuck in a store or
                    # follow-up await; the fenced stream must still end below.
                    # Nothing else cancels this task (the host's cancellation
                    # is deferred by _drain_run_finalization).
                    if not record.ownership_lost:
                        raise
                    logger.warning("Finalization for fenced run %s was stopped; closing its stream", run_id)

                if record.finalizing:
                    await run_manager.set_finalizing(run_id, False)

                terminal_stream_authorized = not record.ownership_lost and record.status not in (RunStatus.pending, RunStatus.running) and getattr(record, "terminal_status_persisted", True)
                if io_retired():
                    # The host withdrew this run's I/O authority; publish nothing.
                    pass
                elif terminal_stream_authorized:
                    # A late cancellation can replace a staged cleanup or delivery
                    # error. Publish the frame only for the terminal error that won.
                    if terminal_error_frame is not None and record.status == RunStatus.error and record.error == terminal_error_frame.get("message"):
                        await bridge.publish(
                            run_id,
                            "error",
                            terminal_error_frame,
                        )
                    await _publish_terminal_stream()
                elif record.ownership_lost and not terminal_stream_closed:
                    # HartMesh closes a fenced stream with an explicit unconfirmed
                    # outcome so clients stop waiting; a lost producer lease refuses it.
                    from deerflow.utils.file_io import await_drained

                    try:
                        await await_drained(_close_fenced_stream())
                    except BaseException:
                        logger.warning("Could not close fenced run stream for %s", run_id)
                else:
                    logger.warning(
                        "Skipping stream end for run %s because its durable terminal status is unconfirmed",
                        run_id,
                    )

                if deferred_finalization_interrupt is not None:
                    if record.ownership_lost and isinstance(deferred_finalization_interrupt, asyncio.CancelledError):
                        # Only the local fence cancels this finalizer (the host's
                        # cancellation is deferred by _drain_run_finalization); a
                        # fenced run has finished its local work and closed its
                        # stream, so the fence's own stop is not re-raised.
                        logger.info("Finalization for fenced run %s ended after its local stop", run_id)
                    else:
                        raise deferred_finalization_interrupt
            finally:
                try:
                    if journal is not None:
                        try:
                            await journal.close(flush=not record.ownership_lost and not io_retired())
                        except Exception:
                            logger.warning("Failed to close journal for run %s", run_id, exc_info=True)
                finally:
                    if stream_producer_lease_started:
                        try:
                            await bridge.finish_producer_lease(run_id)
                        except Exception:
                            logger.warning(
                                "Failed to finish stream producer lease for run %s",
                                run_id,
                                exc_info=True,
                            )
                    lease_cleanup_interrupt: BaseException | None = None
                    try:
                        from deerflow.sandbox.lease import release_sandbox_execution_lease_async

                        await release_sandbox_execution_lease_async(runtime_ctx)
                        if ctx.agent_execution is not None and ctx.agent_execution.work is not None:
                            ctx.agent_execution.work.owned_cleanup_confirmed = True
                    except Exception:
                        logger.warning("Failed to release sandbox execution lease for run %s", run_id, exc_info=True)
                    except BaseException as exc:
                        # release_async completes the underlying cleanup before it
                        # re-raises cancellation. Defer that interruption until the
                        # worker has dropped all other run-scoped references too.
                        lease_cleanup_interrupt = exc
                        logger.warning(
                            "Sandbox execution lease cleanup was interrupted for run %s; completing local cleanup first",
                            run_id,
                        )
                    finally:
                        if output_view_lease is not None:
                            output_view_lease.retire()
                        try:
                            await chat_storage_stack.aclose()
                        except BaseException as exc:
                            if lease_cleanup_interrupt is None:
                                lease_cleanup_interrupt = exc
                            logger.warning("Chat storage scope cleanup failed for run %s; completing local cleanup first", run_id, exc_info=True)
                        _release_run_scoped_references(
                            runnable_configs,
                            runtime_ctx,
                            journal,
                        )
                    # Drop graph and per-run payload references before the terminal
                    # worker task itself becomes collectable.
                    # Diagnostic tracebacks can retain this frame. Release both
                    # the journal and the stamper callback that closes over it.
                    seq_stamper = None
                    journal = None
                    agent = None
                    agent_result = None
                    accessor = None
                    runtime = None
                    runtime_ctx = None
                    rollback_point = None
                    subagent_events = None
                    goal_evaluator_model = None
                    goal_completion = None
                    task_store = None
                    task_info = None
                    pre_run_workspace_snapshot = None
                    pre_run_output_snapshot = None
                    delivery_content = None
                    produced_output_paths = None
                    graph_input = {}

                    # Durable finalization and terminal publication may depend on
                    # external backends, but local housekeeping must always run.
                    record.scheduled_goal_cleanup_pending = False
                    if ctx.schedule_stream_cleanup is not None:
                        try:
                            ctx.schedule_stream_cleanup(run_id, 60.0)
                        except CaptureIOClosed:
                            pass
                    elif not capture_requested:
                        _create_contextless_task(bridge.cleanup(run_id, delay=60))
                    # Preserve the existing five-minute grace period for local
                    # join/status paths, then release the terminal record, completed
                    # task, and request payload. Durable run history remains available
                    # through RunStore.
                    _create_contextless_task(run_manager.cleanup(run_id))
                    _schedule_terminal_cycle_collection()

                    if lease_cleanup_interrupt is not None:
                        raise lease_cleanup_interrupt

        # The registered worker remains the owner until every terminal and
        # resource-cleanup await settles. Never cancel or detach this task.
        # Finalization continues the worker's own work: run it in the worker's
        # context, not a copy, so scopes the worker entered (chat storage paths,
        # host-scoped context variables) can still be reset when it closes them.
        host = asyncio.current_task()
        finalizer = asyncio.create_task(finalize(), name=f"run-finalization-{run_id}", **({"context": host.get_context()} if host is not None else {}))
        record.finalization_task = finalizer
        if stream_producer_lease_started:
            transfer_producer_lease = _declared_bridge_method(
                bridge,
                "transfer_producer_lease",
            )
            if transfer_producer_lease is not None:
                transfer_producer_lease(run_id, finalizer)
        await _drain_run_finalization(finalizer, on_host_cancel=interrupt_completion_hook)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


# Stops that end the run with an error before the turn has a final reply: the
# goal stands down without an evaluator call, since there is nothing to judge.
_GOAL_RUN_ERROR_STOP_REASONS = frozenset({_RECURSION_CAPPED_STOP_REASON})


@dataclass(frozen=True)
class _GoalCompletionCandidate:
    goal: GoalState
    conversation_signature: str
    evaluation: GoalEvaluation


def _scheduled_goal_objective(record: RunRecord, scheduled_runtime: Mapping[str, Any] | None) -> str | None:
    if scheduled_runtime is None or scheduled_runtime.get("goal_objective") is None:
        return None
    metadata = record.metadata or {}
    if (
        not record.user_id
        or not schedules_access.record_of(scheduled_runtime, record.user_id)
        or scheduled_runtime.get("task_id") != metadata.get("scheduled_task_id")
        or scheduled_runtime.get("occurrence_id") != metadata.get("scheduled_task_run_id")
    ):
        raise ValueError("Scheduled goal authority does not match the admitted occurrence")
    objective = metadata.get("scheduled_goal_objective")
    if not isinstance(objective, str) or objective != scheduled_runtime.get("goal_objective"):
        raise ValueError("Scheduled goal snapshot does not match the admitted objective")
    return objective


async def _install_scheduled_goal(*, checkpointer: Any, accessor: CheckpointStateAccessor, thread_id: str, goal: GoalState) -> None:
    if checkpointer is None:
        raise RuntimeError("Scheduled goals require a checkpointer")
    async with goal_thread_lock(thread_id), _checkpoint_thread_lock(thread_id):
        checkpoint = await _call_checkpointer_method(checkpointer, "aget_tuple", "get_tuple", {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})
        if checkpoint is not None:
            if _read_checkpoint_goal(checkpoint) is not None or any(_is_visible_message(message) for message in await _materialized_checkpoint_messages(accessor, thread_id)):
                raise GoalWriteConflict("A scheduled goal requires a fresh conversation")
        await write_thread_goal(checkpointer, thread_id, goal, as_node="scheduled_goal", create_if_missing=True, expected_checkpoint_id=_checkpoint_id(checkpoint))


async def _clear_scheduled_goal(
    *,
    goal: GoalState,
    record: RunRecord,
    run_manager: RunManager,
    bridge: StreamBridge | None,
    checkpointer: Any,
    owned_admission: bool = False,
    invocation_id: str | None = None,
    accessor: CheckpointStateAccessor | None = None,
) -> None:
    """Release only this occurrence's goal under a real run/checkpoint slot."""
    try:
        reservation = _checkpoint_thread_lock(record.thread_id) if owned_admission else run_manager.reserve_thread_operation(record.thread_id, kind=ThreadOperationKind.checkpoint_write, user_id=record.user_id)
        async with goal_thread_lock(record.thread_id), reservation:
            if owned_admission and not await run_manager.owns_active_admission(record):
                return
            checkpoint = await _call_checkpointer_method(checkpointer, "aget_tuple", "get_tuple", {"configurable": {"thread_id": record.thread_id, "checkpoint_ns": ""}})
            if checkpoint is None or not _goal_instance_matches(goal, _read_checkpoint_goal(checkpoint)) or record.ownership_lost:
                return
            await write_thread_goal(checkpointer, record.thread_id, None, as_node="scheduled_goal", expected_checkpoint_id=_checkpoint_id(checkpoint))
            await _pin_run_checkpoint(record, checkpointer, invocation_id)
            if bridge is not None:
                await _publish_owned_goal_values(bridge, record, accessor)
    except (GoalWriteConflict, ConflictError):
        return


async def clear_recovered_scheduled_goal(record: RunRecord, *, run_manager: RunManager, checkpointer: Any) -> None:
    """Clean an idle recovered occurrence; an admitted new run wins safely.

    Verify durable owner/thread/timestamp/objective identity before acquiring
    the existing checkpoint reservation. Busy threads defer to worker preflight.
    No ORM writer transaction spans a checkpointer write.
    """
    metadata = record.metadata or {}
    objective = metadata.get("scheduled_goal_objective")
    if checkpointer is None or not record.user_id or not isinstance(objective, str):
        return
    try:
        timestamp = canonical_run_created_at(record.created_at)
        expected = build_goal_state(objective, now=timestamp)
        source = await run_manager.scheduled_goal_source(record.thread_id, user_id=record.user_id, created_at=timestamp, objective=expected["objective"])
        if source is None or source.run_id != record.run_id:
            return
        await _clear_scheduled_goal(goal=expected, record=record, run_manager=run_manager, bridge=None, checkpointer=checkpointer)
    except Exception:
        logger.warning("Unable to remove recovered scheduled goal for run %s; preserving it for guarded worker preflight", record.run_id, exc_info=True)


async def _clear_stale_scheduled_goal(*, record: RunRecord, run_manager: RunManager, bridge: StreamBridge, checkpointer: Any, accessor: CheckpointStateAccessor | None = None) -> None:
    """Before a new turn, remove a provably terminal predecessor's goal only."""
    if checkpointer is None or not record.user_id:
        return
    async with goal_thread_lock(record.thread_id), _checkpoint_thread_lock(record.thread_id):
        checkpoint = await _call_checkpointer_method(checkpointer, "aget_tuple", "get_tuple", {"configurable": {"thread_id": record.thread_id, "checkpoint_ns": ""}})
        current = _read_checkpoint_goal(checkpoint) if checkpoint is not None else None
        if current is None:
            return
        try:
            created_at = canonical_run_created_at(current.get("created_at", ""))
        except (TypeError, ValueError):
            return
        if current.get("created_at") != created_at:
            # Only this canonical representation is emitted by the scheduled
            # installer; equivalent user timestamps are not provenance.
            return
        try:
            source = await run_manager.scheduled_goal_source(record.thread_id, user_id=record.user_id, created_at=created_at, objective=current["objective"])
        except Exception as exc:
            # Idle recovery can defer cleanup, but a new run must not inherit
            # an unverified goal. Keep cancellation and the checkpoint intact.
            raise RuntimeError("Scheduled goal recovery could not verify the existing goal's ownership. Agent execution did not start; the goal was preserved.") from exc
        if source is None or not await run_manager.owns_active_admission(record):
            return
        try:
            await write_thread_goal(checkpointer, record.thread_id, None, as_node="scheduled_goal_recovery", expected_checkpoint_id=_checkpoint_id(checkpoint))
            await _publish_owned_goal_values(bridge, record, accessor)
        except GoalWriteConflict:
            return


async def _clear_completed_goal(
    *,
    candidate: _GoalCompletionCandidate,
    invocation_id: str | None = None,
    record: RunRecord,
    run_manager: RunManager,
    bridge: StreamBridge,
    accessor: CheckpointStateAccessor,
    checkpointer: Any,
    finalizing_run: RunRecord | None = None,
) -> None:
    """Clear only the evaluated goal after the run has successfully finalized."""
    try:
        # Terminal status has released the run's admission. Use the same durable
        # reservation as other out-of-run checkpoint writers; a peer that already
        # admitted a new run wins, even before it has written any checkpoint.
        async with (
            goal_thread_lock(record.thread_id),
            run_manager.reserve_thread_operation(record.thread_id, kind=ThreadOperationKind.checkpoint_write, user_id=record.user_id, **({"finalizing_run": finalizing_run} if finalizing_run is not None else {})),
        ):
            checkpoint_tuple = await _call_checkpointer_method(
                checkpointer,
                "aget_tuple",
                "get_tuple",
                {"configurable": {"thread_id": record.thread_id, "checkpoint_ns": ""}},
            )
            if checkpoint_tuple is None:
                logger.debug("Skipping goal completion for run %s: checkpoint is unavailable", record.run_id)
                return
            # Full equality is intentional: even same-instance goal updates must win over clearing.
            if _read_checkpoint_goal(checkpoint_tuple) != candidate.goal:
                logger.debug("Skipping goal completion for run %s: goal snapshot changed", record.run_id)
                return
            messages = await _materialized_checkpoint_messages(accessor, record.thread_id)
            if visible_conversation_signature(messages) != candidate.conversation_signature:
                logger.debug("Skipping goal completion for run %s: visible conversation changed", record.run_id)
                return
            if record.status != RunStatus.success or record.abort_event.is_set() or record.ownership_lost:
                logger.debug(
                    "Skipping goal completion for run %s: status=%s, aborted=%s, ownership_lost=%s",
                    record.run_id,
                    record.status.value,
                    record.abort_event.is_set(),
                    record.ownership_lost,
                )
                return
            # Duration bookkeeping may advance the checkpoint after evaluation.
            # Compare goal/conversation above, then guard against stale writes.
            # The record lands in the same checkpoint as the clear, or not at all.
            await write_thread_goal(
                checkpointer,
                record.thread_id,
                None,
                as_node="goal_evaluator",
                expected_checkpoint_id=_checkpoint_id(checkpoint_tuple),
                outcome=build_goal_outcome(candidate.goal, candidate.evaluation, reply_message_id=latest_visible_assistant_message_id(messages)),
            )
            await _pin_run_checkpoint(record, checkpointer, invocation_id)
            await _publish_owned_goal_values(bridge, record, accessor)
    except GoalWriteConflict:
        logger.debug("Skipping goal completion for run %s: checkpoint changed before the goal write", record.run_id)
        return
    except ConflictError:
        return


async def _goal_checkpoint_values(accessor: CheckpointStateAccessor | None, thread_id: str) -> dict[str, Any] | None:
    """Read the state a Goal write left, as the run's other ``values`` frames show it.

    The writer returns raw channels, which in delta mode omit the messages or
    hold a snapshot marker. The frame only informs readers, so a read that
    fails leaves it out and does not undo the write.
    """
    if accessor is None:
        return None
    try:
        snapshot = await accessor.aget({"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})
    except Exception as exc:
        logger.warning("Could not read the goal checkpoint of thread %s; skipping its stream frame (%s)", thread_id, type(exc).__name__)
        return None
    values = getattr(snapshot, "values", None)
    return values if isinstance(values, dict) else None


async def _publish_owned_goal_values(bridge: StreamBridge, record: RunRecord, accessor: CheckpointStateAccessor | None) -> None:
    values = await _goal_checkpoint_values(accessor, record.thread_id)
    # The read can outlive this worker's lease on the run.
    if values is not None and not record.ownership_lost:
        await bridge.publish(record.run_id, "values", serialize_for_stream(values, mode="values"))


async def _pin_run_checkpoint(record: RunRecord, checkpointer: Any, invocation_id: str | None) -> None:
    """Only the worker's last graph invocation can establish its root result."""
    if checkpointer is None or invocation_id is None or record.ownership_lost:
        return
    # A Goal cleanup must not leave the pre-clear snapshot eligible if its new pin fails.
    record.final_checkpoint_id = None
    config = {"configurable": {"thread_id": record.thread_id, "checkpoint_ns": ""}}
    try:
        checkpoint = await _call_checkpointer_method(checkpointer, "aget_tuple", "get_tuple", config)
        if checkpoint is not None and not record.ownership_lost and checkpoint.metadata.get(_GRAPH_INVOCATION_KEY) == invocation_id:
            checkpoint_id = root_checkpoint_id(checkpoint.config, record.thread_id)
            if checkpoint_id and checkpoint.checkpoint.get("id") == checkpoint_id:
                record.final_checkpoint_id = checkpoint_id
    except Exception:
        logger.warning("Could not identify final checkpoint for run %s", record.run_id)


def _checkpoint_id(checkpoint_tuple: Any) -> str | None:
    config = getattr(checkpoint_tuple, "config", {}) or {}
    configurable = config.get("configurable", {}) if isinstance(config, dict) else {}
    checkpoint_id = configurable.get("checkpoint_id") if isinstance(configurable, dict) else None
    if isinstance(checkpoint_id, str):
        return checkpoint_id
    checkpoint = getattr(checkpoint_tuple, "checkpoint", {}) or {}
    if isinstance(checkpoint, dict) and isinstance(checkpoint.get("id"), str):
        return checkpoint["id"]
    return None


def _goal_instance_matches(left: GoalState | None, right: GoalState | None) -> bool:
    if not left or not right:
        return False
    same_status = left.get("status") == right.get("status") == "active"
    same_objective = left.get("objective") == right.get("objective")
    same_created_at = left.get("created_at") == right.get("created_at")
    return same_status and same_objective and same_created_at


async def _materialized_checkpoint_messages(accessor: CheckpointStateAccessor, thread_id: str) -> list[Any]:
    """Read ``messages`` through the mode-matched accessor.

    Raw ``channel_values`` reads see a sentinel in delta mode; only a
    materialized read reconstructs the list.  Raw checkpoint tuples remain
    valid for tuple-level metadata (checkpoint id, ``pending_writes``).
    """
    snapshot = await accessor.aget({"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})
    values = getattr(snapshot, "values", None) or {}
    messages = values.get("messages") if isinstance(values, dict) else None
    return list(messages) if isinstance(messages, list) else []


def _read_checkpoint_goal(checkpoint_tuple: Any) -> GoalState | None:
    checkpoint = getattr(checkpoint_tuple, "checkpoint", {}) or {}
    channel_values = checkpoint.get("channel_values", {}) if isinstance(checkpoint, dict) else {}
    raw_goal = channel_values.get("goal") if isinstance(channel_values, dict) else None
    return copy.deepcopy(raw_goal) if isinstance(raw_goal, dict) else None


def _has_durable_goal_turn_receipt(checkpoint_tuple: Any, messages: list[Any]) -> bool:
    """Return true when a completed visible assistant turn is safely checkpointed.

    ``pending_writes`` is the durability signal: a ``CheckpointTuple`` carries no
    ``tasks`` field (those live on a ``StateSnapshot``), so the presence of any
    queued writes is what tells us the turn is still in flight.
    """
    if _checkpoint_id(checkpoint_tuple) is None:
        return False
    if getattr(checkpoint_tuple, "pending_writes", None):
        return False
    for message in reversed(messages):
        # A tool result, a pending call or an empty final message must not
        # let an earlier assistant preamble stand in for a finished reply.
        kind = _message_type(message)
        if starts_goal_turn(message) or kind == "tool":
            return False
        if kind == "ai":
            return not is_unfinished_tool_reply(message) and bool(visible_assistant_text(message))
        if _is_visible_message(message) and message_to_text(message).strip():
            return False
    return False


def _ends_on_human_input_request(messages: list[Any]) -> bool:
    """Return true when the turn ended on a Human Input Card the user has not answered.

    ``ask_clarification`` and the sandbox network prompt put the request in a
    ToolMessage artifact and end the graph there, so it sits in the trailing run of
    tool results. Continuing would tell the agent to keep going while the question is
    still open, so the evaluator is not asked.
    """
    for message in reversed(messages):
        if _message_type(message) != "tool":
            return False
        artifact = message.get("artifact") if isinstance(message, dict) else getattr(message, "artifact", None)
        human_input = artifact.get("human_input") if isinstance(artifact, Mapping) else None
        if isinstance(human_input, Mapping) and human_input.get("kind") == "human_input_request":
            return True
    return False


def _stand_down_reason(goal: GoalState, evaluation: GoalEvaluation, no_progress_count: int) -> str | None:
    if evaluation["satisfied"]:
        return None
    if evaluation["blocker"] != "goal_not_met_yet":
        return f"blocked:{evaluation['blocker']}"
    # Default caps mirror should_continue_goal so the two gate functions agree on
    # a goal dict that is missing these fields.
    if int(goal.get("continuation_count", 0)) >= int(goal.get("max_continuations", DEFAULT_MAX_GOAL_CONTINUATIONS)):
        return "max_continuations_reached"
    if no_progress_count >= int(goal.get("max_no_progress_continuations", DEFAULT_MAX_NO_PROGRESS_CONTINUATIONS)):
        return "no_progress_detected"
    return None


async def _persist_goal_evaluation(
    *,
    bridge: StreamBridge,
    checkpointer: Any,
    thread_id: str,
    run_id: str,
    goal: GoalState,
    evaluation: GoalEvaluation,
    no_progress_count: int,
    continuation_count: int | None = None,
    stand_down_reason: str | None = None,
    evidence_signature: str = "",
    operation_progress: dict[str, Any] | None = None,
    accessor: CheckpointStateAccessor | None = None,
    abort_event: asyncio.Event | None = None,
) -> GoalState | None:
    try:
        async with goal_thread_lock(thread_id):
            checkpoint_tuple = await _call_checkpointer_method(
                checkpointer,
                "aget_tuple",
                "get_tuple",
                {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}},
            )
            if checkpoint_tuple is None:
                return None
            current_goal = _read_checkpoint_goal(checkpoint_tuple)
            if current_goal is None or not _goal_instance_matches(goal, current_goal):
                return None
            # Defensive: compute continuation_count from the fresh current_goal
            # inside the lock.  The caller computed it from a possibly-stale goal
            # snapshot; a racing continuation may have already bumped the count.
            if continuation_count is not None:
                current_count = int(current_goal.get("continuation_count", 0))
                continuation_count = max(continuation_count, current_count + 1)
            expected_checkpoint_id = _checkpoint_id(checkpoint_tuple)
            updated_goal = attach_goal_evaluation(
                current_goal,
                evaluation,
                run_id=run_id,
                continuation_count=continuation_count,
                no_progress_count=no_progress_count,
                stand_down_reason=stand_down_reason,
                evidence_signature=evidence_signature,
                operation_progress=operation_progress,
            )
            await write_thread_goal(
                checkpointer,
                thread_id,
                updated_goal,
                as_node="goal_evaluator",
                expected_checkpoint_id=expected_checkpoint_id,
            )
            values = await _goal_checkpoint_values(accessor, thread_id)
        # Losing the run's lease also stops this worker. The read can outlive it.
        if values is not None and not (abort_event is not None and abort_event.is_set()):
            await bridge.publish(run_id, "values", serialize_for_stream(values, mode="values"))
        return updated_goal
    except GoalWriteConflict:
        return None
    except Exception:
        logger.warning("Could not persist goal evaluation for thread %s", thread_id, exc_info=True)
        return None


async def _reread_goal_and_checkpoint(checkpointer: Any, thread_id: str) -> tuple[GoalState | None, Any]:
    """Re-read the goal and latest checkpoint together for a concurrency re-check."""
    goal = await read_thread_goal(checkpointer, thread_id)
    checkpoint_tuple = await _call_checkpointer_method(
        checkpointer,
        "aget_tuple",
        "get_tuple",
        {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}},
    )
    return goal, checkpoint_tuple


async def _prepare_goal_continuation_input(
    *,
    bridge: StreamBridge,
    accessor: CheckpointStateAccessor,
    checkpointer: Any,
    thread_id: str,
    run_id: str,
    model_name: str | None,
    app_config: AppConfig | None,
    evaluator_model_factory: Any | None = None,
    abort_event: asyncio.Event | None = None,
    user_id: str | None = None,
    deerflow_trace_id: str | None = None,
    task_store: Any | None = None,
    extensions: Any | None = None,
    run_stop_reason: str | None = None,
    interaction_policy: RunInteractionPolicy | None = None,
    expected_goal: GoalState | None = None,
    verdict_callback: Callable[[GoalState, GoalEvaluation, str | None], None] | None = None,
    usage_callback: Callable[[list[dict[str, int | str | None]]], None] | None = None,
) -> dict[str, Any] | _GoalCompletionCandidate | None:
    """Return a continuation input or a completion candidate for finalization.

    NOTE: The re-reads below catch a racing user message or ``/goal clear``
    before we queue a continuation. Goal writes then serialize per thread and
    pass the checkpoint id they read from, so stale evaluator writes stand down
    instead of clobbering a newer goal change.
    """
    if checkpointer is None:
        return None
    if abort_event is not None and abort_event.is_set():
        return None

    try:
        goal = await read_thread_goal(checkpointer, thread_id)
    except Exception:
        logger.warning("Could not read goal for thread %s after run %s", thread_id, run_id, exc_info=True)
        return None
    if not goal or goal.get("status") != "active":
        return None
    if expected_goal is not None and not _goal_instance_matches(expected_goal, goal):
        return None

    async def _persist(
        goal: GoalState,
        evaluation: GoalEvaluation,
        no_progress_count: int,
        *,
        stand_down_reason: str | None = None,
        continuation_count: int | None = None,
    ) -> GoalState | None:
        """Record the evaluation against the still-current goal instance."""
        updated = await _persist_goal_evaluation(
            bridge=bridge,
            checkpointer=checkpointer,
            thread_id=thread_id,
            run_id=run_id,
            goal=goal,
            evaluation=evaluation,
            no_progress_count=no_progress_count,
            continuation_count=continuation_count,
            stand_down_reason=stand_down_reason,
            evidence_signature=evidence_signature,
            operation_progress=operation_progress,
            accessor=accessor,
            abort_event=abort_event,
        )
        if updated is not None and verdict_callback is not None:
            verdict_callback(updated, evaluation, stand_down_reason)
        return updated

    try:
        checkpoint_tuple = await _call_checkpointer_method(
            checkpointer,
            "aget_tuple",
            "get_tuple",
            {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}},
        )
        if checkpoint_tuple is None:
            return None
        checkpoint_id_before = _checkpoint_id(checkpoint_tuple)
        messages = await _materialized_checkpoint_messages(accessor, thread_id)
        conversation_signature_before = visible_conversation_signature(messages)
        evidence_signature = latest_visible_assistant_signature(messages)
        operation_progress = observe_goal_operations(goal, messages)

        if run_stop_reason == MODEL_STREAM_INTERRUPTED_STOP_REASON:
            # Even a plausible partial answer cannot prove that the dropped
            # actions ran. Do not let a critic approve or retry the work.
            evaluation = GoalEvaluation(
                satisfied=False,
                blocker="run_failed",
                reason="The model's reply was interrupted before its tool calls could run.",
                evidence_summary="",
            )
            no_progress_count = compute_no_progress_count(goal, evaluation, evidence_signature=evidence_signature, operation_progress=operation_progress)
            await _persist(goal, evaluation, no_progress_count, stand_down_reason=run_stop_reason)
            return None

        if run_stop_reason in _GOAL_RUN_ERROR_STOP_REASONS:
            # Checked first: otherwise the stop would read as a missing receipt
            # or cost an evaluator call, depending on the last message's text.
            # Keep it ahead of the evaluator section: the step-limit caller in
            # run_agent passes no evaluator_model_factory or usage_callback.
            evaluation = GoalEvaluation(
                satisfied=False,
                blocker="run_failed",
                reason="The run reached its step limit before finishing.",
                evidence_summary="",
            )
            no_progress_count = compute_no_progress_count(goal, evaluation, evidence_signature=evidence_signature, operation_progress=operation_progress)
            await _persist(goal, evaluation, no_progress_count, stand_down_reason=run_stop_reason)
            return None

        from deerflow.agent_instances.chat_tools import successful_assignment_proposal

        proposal_waiting = _checkpoint_id(checkpoint_tuple) is not None and not getattr(checkpoint_tuple, "pending_writes", None) and successful_assignment_proposal(messages) is not None
        if _ends_on_human_input_request(messages) or proposal_waiting:
            # The agent asked the user something. Continuing would tell it to keep
            # going while the question is still open on screen.
            if proposal_waiting:
                evaluation = GoalEvaluation(
                    satisfied=False,
                    blocker="needs_user_input",
                    reason="The turn ended on an assignment proposal awaiting the user's choice.",
                    evidence_summary="",
                )
            else:
                evaluation = GoalEvaluation(
                    satisfied=False,
                    blocker="needs_user_input",
                    reason="The turn ended on a question to the user that has not been answered.",
                    evidence_summary="",
                )
            no_progress_count = compute_no_progress_count(goal, evaluation, evidence_signature=evidence_signature, operation_progress=operation_progress)
            await _persist(goal, evaluation, no_progress_count, stand_down_reason=_stand_down_reason(goal, evaluation, no_progress_count))
            return None

        if not _has_durable_goal_turn_receipt(checkpoint_tuple, messages):
            evaluation = GoalEvaluation(
                satisfied=False,
                blocker="run_failed",
                reason="No durable assistant end-of-turn receipt was available.",
                evidence_summary="",
            )
            no_progress_count = compute_no_progress_count(goal, evaluation, evidence_signature=evidence_signature, operation_progress=operation_progress)
            await _persist(goal, evaluation, no_progress_count, stand_down_reason="no_durable_end_of_turn")
            return None

        if abort_event is not None and abort_event.is_set():
            return None
    except Exception:
        logger.warning("Could not prepare goal evaluation for thread %s after run %s", thread_id, run_id, exc_info=True)
        return None

    try:
        # The factory builds the evaluator on first use, which can read local
        # credentials; keep that off the event loop (see utils/AGENTS.md).
        evaluator_model = await run_assembly(evaluator_model_factory) if evaluator_model_factory is not None else None
        for attempt in range(2):
            try:
                evaluation = await evaluate_goal_completion(
                    goal,
                    messages,
                    model=evaluator_model,
                    model_name=model_name,
                    app_config=app_config,
                    thread_id=thread_id,
                    user_id=user_id,
                    deerflow_trace_id=deerflow_trace_id,
                    task_store=task_store,
                    extensions=extensions,
                    interaction_policy=interaction_policy,
                    usage_callback=usage_callback,
                )
                break
            except GoalEvaluationFormatError:
                if attempt:
                    raise
                if abort_event is not None and abort_event.is_set():
                    return None
                current_goal, current_checkpoint = await _reread_goal_and_checkpoint(checkpointer, thread_id)
                if not _goal_instance_matches(goal, current_goal) or current_checkpoint is None:
                    return None
                if _checkpoint_id(current_checkpoint) != checkpoint_id_before or visible_conversation_signature(await _materialized_checkpoint_messages(accessor, thread_id)) != conversation_signature_before:
                    return None
                if abort_event is not None and abort_event.is_set():
                    return None
                logger.info("Retrying one malformed goal evaluation for thread %s after run %s", thread_id, run_id)
    except Exception as exc:
        from deerflow.models.call_failures import log_failed_call

        # A provider's error is logged by its status and code alone: its text can quote the call's key.
        log_failed_call(logger, logging.WARNING, "Goal evaluator failed for thread %s after run %s", exc, thread_id, run_id)
        if abort_event is not None and abort_event.is_set():
            return None
        # Record the failure like the other stand-downs; otherwise the goal keeps the
        # previous run's verdict, or none. Only the exception type is stored: a provider's
        # error message can carry request details.
        evaluation = GoalEvaluation(
            satisfied=False,
            blocker="run_failed",
            reason=f"The goal evaluator did not return a verdict ({type(exc).__name__}).",
            evidence_summary="",
        )
        no_progress_count = compute_no_progress_count(goal, evaluation, evidence_signature=evidence_signature, operation_progress=operation_progress)
        await _persist(goal, evaluation, no_progress_count, stand_down_reason="evaluator_failed")
        return None
    if abort_event is not None and abort_event.is_set():
        return None

    no_progress_count = compute_no_progress_count(goal, evaluation, evidence_signature=evidence_signature, operation_progress=operation_progress)

    # Re-check that neither the goal nor the visible conversation changed while the
    # evaluator ran — a user message or /goal clear racing the evaluation must win.
    try:
        current_goal, current_checkpoint_tuple = await _reread_goal_and_checkpoint(checkpointer, thread_id)
    except Exception:
        logger.warning("Could not re-check goal state for thread %s after evaluation", thread_id, exc_info=True)
        return None

    if not _goal_instance_matches(goal, current_goal) or current_checkpoint_tuple is None:
        return None

    checkpoint_changed = _checkpoint_id(current_checkpoint_tuple) != checkpoint_id_before
    messages_changed = visible_conversation_signature(await _materialized_checkpoint_messages(accessor, thread_id)) != conversation_signature_before
    if checkpoint_changed or messages_changed:
        await _persist(current_goal, evaluation, no_progress_count, stand_down_reason="thread_changed_after_evaluation")
        return None

    if evaluation["satisfied"]:
        if verdict_callback is not None:
            verdict_callback(current_goal, evaluation, None)
        return _GoalCompletionCandidate(copy.deepcopy(current_goal), conversation_signature_before, evaluation)

    stand_down_reason = _stand_down_reason(goal, evaluation, no_progress_count)
    if stand_down_reason is None and run_stop_reason in _GOAL_RUN_HARD_STOP_REASONS:
        # Both guards keep their safety state across hidden turns in this run.
        # Respect the hard stop instead of re-entering the same run budget.
        stand_down_reason = run_stop_reason
    if stand_down_reason is not None or not should_continue_goal(goal, evaluation, no_progress_count=no_progress_count):
        await _persist(goal, evaluation, no_progress_count, stand_down_reason=stand_down_reason)
        return None

    # Built before the continuation is counted: the message is redacted under the run's
    # pii_redaction, and a redaction error fails the check as an evaluator redaction error
    # does, so the raw objective and reason are never sent and the budget is not spent.
    try:
        continuation_message = make_goal_continuation_message(goal, evaluation, pii_redaction=getattr(app_config, "pii_redaction", None))
    except Exception as exc:
        logger.warning("Could not redact the goal continuation for thread %s after run %s", thread_id, run_id, exc_info=True)
        # Only the exception type is stored: the error message could quote the text.
        evaluation = GoalEvaluation(
            satisfied=False,
            blocker="run_failed",
            reason=f"The goal continuation could not be redacted ({type(exc).__name__}).",
            evidence_summary="",
        )
        await _persist(goal, evaluation, compute_no_progress_count(goal, evaluation, evidence_signature=evidence_signature, operation_progress=operation_progress), stand_down_reason="evaluator_failed")
        return None

    next_count = int(goal.get("continuation_count", 0)) + 1
    updated_goal = await _persist(goal, evaluation, no_progress_count, continuation_count=next_count)
    if updated_goal is None:
        return None

    # Final guard: the persist above bumped the checkpoint id, so only the visible
    # conversation signature is meaningful for detecting a racing user turn here.
    try:
        latest_goal, latest_checkpoint_tuple = await _reread_goal_and_checkpoint(checkpointer, thread_id)
    except Exception:
        logger.warning("Could not verify queued goal continuation for thread %s", thread_id, exc_info=True)
        return None
    if not _goal_instance_matches(updated_goal, latest_goal) or latest_checkpoint_tuple is None:
        return None
    if visible_conversation_signature(await _materialized_checkpoint_messages(accessor, thread_id)) != conversation_signature_before:
        # Do not pass continuation_count here: the persist above already
        # committed it (as next_count). Re-passing next_count would make
        # _persist_goal_evaluation's race guard (#4088) see that same write as
        # a "current_count" bump and add another +1 on top of it, silently
        # double-counting this single continuation attempt against the
        # continuation budget even though it is being stood down, not
        # delivered. Omitting it leaves the already-committed count untouched,
        # matching every other stand-down call site in this function.
        await _persist(
            latest_goal,
            evaluation,
            no_progress_count,
            stand_down_reason="thread_changed_before_continuation",
        )
        return None

    logger.info(
        "Run %s continuing thread %s for active goal (%d/%d)",
        run_id,
        thread_id,
        updated_goal.get("continuation_count", next_count),
        updated_goal.get("max_continuations", 0),
    )
    return {"messages": [continuation_message]}


def _is_edit_replay_run(record: RunRecord) -> bool:
    metadata = record.metadata or {}
    return metadata.get("replay_kind") == "edit"


async def _ensure_finalizing_before_edit_failure(run_manager: RunManager, record: RunRecord) -> None:
    if _is_edit_replay_run(record) and not record.finalizing:
        await run_manager.set_finalizing(record.run_id, True)


async def _publish_restored_checkpoint_values(
    *,
    bridge: StreamBridge,
    run_id: str,
    accessor: CheckpointStateAccessor | None,
    thread_id: str,
) -> None:
    if accessor is None:
        return
    snapshot = await accessor.aget({"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})
    values = getattr(snapshot, "values", None)
    if isinstance(values, dict):
        await bridge.publish(run_id, "values", serialize_for_stream(values, mode="values"))


@dataclass(frozen=True)
class RollbackPoint:
    """Materialized pre-run state used to restore the thread after cancellation.

    Raw checkpoint blobs cannot reconstruct Delta-channel messages (their
    checkpoints omit the materialized value), so rollback preserves those
    messages plus delta mode's materialized non-message state in addition to
    the raw pending writes.
    """

    config: dict[str, Any]
    state_values: dict[str, Any]
    messages: tuple[Any, ...]
    metadata: dict[str, Any]
    pending_writes: tuple[tuple[str, str, Any], ...]
    result_sources: dict | None = None
    summary: str | None = None


async def _capture_rollback_point(
    accessor: CheckpointStateAccessor,
    checkpointer: Any,
    read_config: dict[str, Any],
) -> RollbackPoint | None:
    """Materialize the pre-run checkpoint state and its raw pending writes.

    Returns ``None`` when the thread has no checkpoint yet; the caller keeps
    the existing delete/reset rollback contract for that case.
    """
    snapshot = await accessor.aget(read_config)
    snapshot_config = getattr(snapshot, "config", None) or {}
    configurable = snapshot_config.get("configurable") or {}
    if not configurable.get("checkpoint_id"):
        return None
    checkpoint_tuple = await _call_checkpointer_method(checkpointer, "aget_tuple", "get_tuple", snapshot_config)
    raw_values = getattr(snapshot, "values", None) or {}
    messages = raw_values.get("messages") if isinstance(raw_values, dict) else None
    state_values = copy.deepcopy({key: value for key, value in raw_values.items() if key != "messages"}) if accessor.mode == "delta" and isinstance(raw_values, dict) else {}
    return RollbackPoint(
        config={
            "configurable": {
                "thread_id": configurable.get("thread_id"),
                "checkpoint_ns": configurable.get("checkpoint_ns") or "",
                "checkpoint_id": configurable.get("checkpoint_id"),
            }
        },
        state_values=state_values,
        messages=tuple(messages or ()),
        metadata=dict(getattr(snapshot, "metadata", None) or {}),
        pending_writes=tuple(getattr(checkpoint_tuple, "pending_writes", ()) or ()),
        result_sources=result_history.evidence(checkpoint_tuple),
        summary=raw_values.get("summary_text") if isinstance(raw_values, dict) else None,
    )


def _complete_state_replacement_values(
    *,
    mutation_graph: Any,
    selected_values: dict[str, Any],
    current_values: dict[str, Any],
    run_id: str,
    operation: str,
) -> dict[str, Any]:
    """Build a whole-state replacement through the graph's effective schema."""
    writable_fields = graph_writable_channels(mutation_graph)
    reducer_fields = graph_reducer_channels(mutation_graph)
    if writable_fields is None or reducer_fields is None:
        raise RuntimeError(f"Run {run_id} could not inspect the state schema for {operation}")

    replacement_values: dict[str, Any] = {}
    for field_name in writable_fields:
        if field_name in selected_values:
            replacement = copy.deepcopy(selected_values[field_name])
        elif field_name in current_values:
            # LangGraph has no public "unset channel" update. A fresh channel
            # exposes its schema default when one exists (for example [] / {});
            # optional and otherwise-unconstructible channels reset to None.
            channel = mutation_graph.channels.get(field_name)
            replacement = copy.deepcopy(channel.get()) if channel is not None and channel.is_available() else None
        else:
            continue
        replacement_values[field_name] = Overwrite(replacement) if field_name in reducer_fields else replacement
    return replacement_values


def _is_resume_command_input(graph_input: Any) -> bool:
    """Identify requests that need to preserve interrupted execution position."""
    return isinstance(graph_input, Command) and graph_input.resume is not None


class CheckpointResumeRejected(RuntimeError):
    """Checkpoint preparation was rejected before any state write."""


async def _linearize_delta_checkpoint_resume(
    *,
    accessor: CheckpointStateAccessor,
    checkpointer: Any,
    config: dict[str, Any],
    thread_id: str,
    run_id: str,
    resume_command: bool = False,
) -> list[Any] | None:
    """Replace a delta-mode checkpoint fork with an equivalent linear write.

    Resuming from an older checkpoint forks the lineage, and in ``delta`` mode
    the fork's state cannot be materialized correctly: the delta history walk
    collects **every** ``pending_writes`` entry stored on each on-path
    ancestor, but a shared parent also carries the writes of the sibling child
    that was abandoned. Those writes are replayed into the fork, so the run
    starts from a message list that still contains the answer it was supposed
    to replace — regenerating in a branched thread surfaced this as the old
    assistant message reappearing beside the new one after a reload (#4458).
    Reproduced on postgres, sqlite, and the in-memory saver; ``full`` mode is
    unaffected because its checkpoints carry complete ``channel_values`` and
    need no replay.

    The upstream contract (`BaseCheckpointSaver.get_delta_channel_history` and
    the savers overriding it) is where write-to-child ownership belongs, so
    this does not reimplement it. Instead the fork is expressed as what it
    means: materialize the requested checkpoint's state and write it with
    replace semantics on the **current head**, which has no other children,
    then run linearly. Every materialized channel is restored; channels that
    exist only on the newer head are reset to their schema default (or
    ``None`` when the channel has no constructible default). The abandoned
    turn stays in checkpoint history as the rewritten head's ancestry.

    The owner's current goal and continuation budget survive replay; the old
    achievement record cannot certify the new answer. Full mode applies that
    policy through the run input after scheduled-goal preflight instead.

    Returns the materialized messages when the resume was linearized, or
    ``None`` when there was nothing to do (full mode, no checkpoint selector,
    a non-root namespace, or a selector that already names the head). Failures
    propagate: silently falling back to the fork would persist the corrupted
    history this exists to prevent. The worker call site holds
    ``_checkpoint_thread_lock`` across rollback capture and this rewrite; do
    not reacquire that non-reentrant lock inside this helper.
    """
    if checkpointer is None or accessor.mode != "delta":
        return None
    configurable = config.get("configurable")
    if not isinstance(configurable, dict):
        return None
    checkpoint_id = configurable.get("checkpoint_id")
    if not isinstance(checkpoint_id, str) or not checkpoint_id:
        return None
    if configurable.get("checkpoint_ns"):
        # Subgraph namespaces have their own lineage; the Gateway only selects
        # root checkpoints, so leave anything else untouched.
        return None

    head_config: dict[str, Any] = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
    head = await accessor.aget(head_config)
    if _checkpoint_id(head) == checkpoint_id:
        # Selecting the head is already linear — no sibling can exist yet.
        return None

    source_config: dict[str, Any] = {"configurable": {"thread_id": thread_id, "checkpoint_ns": "", "checkpoint_id": checkpoint_id}}
    snapshot = await accessor.aget(source_config)
    values = getattr(snapshot, "values", None) or {}
    messages = values.get("messages") if isinstance(values, dict) else None
    if not isinstance(messages, list):
        raise RuntimeError(f"Run {run_id} could not materialize resume checkpoint {checkpoint_id}")
    # Pending Sends cannot survive the state-only rewrite for any input shape.
    # Resume commands also need branch-triggered execution positions preserved;
    # fresh input may regenerate those nodes. Check both the selected state and
    # the head that would be overwritten. The synthetic input entry is not work.
    for location, checkpoint_config, inspected_snapshot in (("selected", source_config, snapshot), ("head", head.config, head)):
        inspected_id = checkpoint_config["configurable"]["checkpoint_id"]
        checkpoint_tuple = await accessor.aget_tuple(checkpoint_config)
        if checkpoint_tuple is None:
            raise CheckpointResumeRejected(f"Run {run_id} could not inspect pending execution for {location} checkpoint {inspected_id} while resuming checkpoint {checkpoint_id}")
        if location == "selected":
            selected_sources = result_history.evidence(checkpoint_tuple)
        pending_nodes = tuple(sorted(node for node in (getattr(inspected_snapshot, "next", None) or ()) if node != "__start__")) if resume_command else ()
        if (checkpoint_tuple.checkpoint.get("channel_values") or {}).get("__pregel_tasks") or pending_nodes:
            pending_detail = f" for {pending_nodes}" if pending_nodes else ""
            raise CheckpointResumeRejected(
                f"Run {run_id} cannot resume an older delta checkpoint {checkpoint_id}: the {location} checkpoint {inspected_id} has pending execution{pending_detail}. "
                "Resume pending work from the latest checkpoint; to regenerate completed work, submit new input from the latest checkpoint."
            )
    head_config["metadata"] = checkpoint_agent_binding_metadata(getattr(snapshot, "metadata", None))

    # Write through the thread's effective schema so every application and
    # middleware channel can be restored. Reducer channels need Overwrite to
    # replace their already-aggregated value instead of merging it again.
    mutation_graph = build_state_mutation_graph("checkpoint_resume", accessor.mode, graph_state_schema(getattr(accessor, "graph", None)))
    selected_values = dict(values)
    head_values = getattr(head, "values", None) or {}
    head_values = dict(head_values) if isinstance(head_values, dict) else {}
    selected_values["goal"] = head_values.get("goal")
    selected_values["goal_outcome"] = None
    replacement_values = _complete_state_replacement_values(
        mutation_graph=mutation_graph,
        selected_values=selected_values,
        current_values=head_values,
        run_id=run_id,
        operation="checkpoint resume",
    )

    mutation_accessor = CheckpointStateAccessor.bind(mutation_graph, checkpointer, mode=accessor.mode)
    with result_history.carry(thread_id, selected_sources):
        await mutation_accessor.aupdate(head_config, replacement_values, as_node="checkpoint_resume")
    configurable.pop("checkpoint_id", None)
    configurable.pop("checkpoint_map", None)
    logger.info("Run %s linearized a delta-mode resume of checkpoint %s onto thread %s", run_id, checkpoint_id, thread_id)
    return list(messages)


async def _rollback_to_pre_run_checkpoint(
    *,
    accessor: CheckpointStateAccessor | None,
    checkpointer: Any,
    thread_id: str,
    run_id: str,
    rollback_point: RollbackPoint | None,
    snapshot_capture_failed: bool,
    record: RunRecord | None = None,
) -> bool:
    """Restore the complete pre-run state and report whether it completed.

    Full mode forks the captured pre-run checkpoint and overwrites messages;
    all other channels inherit from that parent. Delta mode cannot safely fork
    once the cancelled path has attached writes to the same parent, so it
    replaces every captured channel on the current head instead. Both writes
    use a state-only mutation graph whose synthetic ``rollback_restore`` node
    finishes immediately and schedules no agent work.
    """
    if checkpointer is None:
        logger.info("Run %s rollback requested but no checkpointer is configured", run_id)
        return False

    if snapshot_capture_failed:
        logger.warning("Run %s rollback skipped: pre-run checkpoint capture failed", run_id)
        return False

    if rollback_point is None:
        await _call_checkpointer_method(checkpointer, "adelete_thread", "delete_thread", thread_id)
        logger.info("Run %s rollback reset thread %s to empty state", run_id, thread_id)
        return True

    configurable = rollback_point.config.get("configurable", {})
    if not configurable.get("checkpoint_id"):
        logger.warning("Run %s rollback skipped: pre-run checkpoint has no checkpoint id", run_id)
        return False

    if accessor is None:
        # Unreachable in practice: a rollback point can only be captured
        # through the bound accessor. Stay fail-closed.
        logger.warning("Run %s rollback skipped: agent accessor unavailable", run_id)
        return False

    # Compile with the thread's effective schema so middleware-contributed
    # channels survive (the base ThreadState fallback would silently drop
    # them).
    mutation_graph = build_state_mutation_graph("rollback_restore", accessor.mode, graph_state_schema(getattr(accessor, "graph", None)))
    mutation_accessor = CheckpointStateAccessor.bind(mutation_graph, checkpointer, mode=accessor.mode)
    if accessor.mode == "delta":
        # A delta rollback fork has the same write-ownership problem as a
        # checkpoint resume: the captured parent now carries writes from the
        # cancelled sibling. Restore linearly on the current head instead.
        restore_config: dict[str, Any] = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
        current = await accessor.aget(restore_config)
        raw_current_values = getattr(current, "values", None) or {}
        current_values = dict(raw_current_values) if isinstance(raw_current_values, dict) else {}
        selected_values = copy.deepcopy(rollback_point.state_values)
        selected_values["messages"] = list(rollback_point.messages)
        replacement_values = _complete_state_replacement_values(
            mutation_graph=mutation_graph,
            selected_values=selected_values,
            current_values=current_values,
            run_id=run_id,
            operation="rollback",
        )
    else:
        restore_config = {
            **rollback_point.config,
            "configurable": dict(rollback_point.config.get("configurable", {})),
        }
        replacement_values = {"messages": Overwrite(list(rollback_point.messages))}

    restore_config["metadata"] = checkpoint_agent_binding_metadata(rollback_point.metadata)

    with result_history.carry(thread_id, getattr(rollback_point, "result_sources", None)):
        restored_config = await mutation_accessor.aupdate(
            restore_config,
            replacement_values,
            as_node="rollback_restore",
        )
    if not isinstance(restored_config, dict):
        raise RuntimeError(f"Run {run_id} rollback restore returned invalid config: expected dict")
    restored_configurable = restored_config.get("configurable", {})
    if not isinstance(restored_configurable, dict):
        raise RuntimeError(f"Run {run_id} rollback restore returned invalid config payload")
    restored_checkpoint_id = restored_configurable.get("checkpoint_id")
    if not restored_checkpoint_id:
        raise RuntimeError(f"Run {run_id} rollback restore did not return checkpoint_id")

    writes_by_task: dict[str, list[tuple[str, Any]]] = {}
    for item in rollback_point.pending_writes:
        if not isinstance(item, (tuple, list)) or len(item) != 3:
            raise RuntimeError(f"Run {run_id} rollback failed: pending_write is not a 3-tuple: {item!r}")
        task_id, channel, value = item
        if not isinstance(channel, str):
            raise RuntimeError(f"Run {run_id} rollback failed: pending_write has non-string channel: task_id={task_id!r}, channel={channel!r}")
        writes_by_task.setdefault(str(task_id), []).append((channel, value))

    for task_id, writes in writes_by_task.items():
        await _call_checkpointer_method(
            checkpointer,
            "aput_writes",
            "put_writes",
            restored_config,
            writes,
            task_id=task_id,
        )
    # The replacement has a new id. Only attribute it once all pending writes are back.
    if record is not None and not record.ownership_lost:
        record.final_checkpoint_id = root_checkpoint_id(restored_config, thread_id)
    return True


def _new_checkpoint_marker() -> dict[str, str]:
    marker = empty_checkpoint()
    return {"id": marker["id"], "ts": marker["ts"]}


def _bump_channel_version(checkpointer: Any, current_version: Any) -> Any:
    """Return a strictly-different next version for a checkpoint channel.

    DB-backed LangGraph savers (PostgresSaver / v4 SqliteSaver blob layout)
    persist channel blobs keyed by ``channel_versions[<channel>]``, so the
    new value MUST differ from the prior value. We delegate to the
    checkpointer's ``get_next_version`` when available — that is the canonical
    versioning scheme each saver picks (int, monotonic float, or
    UUID-shaped string). When the checkpointer doesn't expose it (or it
    returns ``None``/an unchanged value), fall back to a defensive bump that
    still guarantees inequality.
    """
    get_next_version = getattr(checkpointer, "get_next_version", None)
    if callable(get_next_version):
        try:
            next_version = get_next_version(current_version, None)
        except Exception:
            next_version = None
        if next_version is not None and next_version != current_version:
            return next_version
        # fall through to defensive bump

    if isinstance(current_version, bool):
        # ``bool`` is a subclass of ``int``; treat True/False as 1/0 instead of
        # adding to the boolean itself, which would produce an int anyway but
        # via a path that surprises readers.
        return int(current_version) + 1
    if isinstance(current_version, int):
        return current_version + 1
    if isinstance(current_version, float):
        # Match LangGraph's default float versioning (monotonic increment).
        return current_version + 1.0
    if isinstance(current_version, str):
        try:
            return str(int(current_version) + 1)
        except ValueError:
            return f"{current_version}.1"
    return 1


def _checkpoint_identity(ckpt_tuple: Any | None, checkpoint: dict[str, Any]) -> str | None:
    tuple_config = getattr(ckpt_tuple, "config", {}) or {}
    tuple_configurable = tuple_config.get("configurable", {}) if isinstance(tuple_config, dict) else {}
    if isinstance(tuple_configurable, dict):
        checkpoint_id = tuple_configurable.get("checkpoint_id")
        if isinstance(checkpoint_id, str) and checkpoint_id:
            return checkpoint_id
    checkpoint_id = checkpoint.get("id")
    return checkpoint_id if isinstance(checkpoint_id, str) and checkpoint_id else None


def _checkpoint_namespace(ckpt_tuple: Any | None) -> str:
    tuple_config = getattr(ckpt_tuple, "config", {}) or {}
    tuple_configurable = tuple_config.get("configurable", {}) if isinstance(tuple_config, dict) else {}
    checkpoint_ns = tuple_configurable.get("checkpoint_ns", "") if isinstance(tuple_configurable, dict) else ""
    return checkpoint_ns if isinstance(checkpoint_ns, str) else ""


def _graph_input_messages(graph_input: Any | None) -> list[Any]:
    if not isinstance(graph_input, dict):
        return []
    messages = graph_input.get("messages")
    if isinstance(messages, list):
        return messages
    if isinstance(messages, tuple):
        return list(messages)
    return []


def _title_generation_state(channel_values: dict[str, Any], graph_input: Any | None) -> dict[str, Any]:
    state = dict(channel_values)
    messages = state.get("messages")
    if not messages:
        fallback_messages = _graph_input_messages(graph_input)
        if fallback_messages:
            state["messages"] = fallback_messages
    return state


def valid_duration_entry(run_id: Any, duration_seconds: Any) -> bool:
    """Check that (run_id, duration_seconds) is a well-formed duration entry."""
    return isinstance(run_id, str) and bool(run_id) and isinstance(duration_seconds, int) and not isinstance(duration_seconds, bool)


RUN_MESSAGE_IDS_METADATA_KEY = "run_message_ids"


def valid_run_message_id_entry(message_id: Any, run_id: Any) -> bool:
    """Check that a persisted legacy message-to-run attribution is well formed."""
    return isinstance(message_id, str) and bool(message_id) and isinstance(run_id, str) and bool(run_id)


async def persist_run_history_metadata(
    *,
    checkpointer: Any,
    thread_id: str,
    durations: dict[str, int] | None = None,
    message_run_ids: dict[str, str] | None = None,
) -> bool:
    """Merge validated run history indexes into a metadata-only checkpoint.

    Durations accumulate so the history fast path can serve every known turn
    from the latest checkpoint. Legacy AI-message attributions are persisted
    alongside them for every audited AI ID, including boundary fallbacks whose
    event lookup was exhaustively empty. The full mapping is deliberate: it is
    both the exact-attribution cache and the negative-result coverage proof.
    While the materialized message set at the head remains unchanged, later
    reads query only uncached IDs. This metadata-only merge retains existing
    entries, so compaction timing or historical migration may leave stale IDs;
    reads ignore them because they only consult IDs in the materialized history.
    """
    duration_updates = {run_id: max(0, duration_seconds) for run_id, duration_seconds in (durations or {}).items() if valid_duration_entry(run_id, duration_seconds)}
    message_run_id_updates = {message_id: run_id for message_id, run_id in (message_run_ids or {}).items() if valid_run_message_id_entry(message_id, run_id)}
    if not duration_updates and not message_run_id_updates:
        return False

    ckpt_config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
    async with _checkpoint_thread_lock(thread_id):
        for _attempt in range(3):
            ckpt_tuple = await _call_checkpointer_method(checkpointer, "aget_tuple", "get_tuple", ckpt_config)
            if ckpt_tuple is None:
                return False

            checkpoint = dict(getattr(ckpt_tuple, "checkpoint", {}) or {})
            metadata = dict(getattr(ckpt_tuple, "metadata", {}) or {})
            raw_run_durations = metadata.get("run_durations")
            run_durations = {key: value for key, value in raw_run_durations.items() if valid_duration_entry(key, value)} if isinstance(raw_run_durations, dict) else {}
            raw_message_run_ids = metadata.get(RUN_MESSAGE_IDS_METADATA_KEY)
            run_message_ids = {message_id: run_id for message_id, run_id in raw_message_run_ids.items() if valid_run_message_id_entry(message_id, run_id)} if isinstance(raw_message_run_ids, dict) else {}
            changed_durations = {run_id: duration for run_id, duration in duration_updates.items() if run_durations.get(run_id) != duration}
            changed_message_run_ids = {message_id: run_id for message_id, run_id in message_run_id_updates.items() if run_message_ids.get(message_id) != run_id}
            if not changed_durations and not changed_message_run_ids:
                return False

            run_durations.update(changed_durations)
            run_message_ids.update(changed_message_run_ids)
            parent_checkpoint_id = _checkpoint_identity(ckpt_tuple, checkpoint)
            latest_tuple = await _call_checkpointer_method(checkpointer, "aget_tuple", "get_tuple", ckpt_config)
            latest_checkpoint = dict(getattr(latest_tuple, "checkpoint", {}) or {}) if latest_tuple is not None else {}
            if _checkpoint_identity(latest_tuple, latest_checkpoint) != parent_checkpoint_id:
                continue

            checkpoint.update(_new_checkpoint_marker())
            metadata["source"] = "update"
            prev_step = metadata.get("step")
            metadata["step"] = (prev_step + 1) if isinstance(prev_step, int) else 1
            metadata["run_durations"] = run_durations
            if run_message_ids:
                metadata[RUN_MESSAGE_IDS_METADATA_KEY] = run_message_ids
            else:
                metadata.pop(RUN_MESSAGE_IDS_METADATA_KEY, None)
            metadata["writes"] = {
                "runtime_run_duration": {
                    "run_ids": sorted(changed_durations),
                    "message_ids": sorted(changed_message_run_ids),
                }
            }

            checkpoint_ns = _checkpoint_namespace(ckpt_tuple)
            write_config = {
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": parent_checkpoint_id,
                }
            }
            await _call_checkpointer_method(
                checkpointer,
                "aput",
                "put",
                write_config,
                checkpoint,
                metadata,
                {},
            )
            return True
    return False


async def persist_run_durations(
    *,
    checkpointer: Any,
    thread_id: str,
    durations: dict[str, int],
) -> bool:
    """Merge validated run durations into a metadata-only checkpoint."""
    return await persist_run_history_metadata(
        checkpointer=checkpointer,
        thread_id=thread_id,
        durations=durations,
    )


async def _persist_run_duration(
    *,
    checkpointer: Any,
    thread_id: str,
    run_id: str,
    duration_seconds: int,
) -> None:
    """Persist one completed run duration in the thread checkpoint metadata."""
    await persist_run_durations(
        checkpointer=checkpointer,
        thread_id=thread_id,
        durations={run_id: duration_seconds},
    )


async def _ensure_interrupted_title(*, checkpointer: Any, thread_id: str, app_config: AppConfig | None, graph_input: Any | None = None, accessor: CheckpointStateAccessor | None = None, record: RunRecord | None = None) -> str | None:
    """Persist a local fallback title for interrupted or recursion-capped first turns.

    Returns the title that is now persisted (existing or newly written), or
    ``None`` when no checkpoint is available or no title text can be derived.
    Idempotent: re-invoking against a checkpoint that already carries a title
    short-circuits without writing a new checkpoint.
    """
    from deerflow.agents.middlewares.title_middleware import TitleMiddleware

    middleware = TitleMiddleware(app_config=app_config) if app_config is not None else TitleMiddleware()
    ckpt_config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}

    for _attempt in range(3):
        ckpt_tuple = await _call_checkpointer_method(checkpointer, "aget_tuple", "get_tuple", ckpt_config)
        checkpoint = copy.deepcopy(getattr(ckpt_tuple, "checkpoint", {}) or {}) if ckpt_tuple is not None else empty_checkpoint()
        channel_values = dict(checkpoint.get("channel_values", {}) or {})
        existing_title = channel_values.get("title")
        if existing_title:
            return existing_title

        if ckpt_tuple is not None and accessor is not None and accessor.mode == "delta":
            # Reconstruct messages at this exact checkpoint before checking which turn stopped.
            snapshot = await accessor.aget(ckpt_tuple.config)
            channel_values = snapshot.values
        result = middleware._generate_title_result(_title_generation_state(channel_values, graph_input), allow_partial_exchange=True)
        title = result.get("title") if isinstance(result, dict) else None
        if not title:
            return None

        # ``empty_checkpoint()`` creates a fresh id every time; only real tuples
        # carry an identity stable enough for the stale-snapshot comparison.
        base_identity = _checkpoint_identity(ckpt_tuple, checkpoint) if ckpt_tuple is not None else None
        latest_tuple = await _call_checkpointer_method(checkpointer, "aget_tuple", "get_tuple", ckpt_config)
        latest_checkpoint = copy.deepcopy(getattr(latest_tuple, "checkpoint", {}) or {}) if latest_tuple is not None else empty_checkpoint()
        latest_identity = _checkpoint_identity(latest_tuple, latest_checkpoint) if latest_tuple is not None else None
        if base_identity is None:
            if latest_identity is not None:
                continue
        elif latest_identity != base_identity:
            continue

        checkpoint = latest_checkpoint
        channel_values = dict(checkpoint.get("channel_values", {}) or {})
        existing_title = channel_values.get("title")
        if existing_title:
            return existing_title

        channel_values["title"] = title
        marker = _new_checkpoint_marker()
        checkpoint.update({"id": marker["id"], "ts": marker["ts"], "channel_values": channel_values})

        # Bump ``channel_versions["title"]`` and declare the bump in ``new_versions``
        # so DB-backed savers (SqliteSaver v4 / PostgresSaver) actually persist the
        # new blob — those savers strip inline ``channel_values`` from ``put`` and
        # only write blobs for channels listed in ``new_versions``. The legacy
        # single-table sqlite saver ignores ``new_versions`` and inlines the
        # snapshot, so this path is correct for both layouts. Mirrors
        # ``_rollback_to_pre_run_checkpoint`` in the same file.
        channel_versions = dict(checkpoint.get("channel_versions", {}) or {})
        next_title_version = _bump_channel_version(checkpointer, channel_versions.get("title"))
        channel_versions["title"] = next_title_version
        checkpoint["channel_versions"] = channel_versions

        metadata = dict(getattr(latest_tuple, "metadata", {}) or {})
        metadata["source"] = "update"
        prev_step = metadata.get("step")
        metadata["step"] = (prev_step + 1) if isinstance(prev_step, int) else 1
        metadata["writes"] = {"runtime_interrupt_title": {"title": title}}

        checkpoint_ns = _checkpoint_namespace(latest_tuple)
        # Parent to the checkpoint this write was derived from - a parentless
        # raw write would sever Delta-channel replay ancestry (and truncate
        # full-mode history walks).
        write_config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": checkpoint_ns, "checkpoint_id": latest_identity}}
        await _call_checkpointer_method(
            checkpointer,
            "aput",
            "put",
            write_config,
            checkpoint,
            metadata,
            {"title": next_title_version},
        )
        if record is not None and not record.ownership_lost and record.final_checkpoint_id and latest_tuple is not None and record.final_checkpoint_id == root_checkpoint_id(latest_tuple.config, thread_id):
            record.final_checkpoint_id = marker["id"]
        return title

    return None


def _lg_mode_to_sse_event(mode: str) -> str:
    """Map LangGraph internal stream_mode name to SSE event name.

    LangGraph's ``astream(stream_mode="messages")`` produces message
    tuples.  The SSE protocol calls this ``messages-tuple`` when the
    client explicitly requests it, but the default SSE event name used
    by LangGraph Platform is simply ``"messages"``.
    """
    # All LG modes map 1:1 to SSE event names — "messages" stays "messages"
    return mode


class _ErrorFallbackMessage(str):
    """The run's error text, which is free text, with the typed reason the middleware gave for it."""

    reason: str | None = None
    notice: AIMessage | None = None
    # The model its sentence names, if it names one.
    model: str | None = None


def _error_fallback_message_from_metadata(metadata: dict[str, Any], content: Any, msg_id: str | None = None) -> str:
    detail = metadata.get("error_detail")
    reason = metadata.get("error_reason")
    if isinstance(detail, str) and detail.strip():
        text = detail.strip()
    elif isinstance(reason, str) and reason.strip():
        text = reason.strip()
    elif isinstance(content, str) and content.strip():
        text = content.strip()[:2000]
    else:
        text = "LLM provider failed after retries"
    message = _ErrorFallbackMessage(text)
    message.reason = reason if isinstance(reason, str) else None
    from deerflow.models.call_failures import ERROR_MODEL_KEY

    model = metadata.get(ERROR_MODEL_KEY)
    message.model = model if isinstance(model, str) and model else None
    if msg_id and metadata.get("error_type") == "model_failure":
        from deerflow.models.call_failures import sentence

        fields = {k: metadata[k] for k in (ERROR_MODEL_KEY, "deerflow_error_fallback", "error_reason", "error_type") if k in metadata}
        message.notice = AIMessage(id=msg_id, content=sentence(message.reason, message.model), additional_kwargs=fields)
    return message


def _message_id(obj: Any) -> str | None:
    """Best-effort extraction of a stable message id from a message-like object."""
    msg_id = getattr(obj, "id", None)
    if isinstance(msg_id, str) and msg_id:
        return msg_id
    if isinstance(obj, dict):
        raw = obj.get("id")
        if isinstance(raw, str) and raw:
            return raw
    return None


def _try_extract_from_message(obj: Any, pre_existing_ids: set[str] | None = None) -> str | None:
    """Try to extract fallback marker from a single message object or dict.

    Messages whose id appears in ``pre_existing_ids`` are skipped — those are
    history checkpointed by a *prior* run on this thread and any fallback
    marker on them was already accounted for when that earlier run finished.
    Without this filter, a single past run that ended with a fallback marker
    would mark every subsequent run on the same thread as ``error``, because
    LangGraph replays the full message history through ``stream_mode="values"``.
    """
    if pre_existing_ids:
        msg_id = _message_id(obj)
        if msg_id is not None and msg_id in pre_existing_ids:
            return None

    additional_kwargs = getattr(obj, "additional_kwargs", None)
    if isinstance(additional_kwargs, dict) and additional_kwargs.get("deerflow_error_fallback"):
        return _error_fallback_message_from_metadata(additional_kwargs, getattr(obj, "content", None), _message_id(obj))

    if isinstance(obj, dict):
        nested_kwargs = obj.get("additional_kwargs")
        if isinstance(nested_kwargs, dict) and nested_kwargs.get("deerflow_error_fallback"):
            return _error_fallback_message_from_metadata(nested_kwargs, obj.get("content"), _message_id(obj))
    return None


def _extract_llm_error_fallback_message(value: Any, pre_existing_ids: set[str] | None = None) -> str | None:
    """Find LLM fallback markers in streamed LangGraph chunks.

    Error fallback messages returned by model-call middleware are not guaranteed
    to pass through LLM end callbacks, but they do appear in graph state chunks.

    Messages whose id appears in ``pre_existing_ids`` are ignored — they are
    history from prior runs on the same thread (LangGraph replays the full
    messages channel in ``stream_mode="values"`` chunks), and any error
    fallback in that history was already resolved when its run finished.
    """
    # Fast path: large state chunks produced by stream_mode="values" have a
    # top-level "messages" list. Scanning only that list avoids expensive deep
    # recursion into large state dicts.
    if isinstance(value, dict):
        messages = value.get("messages")
        if isinstance(messages, (list, tuple)):
            for msg in messages:
                result = _try_extract_from_message(msg, pre_existing_ids)
                if result is not None:
                    return result
            # Fallback marker is attached to an AI message in the messages
            # channel; it will never appear elsewhere in a values chunk.
            return None
        # No top-level "messages" — this is likely an "updates" chunk (small
        # dict keyed by node name). Fall through to deep walk, which is cheap
        # for these payloads.

    # Deep walk for updates / messages / tuple / list modes. Payloads are
    # small, so full recursion is acceptable here.
    seen: set[int] = set()

    def walk(obj: Any) -> str | None:
        oid = id(obj)
        if oid in seen:
            return None
        seen.add(oid)

        result = _try_extract_from_message(obj, pre_existing_ids)
        if result is not None:
            return result

        if isinstance(obj, dict):
            for item in obj.values():
                result = walk(item)
                if result is not None:
                    return result
            return None

        if isinstance(obj, (list, tuple, set)):
            for item in obj:
                result = walk(item)
                if result is not None:
                    return result
        return None

    return walk(value)


def _collect_pre_existing_message_ids(values: Any) -> set[str]:
    """Collect stable message IDs from graph-materialized channel values."""
    if not isinstance(values, dict):
        return set()
    messages = values.get("messages")
    if not isinstance(messages, (list, tuple)):
        return set()
    return {message_id for message in messages if (message_id := _message_id(message)) is not None}


def _collect_message_ids_deep(value: Any) -> set[str]:
    """Collect message IDs from values or nested updates frames."""
    ids: set[str] = set()
    seen: set[int] = set()

    def walk(obj: Any) -> None:
        oid = id(obj)
        if oid in seen:
            return
        seen.add(oid)
        if isinstance(obj, dict):
            message_id = _message_id(obj)
            if message_id is not None:
                ids.add(message_id)
            for item in obj.values():
                walk(item)
        elif isinstance(obj, (list, tuple)):
            for item in obj:
                walk(item)
        else:
            message_id = _message_id(obj)
            if message_id is not None:
                ids.add(message_id)

    walk(value)
    return ids


def _unpack_stream_item(
    item: Any,
    lg_modes: list[str],
    stream_subgraphs: bool,
) -> tuple[str | None, Any, tuple[str, ...]]:
    """Unpack a multi-mode or subgraph stream item into (mode, chunk, namespace).

    ``namespace`` is the subgraph namespace tuple LangGraph prefixes onto each
    frame when ``subgraphs=True``; it is empty for root-graph frames. Delegated
    subagent graphs inherit the parent's checkpoint namespace (see
    ``subagents/executor.py``), so their frames arrive here with a non-empty
    namespace and must not be mistaken for root frames.

    Returns ``(None, None, ())`` if the item cannot be parsed.
    """
    if stream_subgraphs:
        if isinstance(item, tuple) and len(item) == 3:
            ns, mode, chunk = item
            namespace = tuple(str(part) for part in ns) if isinstance(ns, (list, tuple)) else (str(ns),)
            return str(mode), chunk, namespace
        if isinstance(item, tuple) and len(item) == 2:
            mode, chunk = item
            return str(mode), chunk, ()
        return None, None, ()

    if isinstance(item, tuple) and len(item) == 2:
        mode, chunk = item
        return str(mode), chunk, ()

    # Fallback: single-element output from first mode
    return lg_modes[0] if lg_modes else None, item, ()


def _compose_sse_event(sse_event: str, namespace: tuple[str, ...]) -> str:
    """Namespace-qualified SSE event name, LangGraph Platform style.

    Root frames keep the bare event name; subgraph frames become
    ``mode|ns1|ns2`` so clients can tell them apart. The LangGraph SDK parses
    exactly this shape (``event.split("|").slice(1)``) and routes
    subagent-namespaced values away from the thread view.
    """
    if not namespace:
        return sse_event
    return "|".join((sse_event, *namespace))


#: Sentinel generation for an identity no lookup has missed at yet. Below every
#: real generation, so it never reads as "already asked at this generation".
_NEVER_LOOKED_UP = -1


def _NO_FEED_WRITES() -> int:  # noqa: N802 — a callable constant, not a class
    """Generation source for a path with no journal: the feed never moves."""
    return 0


class _MessageSeqStamper:
    """Attach each already-persisted message's feed seq to a ``values`` frame.

    A checkpoint carries no seq of its own and loses messages to summarization,
    so a client merging it with the seq-ordered thread feed cannot place a
    surviving old message once the feed's loaded page window no longer reaches
    back to it (#4666). The seq exists in the event store keyed by message
    identity; this carries it to the client and writes nothing back to the
    checkpoint.

    Cost is bounded to frames that introduce identities it has not resolved
    yet: a resolved seq is final (the feed's earliest-seq-wins rule), so it is
    never looked up twice, and in a real run the only frame that pays for a
    query is the one where compaction brings older messages back into view.

    A miss, unlike a hit, is only provisional. A message this run produces
    reaches a frame before ``RunJournal`` flushes it, so it legitimately misses
    and would stay unstamped for the whole run if that answer were kept — the
    long run that then rolls past the history page and compacts is exactly the
    case this stamper exists for. Misses are therefore re-asked, but only once
    the feed has actually gained rows, which *feed_generation* reports; frames
    alone never trigger a retry. A failed lookup is a miss under the same rule,
    so a transient store error costs one generation, not the run.

    An unstamped message needs no seq while it is still streaming: appending it
    at the tail is already its correct position.
    """

    __slots__ = ("_store", "_thread_id", "_user_id", "_seqs", "_missing", "_feed_generation")

    def __init__(self, event_store: Any, thread_id: str, *, feed_generation: Callable[[], int] | None = None) -> None:
        self._store = event_store
        self._thread_id = thread_id
        # Without a generation source (no journal on this path) nothing can
        # report a feed write, so a miss stays cached rather than being re-asked
        # on every frame: a constant reads as "the feed has not moved".
        self._feed_generation = feed_generation if feed_generation is not None else _NO_FEED_WRITES
        # Soft-resolved once at build time, like the worker's write paths: a
        # launch path that never inherits the auth contextvar (e.g. a
        # null-owner scheduled task) writes rows with no user_id, so the
        # lookup filters by the same id the writes stamped — or not at all —
        # instead of the db store's strict AUTO default raising per frame.
        user = get_current_user()
        self._user_id: str | None = str(user.id) if user is not None else None
        self._seqs: dict[str, int] = {}
        # identity -> the feed generation its last lookup missed at.
        self._missing: dict[str, int] = {}

    async def stamp(self, payload: Any) -> Any:
        if self._store is None or not isinstance(payload, Mapping):
            return payload
        messages = payload.get("messages")
        if not isinstance(messages, list) or not messages:
            return payload

        identities = [message_identity(m) if isinstance(m, Mapping) else None for m in messages]
        # Read before the lookup, never after: a write landing mid-query then
        # advances past the generation the miss is recorded under, so the next
        # frame re-asks. The reverse order could bury such a write.
        generation = self._feed_generation()
        unresolved = {i for i in identities if i is not None and i not in self._seqs and self._missing.get(i, _NEVER_LOOKED_UP) != generation}
        if unresolved:
            try:
                found = await self._store.get_message_seqs(self._thread_id, sorted(unresolved), user_id=self._user_id)
            except Exception:
                # Placement is an enhancement: a client without seq falls back
                # to its own ordering rule. Never fail the frame over it.
                logger.warning("Failed to resolve message seqs for thread %s", self._thread_id, exc_info=True)
                found = {}
            self._seqs.update(found)
            self._missing.update(dict.fromkeys(unresolved - found.keys(), generation))

        stamped = [attach_message_seq(message, seq) if identity is not None and (seq := self._seqs.get(identity)) is not None else message for message, identity in zip(messages, identities, strict=True)]
        return {**payload, "messages": stamped}


def _build_seq_stamper(event_store: Any, thread_id: str, journal: Any) -> _MessageSeqStamper:
    """Build the run's stamper, reading feed writes from *journal*.

    The journal owns the writes that turn a lookup miss into a hit, so it is
    also what can tell the stamper that a cached miss is worth re-asking. A run
    without one has no writer to report, and the stamper falls back to keeping
    its misses.
    """
    return _MessageSeqStamper(
        event_store,
        thread_id,
        feed_generation=(lambda: journal.feed_generation) if journal is not None else None,
    )


def _preview_publication_id(record):
    """A server-admitted channel receipt is required for transient previews."""
    proof = record.kwargs.get("channel_execution") if isinstance(record.kwargs, Mapping) else None
    if (
        not isinstance(proof, Mapping)
        or type(proof.get("version")) is not int
        or proof["version"] != 1
        or not run_scope.preview_for(proof, record)
        or not isinstance(record.metadata, Mapping)
        or proof.get("publication_id") != record.metadata.get("channel_turn_id")
    ):
        return None
    identity = proof.get("publication_id")
    return identity if type(identity) is str and len(identity) == 32 and all(character in "0123456789abcdef" for character in identity) else None


def _serialize_preview_chunk(chunk, *, mode, output_capture=None, thinking=None):
    """``thinking`` is a synth run's ``LiveThinking``: a live piece is published without its inline thinking."""
    payload = serialize_for_stream(chunk, mode=mode)
    if mode == "messages":
        cleaned = thinking.clean(payload) if thinking is not None else payload
        # A chat app's service checks each piece against the stamp, so the stamp covers what is sent.
        sent = {"sent": cleaned[0]} if cleaned is not payload else {}
        if thinking is not None and thinking.taken_back(cleaned):
            sent = {"taken_back": True}
        stamp = output_capture.preview_span(chunk, **sent) if output_capture is not None else None
        return attach_preview_span(cleaned, stamp)
    return payload


# DeerFlow's notice that a run moved to another entry of its model's chain. It
# names entries, which may be one model's other keys, and which key replied is
# kept from the person who chose the model: the event never reaches a person's
# stream or replay buffer, a subagent's included, and is never stored.
_WITHHELD_CUSTOM_EVENTS = frozenset({"llm_model_fallback"})


def _withheld(mode: str, chunk: Any) -> bool:
    return mode == "custom" and isinstance(chunk, Mapping) and chunk.get("type") in _WITHHELD_CUSTOM_EVENTS


async def _withdraw_previews(bridge: Any, run_id: str, thinking: Any) -> None:
    """Have chat apps take back what they showed of an answer that turned out to start with thinking."""
    if thinking is not None and (ids := thinking.withdrawals()):
        await bridge.publish(run_id, "custom", {"type": "preview.withdrawn", "withdrawn": ids})


async def _publish_stream_item(
    *,
    bridge: Any,
    run_id: str,
    mode: str,
    chunk: Any,
    namespace: tuple[str, ...],
    file_tool_chunk_batcher: Any,
    subagent_events: Any,
    seq_stamper: Any = None,
    output_capture: Any = None,
    thinking: Any = None,
) -> None:
    """Publish one stream frame, preserving the subgraph namespace.

    A subgraph frame published under a bare event name impersonates the root
    graph: a delegated subagent's ``values`` snapshot then replaces the whole
    thread view in SDK clients and its token chunks flood the parent message
    stream (#4399). Subgraph frames therefore keep their namespace in the event
    name and bypass the root-only consumers (file-tool chunk batcher, subagent
    event persistence — task_* lifecycle events are root frames already).
    """
    if _withheld(mode, chunk):
        return
    sse_event = _compose_sse_event(_lg_mode_to_sse_event(mode), namespace)
    if namespace:
        await bridge.publish(run_id, sse_event, _serialize_preview_chunk(chunk, mode=mode, thinking=thinking))
        return
    if file_tool_chunk_batcher is not None and mode != "messages":
        pending_chunks = file_tool_chunk_batcher.finish() if mode == "values" else file_tool_chunk_batcher.flush()
        for publish_chunk in pending_chunks:
            await bridge.publish(run_id, "messages", _serialize_preview_chunk(publish_chunk, mode="messages", thinking=thinking))
    chunks_to_publish = file_tool_chunk_batcher.push(chunk) if mode == "messages" and file_tool_chunk_batcher is not None else [chunk]
    for publish_chunk in chunks_to_publish:
        payload = _serialize_preview_chunk(publish_chunk, mode=mode, output_capture=output_capture, thinking=thinking)
        if mode == "values" and seq_stamper is not None:
            # Root frames only: a subagent's snapshot is not part of this
            # thread's feed ordering (the namespaced branch returned above).
            payload = await seq_stamper.stamp(payload)
        await bridge.publish(run_id, sse_event, payload)
    await _withdraw_previews(bridge, run_id, thinking)
    if mode == "custom":
        await subagent_events.add(chunk)
