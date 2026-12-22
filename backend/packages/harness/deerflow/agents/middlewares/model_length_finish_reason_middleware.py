"""Surface provider length-capped responses and block truncated tool calls.

Background — see issue bytedance/deer-flow#4271.

Some providers stop generation because the output budget is exhausted and
surface that through ``finish_reason='length'`` while still returning assistant
content. DeerFlow preserves visible content, adds a deterministic notice
whenever tool calls were suppressed (even when partial text survived), and
drops tool calls that may have been truncated at the output boundary before
they can execute. The stamped ``model_length_termination`` marker tells
downstream guards (notably ``TodoMiddleware``) to stand down rather than
re-engage a capped turn.

Interrupted streams (bytedance/deer-flow#8900):
  A streamed tool-call reply that ended with no finish signal is suppressed the
  same way, but it is not evidence of an output cap, so it gets its own notice
  and ``model_stream_interrupted`` stop reason. Its Responses ``resp_`` id is
  also removed: with ``use_previous_response_id`` the next request would chain
  to that unfinished response and omit the sanitized history.

Stop-reason surfacing for subagents:
  The lead worker reads ``stop_reason`` from ``runtime.context``. The subagent
  executor cannot, so each detected cap is also recorded per context
  ``run_id`` (``None`` included, exactly as the executor passes it back) and
  exposed via :meth:`consume_stop_reason`, the same duck-typed channel
  ``TokenBudgetMiddleware`` and ``LoopDetectionMiddleware`` use. A capped
  subagent then reaches the lead as ``completed`` +
  ``stop_reason=model_length_capped`` instead of a clean ``completed``.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from typing import Any, override
from uuid import uuid4

from langchain.agents import AgentState
from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, AIMessageChunk, message_chunk_to_message
from langgraph.runtime import Runtime

from deerflow.agents.middlewares._bounded_dict import BoundedDict
from deerflow.agents.middlewares.model_length_termination_detectors import (
    ModelLengthTermination,
    ModelLengthTerminationDetector,
    StreamTruncatedToolCallDetector,
    default_detectors,
)
from deerflow.agents.middlewares.model_response import append_visible_text, has_tool_call_intent, has_visible_content, last_ai_message
from deerflow.agents.middlewares.safety_finish_reason_middleware import SAFETY_TERMINATION_MARKER, safety_history_reply
from deerflow.agents.middlewares.tool_call_args import without_response_chain_id
from deerflow.agents.middlewares.tool_call_metadata import clone_ai_message_with_tool_calls, provider_block
from deerflow.models.response_errors import STREAM_TERMINAL_INVALIDATED, STREAM_TRUNCATED_METADATA_KEY
from deerflow.utils.llm_text import reasoning_spans
from deerflow.utils.visible_message import assistant_words

MODEL_LENGTH_CAPPED_STOP_REASON = "model_length_capped"
MODEL_STREAM_INTERRUPTED_STOP_REASON = "model_stream_interrupted"
# Stamped on the AIMessage this guard rewrote; consumers import it, not the literal.
MODEL_LENGTH_TERMINATION_MARKER = "model_length_termination"
_MODEL_LENGTH_CAPPED_CONTENT = "The model reached its output limit before producing a complete final response. Please continue the conversation to resume."
_MODEL_STREAM_INTERRUPTED_CONTENT = {
    "en-US": "This reply was interrupted. Its planned actions did not run. Check earlier results before continuing.",
    "zh-CN": "这条回复中断了，回复中计划的操作没有执行。继续前，请先检查此前的结果。",
}
logger = logging.getLogger(__name__)


def interrupted_reply_notice(locale: object) -> str:
    """Use the same notice for the guarded reply and a failed Work attempt."""
    return _MODEL_STREAM_INTERRUPTED_CONTENT["zh-CN" if locale == "zh-CN" else "en-US"]


def _tool_call_summary(message: AIMessage, cleaned_content: Any) -> tuple[int, list[str]]:
    """Count suppressed tool calls and return their deduplicated names."""
    names: list[str] = []
    structured_calls: list[Any] = [*(message.tool_calls or []), *(getattr(message, "invalid_tool_calls", None) or [])]
    additional_kwargs = message.additional_kwargs or {}
    if structured_calls:
        # LangChain commonly keeps both parsed calls and their raw provider copy.
        calls = structured_calls
    else:
        calls = list(additional_kwargs.get("tool_calls") or [])
        function_call = additional_kwargs.get("function_call")
        if not calls and isinstance(function_call, dict):
            calls.append(function_call)
        if not calls and isinstance(message.content, list) and isinstance(cleaned_content, list):
            # The shared cleanup keeps non-call blocks by identity. Summarize
            # the removed blocks without duplicating its provider type list.
            kept_blocks = {id(block) for block in cleaned_content}
            calls = [provider_block(block) for block in message.content if id(block) not in kept_blocks]

    for call in calls:
        if not isinstance(call, dict):
            continue
        name = call.get("name")
        function = call.get("function")
        if not isinstance(name, str) and isinstance(function, dict):
            name = function.get("name")
        if isinstance(name, str) and name and name not in names:
            names.append(name)
    return len(calls), names


# LangChain fires on_llm_end before the graph receives the response. Bind
# just this call's projection, including any collision replacement, so the
# journal can publish the same reply even when it flushes immediately.
_HISTORY_REPLY: ContextVar[Callable[[AIMessage], AIMessage] | None] = ContextVar("guarded_history_reply", default=None)


def _interrupted_answer(message: AIMessage) -> AIMessage:
    """Do not let unfinished reasoning swallow the notice or enter a preview."""
    content = message.content
    if isinstance(content, str):
        if "<think" not in content.lower():
            return message
        return message.model_copy(update={"content": assistant_words(content, cut=True)})
    # The stream may split a tag across parts. Map cuts back onto the
    # original blocks so unrelated text, images and citations keep their order.
    parts = {}
    for i, part in enumerate(content):
        if isinstance(part, str):
            parts[i] = part
        elif part.get("type") in ("text", "output_text") and isinstance(part.get("text"), str):
            parts[i] = part["text"]
    spans = reasoning_spans("".join(parts.values()), transcript=True, cut=True)
    span = next(spans, None)
    if span is None:
        return message
    blocks = list(content)
    offset = 0
    for i, text in parts.items():
        end = offset + len(text)
        cuts = []
        while span and span[0] < end:
            cuts.append((max(0, span[0] - offset), min(len(text), span[1] - offset)))
            if span[1] > end:
                break
            span = next(spans, None)
        if cuts:
            pieces = []
            start = 0
            for left, right in cuts:
                pieces.append(text[start:left])
                start = right
            cleaned = "".join(pieces) + text[start:]
            block = blocks[i]
            if isinstance(block, str):
                blocks[i] = cleaned
            else:
                updated = {**block, "text": cleaned}
                if isinstance(block.get("annotations"), list):
                    updated["annotations"] = _retained_annotations(block["annotations"], cuts)
                blocks[i] = updated
        offset = end
    return message.model_copy(update={"content": blocks})


def _retained_annotations(annotations, cuts):
    """Rebase citation ranges in this text block. Omit references into hidden words."""
    result = []
    for annotation in annotations:
        if isinstance(annotation, dict) and isinstance(annotation.get("start_index"), int) and isinstance(annotation.get("end_index"), int):
            start, end = annotation["start_index"], annotation["end_index"]
            if any(start < right and end > left for left, right in cuts):
                continue
            shift = sum(right - left for left, right in cuts if right <= start)
            annotation = {**annotation, "start_index": start - shift, "end_index": end - shift}
        result.append(annotation)
    return result


def guarded_history_reply(message: AIMessage) -> AIMessage:
    project = _HISTORY_REPLY.get()
    return project(message) if project is not None else message


class ModelLengthFinishReasonMiddleware(AgentMiddleware[AgentState]):
    """Record provider length termination and block truncated tool calls."""

    def __init__(self, detectors: list[ModelLengthTerminationDetector] | None = None, *, safety_check: Callable[[AIMessage], bool] | None = None) -> None:
        super().__init__()
        self._detectors: list[ModelLengthTerminationDetector] = list(detectors) if detectors else [*default_detectors(), StreamTruncatedToolCallDetector()]
        self._safety_check = safety_check
        # Consumed by the subagent executor after the run returns; bounded
        # because the lead chain's shared instance never consumes it.
        self._lock = threading.Lock()
        self._stop_reason: BoundedDict[str | None, str] = BoundedDict(1000)

    def consume_stop_reason(self, run_id: str | None) -> str | None:
        """Pop and return the stop reason if this guard fired for this run.

        The subagent executor calls this after the run returns, alongside the
        token-budget and loop-detection guards, so a length-capped completion
        carries the cap to the lead.
        """
        with self._lock:
            return self._stop_reason.pop(run_id, None)

    def release_policy_parameters(self) -> dict[str, object]:
        from deerflow_extension_api import canonical_hash

        return {
            "suppress_truncated_tool_calls": True,
            "mark_text_only_length_termination": True,
            "length_notice_hash": canonical_hash(_MODEL_LENGTH_CAPPED_CONTENT),
            "interrupted_notice_hash": canonical_hash(_MODEL_STREAM_INTERRUPTED_CONTENT),
        }

    def _detect(self, message: AIMessage) -> ModelLengthTermination | None:
        # Only a final cap can settle a reply. Keep the safety audit even
        # when subsequent tool data requires stopping the entire run.
        if (message.response_metadata or {}).get(STREAM_TERMINAL_INVALIDATED) is True:
            return StreamTruncatedToolCallDetector().detect(message)
        for detector in self._detectors:
            try:
                hit = detector.detect(message)
            except Exception:  # noqa: BLE001 - provider detectors must not break a run
                logger.exception("ModelLengthTerminationDetector %r raised; treating as no-match", getattr(detector, "name", type(detector).__name__))
                continue
            if hit is not None:
                return hit
        return None

    @staticmethod
    def _has_tool_evidence(message: AIMessage) -> bool:
        # An unfinished call can appear only in a provider snapshot. In that
        # case the adapter marks the interruption without emitting a call.
        return has_tool_call_intent(message) or (message.response_metadata or {}).get(STREAM_TRUNCATED_METADATA_KEY) is True

    def suppresses_tool_calls(self, message: AIMessage) -> bool:
        """Let earlier after-model hooks defer to this guard's detectors."""
        return self._has_tool_evidence(message) and self._detect(message) is not None

    def _interrupted_before_suppression(self, message: AIMessage) -> bool:
        """Respect the same specific caps as the reverse-order after-model hooks."""
        termination = self._detect(message)
        if termination is None or termination.detector != StreamTruncatedToolCallDetector.name:
            return False
        if (message.response_metadata or {}).get(STREAM_TERMINAL_INVALIDATED) is True:
            return True
        return self._safety_check is None or not self._safety_check(message)

    @contextmanager
    def _turn(self, request: ModelRequest) -> Iterator[Callable[[ModelResponse], ModelResponse]]:
        historical_ids = {previous.id for previous in request.state.get("messages", []) if previous.id}
        replacements: dict[str, str] = {}
        ctx = getattr(request.runtime, "context", None)
        locale = ctx.get("locale") if isinstance(ctx, dict) else None

        def preserve_id(message: AIMessage) -> AIMessage:
            # A reused ID replaces the old message in place and bypasses the
            # tail guards. Share the fresh ID with journal and stand-in events.
            if message.id and message.id in historical_ids:
                return message.model_copy(update={"id": replacements.setdefault(message.id, str(uuid4()))})
            return message

        def preserve_turn(response: ModelResponse) -> ModelResponse:
            message = last_ai_message(response)
            if message is None:
                return response
            # Give the step projection and the graph one ID, even when the
            # provider omitted it or reused the ID of an earlier tool turn.
            current = message
            if isinstance(ctx, dict) and ctx.get("is_subagent") and self._interrupted_before_suppression(message):
                try:
                    capture = getattr(ctx, "capture_interrupted_reply", None)
                    if capture is not None:
                        current = preserve_id(message) if message.id else message.model_copy(update={"id": str(uuid4())})
                        capture(current, interrupted_reply_notice(locale))
                finally:
                    # A poller can stop the child on the very first raw yield.
                    ctx["stop_reason"] = MODEL_STREAM_INTERRUPTED_STOP_REASON
            if current is message:
                if message.id not in historical_ids or not self.suppresses_tool_calls(message):
                    return response
                current = preserve_id(message)
            return replace(response, result=[current if item is message else item for item in response.result])

        def project(message: AIMessage) -> AIMessage:
            if not self._has_tool_evidence(message):
                return message
            termination = self._detect(message)
            if termination is None:
                return message
            current = preserve_id(message_chunk_to_message(message) if isinstance(message, AIMessageChunk) else message)
            safe = safety_history_reply(current)
            if safe is not None:
                current = without_response_chain_id(safe)
                if current.response_metadata.get(STREAM_TERMINAL_INVALIDATED) is not True:
                    return current
            return self._cleaned_reply(current, termination, locale) or current

        token = _HISTORY_REPLY.set(project)
        try:
            yield preserve_turn
        finally:
            _HISTORY_REPLY.reset(token)

    @override
    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
        with self._turn(request) as preserve_turn:
            return preserve_turn(handler(request))

    @override
    async def awrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse:
        with self._turn(request) as preserve_turn:
            return preserve_turn(await handler(request))

    def _apply(self, state: AgentState, runtime: Runtime) -> dict[str, Any] | None:
        messages = list(state.get("messages") or [])
        if not messages or not isinstance(messages[-1], AIMessage):
            return None

        last = messages[-1]
        termination = self._detect(last)
        interrupted = termination is not None and termination.detector == StreamTruncatedToolCallDetector.name
        metadata = last.response_metadata or {}
        if (last.additional_kwargs or {}).get(SAFETY_TERMINATION_MARKER) and not has_tool_call_intent(last) and metadata.get(STREAM_TERMINAL_INVALIDATED) is not True:
            # Safety already stripped the calls. In non-streaming Responses
            # this also removes the signal the call detector relies on.
            if interrupted or (metadata.get("object") == "response" and metadata.get("status") != "completed"):
                cleaned = without_response_chain_id(last)
                return None if cleaned is last else {"messages": [cleaned]}
        if termination is None:
            return None

        stop_reason = MODEL_STREAM_INTERRUPTED_STOP_REASON if interrupted else MODEL_LENGTH_CAPPED_STOP_REASON
        ctx = getattr(runtime, "context", None)
        thread_id = ctx.get("thread_id") if isinstance(ctx, dict) else None
        run_id = ctx.get("run_id") if isinstance(ctx, dict) else None
        stamped_stop_reason = False
        if isinstance(ctx, dict) and "run_id" in ctx:
            with self._lock:
                self._stop_reason[run_id] = stop_reason
        if isinstance(ctx, dict):
            # A stream interruption stops the entire run, even if an earlier
            # Goal turn recorded a response-level cap. Plain length caps keep
            # the earlier reason.
            if interrupted:
                ctx["stop_reason"] = MODEL_STREAM_INTERRUPTED_STOP_REASON
                stamped_stop_reason = True
            elif "stop_reason" not in ctx:
                ctx["stop_reason"] = MODEL_LENGTH_CAPPED_STOP_REASON
                stamped_stop_reason = True
        logger.info(
            "Model stream interrupted" if interrupted else "Provider model length cap detected",
            extra={
                "thread_id": thread_id,
                "run_id": run_id,
                "message_id": getattr(last, "id", None),
                "detector": termination.detector,
                "reason_field": termination.reason_field,
                "reason_value": termination.reason_value,
                "stamped_stop_reason": stamped_stop_reason,
            },
        )

        locale = ctx.get("locale") if isinstance(ctx, dict) else None
        replacement = self._cleaned_reply(last, termination, locale)
        return {"messages": [replacement]} if replacement is not None else None

    @staticmethod
    def _cleaned_reply(last: AIMessage, termination: ModelLengthTermination, locale: object) -> AIMessage | None:
        interrupted = termination.detector == StreamTruncatedToolCallDetector.name
        notice = interrupted_reply_notice(locale) if interrupted else _MODEL_LENGTH_CAPPED_CONTENT
        # Unlike dangling-call repair, a length stop must also suppress invalid
        # calls, so clear them before syncing the native provider content.
        content_source = clone_ai_message_with_tool_calls(last.model_copy(update={"invalid_tool_calls": []}), [])
        contains_tool_call = has_tool_call_intent(last) or content_source.content is not last.content
        contains_visible_content = has_visible_content(content_source)
        if not contains_tool_call and contains_visible_content and (last.additional_kwargs or {}).get(MODEL_LENGTH_TERMINATION_MARKER):
            return None

        # Tool arguments may be incomplete at a max-token boundary. The clone
        # has already dropped the provider's copies of them.
        additional_kwargs = dict(content_source.additional_kwargs)
        suppressed_count, suppressed_names = _tool_call_summary(last, content_source.content) if contains_tool_call else (0, [])
        safety = additional_kwargs.get(SAFETY_TERMINATION_MARKER)
        if interrupted and not contains_tool_call and isinstance(safety, dict):
            suppressed_count = safety.get("suppressed_tool_call_count", 0)
            suppressed_names = safety.get("suppressed_tool_call_names", [])
        if interrupted:
            content_source = _interrupted_answer(content_source)
            contains_visible_content = has_visible_content(content_source)
        if interrupted and isinstance(content_source.content, list) and contains_visible_content:
            # The journal joins adjacent text blocks. Keep the warning on its
            # own line so schedule previews retain just the partial answer.
            notice = "\n\n" + notice
        additional_kwargs[MODEL_LENGTH_TERMINATION_MARKER] = {
            "detector": termination.detector,
            "reason_field": termination.reason_field,
            "reason_value": termination.reason_value,
            "suppressed_tool_call_count": suppressed_count,
            "suppressed_tool_call_names": suppressed_names,
        }
        replacement = content_source.model_copy(
            update={
                # Text-only caps still need the terminal marker for downstream
                # guards, but preserve their visible response without a notice.
                "content": append_visible_text(content_source, notice) if interrupted or contains_tool_call or not contains_visible_content else content_source.content,
                "tool_calls": [],
                "invalid_tool_calls": [],
                "additional_kwargs": additional_kwargs,
                "response_metadata": last.response_metadata,
            }
        )
        if contains_tool_call or interrupted:
            replacement = without_response_chain_id(replacement)
        return replacement

    @override
    def after_model(self, state: AgentState, runtime: Runtime) -> dict[str, Any] | None:
        return self._apply(state, runtime)

    @override
    async def aafter_model(self, state: AgentState, runtime: Runtime) -> dict[str, Any] | None:
        return self._apply(state, runtime)
