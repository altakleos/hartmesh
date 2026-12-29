"""OpenAI-compatible adapters that preserve structured response failures."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Iterator, Mapping
from concurrent.futures import CancelledError as FutureCancelledError
from contextlib import aclosing, asynccontextmanager, closing, contextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_openai import AzureChatOpenAI, ChatOpenAI
from pydantic import PrivateAttr, TypeAdapter, ValidationError

from deerflow.models.response_errors import STREAM_REJECTION_REASON, STREAM_TERMINAL_INVALIDATED, STREAM_TERMINAL_SIGNALS, STREAM_TRUNCATED_METADATA_KEY, EmptyModelResponseError, StreamRejection
from deerflow.models.sampling import SamplingFilter
from deerflow.models.tool_call_fragments import ToolCallFragments

logger = logging.getLogger(__name__)

# GPT-6 models that refuse sampling settings through the Responses API at the
# address of a model provider whose entry lists them.
OPENAI_GPT6_MODELS = frozenset({"gpt-6-astra", "gpt-6.1-sol", "gpt-6.1-terra", "gpt-6-sol", "gpt-6-luna"})


def _entry_addresses(model: str) -> frozenset[str]:
    """The addresses of the release's model providers whose entries list *model*.

    The release's, not a pack's: a saved model is called at the release's address.
    """
    # Imported here: the catalogue reads the service pack, whose package imports this module.
    from deerflow.config.model_provider_catalog import addresses_of

    return addresses_of(model)


def _matches_official_openai_endpoint(endpoint: str, official_endpoint: str) -> bool:
    from deerflow.config.model_provider_catalog import origin

    try:
        if origin(endpoint) != origin(official_endpoint):
            return False
        parsed = urlsplit(endpoint)
        official = urlsplit(official_endpoint)
    except ValueError:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    return parsed.path.rstrip("/") == official.path.rstrip("/") and not parsed.query and not parsed.fragment


def _filter_responses_sampling(payload: dict, client: Any) -> None:
    """Filter the actual Responses request after tool binding and reasoning translation."""
    # The SDK overlays extra_body on the JSON at the top level.
    extra = payload.get("extra_body")
    overrides = extra if isinstance(extra, Mapping) else {}
    model = overrides.get("model", payload.get("model"))
    if not isinstance(model, str) or model not in OPENAI_GPT6_MODELS:
        return
    reasoning = overrides.get("reasoning", payload.get("reasoning"))
    if isinstance(reasoning, Mapping) and reasoning.get("effort") == "none":
        return
    endpoint = str(getattr(client, "base_url", ""))
    if not any(_matches_official_openai_endpoint(endpoint, address) for address in _entry_addresses(model)):
        return
    sampling = ("temperature", "top_p", "top_logprobs")
    for key in sampling:
        payload.pop(key, None)
    if any(key in overrides for key in sampling):
        payload["extra_body"] = {key: value for key, value in overrides.items() if key not in sampling}


def _complete_arguments(parts: list[str]) -> bool:
    """LangChain repairs partial JSON. A repair cannot authorize an action."""
    if not parts or not all(isinstance(part, str) for part in parts):
        return False
    raw = "".join(parts)
    if not raw:
        return True  # An empty argument string is the SDK's no-argument convention.
    try:
        return isinstance(json.loads(raw), dict)
    except (ValueError, RecursionError):
        return False


class OpenAIEmptyChoicesMixin(SamplingFilter):
    """Raise a typed error before LangChain indexes an empty choices list."""

    def _create_chat_result(self, response: Any, generation_info: dict | None = None) -> ChatResult:
        choices = response.get("choices") if isinstance(response, dict) else getattr(response, "choices", None)
        if isinstance(choices, (list, tuple)) and not choices:
            raise EmptyModelResponseError("Model returned an HTTP-success response with an empty choices list")
        return super()._create_chat_result(response, generation_info=generation_info)


@dataclass
class _ResponseCall:
    """The exact input the SDK deltas supplied to LangChain for one function."""

    item_id: str | None
    call_id: str
    name: str
    fragments: list[str]
    done: bool = False
    arguments_done: bool = False
    incomplete: bool = False
    converted_index: int | None = None

    def matches(self, item: Any) -> bool:
        return self.item_id == getattr(item, "id", None) and self.call_id == getattr(item, "call_id", None) and self.name == getattr(item, "name", None) and "".join(self.fragments) == getattr(item, "arguments", None)


def _custom_call(item: Any) -> tuple:
    return tuple(getattr(item, key, None) for key in ("id", "call_id", "name", "input"))


_CUSTOM_INPUT_EVENTS = ("response.custom_tool_call_input.delta", "response.custom_tool_call_input.done")


@dataclass
class _CustomInput:
    """LangChain dispatches the item snapshot. Check any earlier input against it."""

    item_id: str | None
    added: tuple | None = None
    fragments: list[str] = field(default_factory=list)
    final_input: str | None = None

    def observe(self, event: Any) -> bool:
        if self.final_input is not None or not self.item_id or self.item_id != getattr(event, "item_id", None):
            return False
        if event.type == "response.custom_tool_call_input.delta":
            if not isinstance(getattr(event, "delta", None), str):
                return False
            self.fragments.append(event.delta)
            return True
        self.final_input = getattr(event, "input", None)
        return isinstance(self.final_input, str)

    def matches(self, snapshot: tuple) -> bool:
        item_id, _, _, value = snapshot
        if self.item_id != item_id or not isinstance(value, str):
            return False
        if self.added is not None and (self.added[:3] != snapshot[:3] or self.added[3] not in ("", value)):
            return False
        return self.final_input in (None, value) and (not self.fragments or "".join(self.fragments) == value)


_NO_INDEX = -1  # Stands for the index of a Chat call that came without one.


class _StreamEndTracker:
    """Track whether a streamed reply carried tool calls and whether it finished."""

    def __init__(self) -> None:
        self.saw_tool_call = False
        self.terminals: list[dict[str, Any]] = []
        self.fault: StreamRejection | None = None
        self.fragments = ToolCallFragments()
        self.finished = False
        self.calls: dict[int, _ResponseCall] = {}
        self.custom_calls: dict[int, tuple] = {}
        self.custom_inputs: dict[int, _CustomInput] = {}
        self.response_id: str | None = None
        self.pending_call: _ResponseCall | None = None
        self.arguments: dict[int | None, list[str]] = {}
        self.chat_tools = False
        self.choice: int | None = None
        self.call_ids: dict[int, str] = {}
        self.named: set[int | None] = set()
        self.custom_payload = False
        self.unindexed = 0
        self.signed_calls: set[tuple[int, str]] = set()  # (index, field) already kept by a signing adapter.

    @property
    def invalidated(self) -> bool:
        return self.fault is not None

    def invalidate(self, fault: StreamRejection) -> None:
        """No ending can repair this stream any more. Report the first fault."""
        self.fault = self.fault or fault

    def observe_chat(self, source: dict, choice: dict) -> None:
        """Keep the selected choice and completion local to one stream."""
        identity = source.get("id")
        index = choice.get("index")
        if identity not in (None, ""):  # Some gateways leave the first ones empty.
            if not isinstance(identity, str):
                self.invalidate(StreamRejection.MALFORMED_PAYLOAD)
            elif self.response_id not in (None, identity):
                self.invalidate(StreamRejection.COMPLETION_CONFLICT)
            else:
                self.response_id = identity
        if index is not None:
            if type(index) is not int or self.choice not in (None, index):
                self.invalidate(StreamRejection.CHOICE_CONFLICT)
            self.choice = index
        delta = choice.get("delta")
        if isinstance(delta, dict) and (delta.get("tool_calls") or delta.get("function_call")):
            # Conversion can itself fail. A previous terminal cannot cover a
            # new fragment, even when no generation reaches the tracker.
            self.saw_tool_call = True
            calls = delta.get("tool_calls")
            self.chat_tools |= bool(calls)
            # The converter reads just the function payload. A call that also
            # says it is a custom one has input that never reaches the tool.
            self.custom_payload |= isinstance(calls, list) and any(isinstance(call, dict) and (call.get("type") == "custom" or call.get("custom") is not None) for call in calls)
            if self.terminals:
                self.invalidate(StreamRejection.TOOL_DATA_AFTER_FINISH)

    def _consistent_calls(self, event: Any) -> bool:
        kind = getattr(event, "type", None)
        index = getattr(event, "output_index", None)
        item = getattr(event, "item", None)
        call = self.calls.get(index)
        if kind in _CUSTOM_INPUT_EVENTS:
            if self.terminals or call is not None or index in self.custom_calls:
                return False
            pending = self.custom_inputs.setdefault(index, _CustomInput(getattr(event, "item_id", None)))
            return pending.observe(event)
        if kind in ("response.output_item.added", "response.output_item.done") and getattr(item, "type", None) == "custom_tool_call":
            if index in self.custom_calls or self.terminals or call is not None:
                return False
            snapshot = _custom_call(item)
            if kind == "response.output_item.added":
                if index in self.custom_inputs:
                    return False
                self.custom_inputs[index] = _CustomInput(snapshot[0], added=snapshot)
                return True
            pending = self.custom_inputs.pop(index, _CustomInput(snapshot[0]))
            self.custom_calls[index] = snapshot
            return pending.matches(snapshot)
        if kind in ("response.output_item.added", "response.output_item.done") and (index in self.custom_inputs or index in self.custom_calls):
            return False
        if kind == "response.completed":
            # Only deltas reach the tool parser. The final snapshot may have
            # more arguments if a transport dropped a delta along the way.
            output = getattr(getattr(event, "response", None), "output", None) or []
            # Results are addressed by call ID, even across different tool
            # types. Distinct output indices alone cannot disambiguate them.
            ids = [getattr(entry, "call_id", None) for entry in output if getattr(entry, "type", None) in ("function_call", "custom_tool_call")]
            if any(not isinstance(identity, str) or not identity.strip() for identity in ids) or len(set(ids)) != len(ids):
                return False
            if self.custom_inputs or self.custom_calls != {i: _custom_call(entry) for i, entry in enumerate(output) if getattr(entry, "type", None) == "custom_tool_call"}:
                return False
            functions = {i: entry for i, entry in enumerate(output) if getattr(entry, "type", None) == "function_call"}
            return self.calls.keys() == functions.keys() and all(not self.calls[i].incomplete and getattr(entry, "status", None) in (None, "completed") and self.calls[i].matches(entry) for i, entry in functions.items())
        if kind == "response.output_item.added" and getattr(item, "type", None) == "function_call":
            if call is not None or self.terminals:
                return False
            self.pending_call = self.calls[index] = _ResponseCall(getattr(item, "id", None), item.call_id, item.name, [])
        elif kind in ("response.function_call_arguments.delta", "response.function_call_arguments.done"):
            if call is None or call.done or call.arguments_done or self.terminals or (call.item_id and event.item_id != call.item_id):
                return False
            if kind == "response.function_call_arguments.delta":
                self.pending_call = call
            else:
                call.arguments_done = True
                return getattr(event, "name", None) in (None, call.name) and "".join(call.fragments) == event.arguments
        elif kind == "response.output_item.done" and (call is not None or getattr(item, "type", None) == "function_call"):
            if call is None or call.done or self.terminals:
                return False
            call.done = True
            # A normal cap can legitimately leave the item incomplete. It
            # contradicts a later response.completed, never a length cap.
            call.incomplete = getattr(item, "status", None) not in (None, "completed")
            return call.matches(item)
        return True

    def observe_envelope(self, event: Any) -> None:
        """Preserve negative evidence the Responses converter would discard."""
        kind = getattr(event, "type", None)
        response = getattr(event, "response", None)
        # Some SDK terminal events have no LangChain generation. The
        # presence of a call there still forbids an automatic retry.
        if getattr(getattr(event, "item", None), "type", None) in ("function_call", "custom_tool_call") or kind in (*_CUSTOM_INPUT_EVENTS, "response.function_call_arguments.delta", "response.function_call_arguments.done"):
            self.saw_tool_call = True
        if any(getattr(item, "type", None) in ("function_call", "custom_tool_call") for item in getattr(response, "output", None) or []):
            self.saw_tool_call = True
        if self.pending_call is not None:
            self.invalidate(StreamRejection.RESPONSE_INCONSISTENT)  # An expected delta did not reach the converter.
        if response is not None:
            identity = getattr(response, "id", None)
            if self.response_id is not None and identity and self.response_id != identity:
                self.invalidate(StreamRejection.COMPLETION_CONFLICT)
            self.response_id = self.response_id or identity
        if not self.invalidated and not self._consistent_calls(event):
            self.invalidate(StreamRejection.TOOL_DATA_AFTER_FINISH if self.terminals and kind != "response.completed" else StreamRejection.RESPONSE_INCONSISTENT)
        if kind in ("response.failed", "response.cancelled", "error"):
            self.invalidate(StreamRejection.FINISH_UNSUCCESSFUL)
        elif kind in ("response.completed", "response.incomplete"):
            status = getattr(response, "status", None)
            if kind != f"response.{status}" or (status == "completed" and (getattr(response, "error", None) or getattr(response, "incomplete_details", None))):
                self.invalidate(StreamRejection.RESPONSE_INCONSISTENT)
        elif kind in ("response.in_progress", "response.queued", "response.created") and (self.terminals or getattr(response, "status", None) not in (None, "in_progress", "queued")):
            self.invalidate(StreamRejection.RESPONSE_INCONSISTENT)

    def track(self, chunk: ChatGenerationChunk) -> ChatGenerationChunk:
        """Keep ill-typed Responses metadata out of LangChain's chunk merge."""
        metadata = getattr(getattr(chunk, "message", None), "response_metadata", None) or {}
        details = metadata.get("incomplete_details")
        if (metadata.get("status") is not None and not isinstance(metadata["status"], str)) or (details is not None and (not isinstance(details, dict) or not isinstance(details.get("reason"), str))):
            self.invalidate(StreamRejection.MALFORMED_PAYLOAD)
            clean = {k: v for k, v in metadata.items() if k not in ("status", "incomplete_details")}
            chunk = chunk.model_copy(update={"message": chunk.message.model_copy(update={"response_metadata": clean})})
        chunk = self._without_repeated_reason(chunk)
        self.observe(chunk)
        return chunk

    def _without_repeated_reason(self, chunk: ChatGenerationChunk) -> ChatGenerationChunk:
        """Count one ending sent twice as one. LangChain would join ``length`` into ``lengthlength``."""
        if not self.terminals:
            return chunk
        seen = {str(terminal["finish_reason"]).lower() for terminal in self.terminals if "finish_reason" in terminal}

        def clean(metadata: dict | None) -> dict | None:
            reason = (metadata or {}).get("finish_reason")
            return {k: v for k, v in metadata.items() if k != "finish_reason"} if isinstance(reason, str) and reason.lower() in seen else metadata

        info, metadata = clean(chunk.generation_info), clean(getattr(chunk.message, "response_metadata", None))
        if info is chunk.generation_info and metadata is getattr(chunk.message, "response_metadata", None):
            return chunk
        return chunk.model_copy(update={"generation_info": info, "message": chunk.message.model_copy(update={"response_metadata": metadata})})

    def observe(self, chunk: ChatGenerationChunk) -> None:
        message = getattr(chunk, "message", None)
        if message is None:
            return
        # The converter assigns its own indices. Returning to an earlier
        # output after an interleaved delta can split one call into two.
        chunks = getattr(message, "tool_call_chunks", None) or []
        # LangChain can retain separate calls for an absent index or different
        # IDs at the same index. Never validate their concatenation as if it
        # were one argument string. Chat fragments arrive here joined.
        frame_indices: set[int] = set()
        for part in chunks:
            index = part.get("index")
            if index is None and self.chat_tools:
                self.unindexed += 1
                index = _NO_INDEX
            elif type(index) is not int or index < 0 or index in frame_indices:
                self.invalidate(StreamRejection.RESPONSE_INCONSISTENT)
                continue
            frame_indices.add(index)
            call_id = part.get("id")
            if call_id not in (None, ""):
                if not isinstance(call_id, str) or not call_id.strip():
                    self.invalidate(StreamRejection.CALL_ID_MISSING)
                elif self.call_ids.setdefault(index, call_id) != call_id:
                    self.invalidate(StreamRejection.CALL_ID_CONFLICT)
            self._observe_name(index, part.get("name"))
            args = self.arguments.setdefault(index, [])
            if part.get("args") is not None:
                args.append(part["args"])
            if self.pending_call is not None:
                call = self.pending_call
                self.pending_call = None
                if call.converted_index is None:
                    call.converted_index = index
                    call.fragments = args
                elif call.converted_index != index:
                    self.invalidate(StreamRejection.RESPONSE_INCONSISTENT)
        if legacy := message.additional_kwargs.get("function_call"):
            if isinstance(legacy, dict):
                self._observe_name(None, legacy.get("name"))
                args = self.arguments.setdefault(None, [])
                if legacy.get("arguments") is not None:
                    args.append(legacy["arguments"])
        if chunks or message.additional_kwargs.get("function_call") or message.additional_kwargs.get("tool_calls"):
            self.saw_tool_call = True
            if self.terminals:
                self.invalidate(StreamRejection.TOOL_DATA_AFTER_FINISH)
            # A finish signal must cover the last delta of the last call.
            self.finished = False
        for metadata in (chunk.generation_info, getattr(message, "response_metadata", None)):
            if not isinstance(metadata, dict):
                continue
            if metadata.get(STREAM_TERMINAL_INVALIDATED) is True:
                self.invalidate(StreamRejection.MALFORMED_PAYLOAD)
            if metadata.get("status") in ("in_progress", "queued"):
                self.finished = False
                if self.terminals:
                    self.invalidate(StreamRejection.RESPONSE_INCONSISTENT)
                continue
            # Keep only the terminal fields. LangChain concatenates repeated
            # string values, which can both hide and invent a safety signal.
            if (status := metadata.get("status")) is not None:
                self.finished = status == "completed"
                signal = {"status": status} if isinstance(status, str) else {}
                details = metadata.get("incomplete_details")
                if isinstance(details, dict) and isinstance(details.get("reason"), str):
                    signal["incomplete_details"] = {"reason": details["reason"]}
                self.terminals.append(signal)
            elif (reason := metadata.get("finish_reason")) is not None:
                # An unknown reason never confirms a call.
                self.finished = isinstance(reason, str) and reason.lower() in ("length", "max_tokens", "stop", "tool_calls", "function_call", "end_turn", "tool_use")
                self.terminals.append({"finish_reason": reason} if isinstance(reason, str) else {})

    def _observe_name(self, index: int | None, name: Any) -> None:
        if isinstance(name, str) and name.strip():
            self.named.add(index)

    @property
    def rejection(self) -> StreamRejection | None:
        """Why the calls of this reply may not run, or ``None`` when no guard is needed."""
        if not self.saw_tool_call:
            return None
        if self.fault is not None:
            return self.fault
        if len(self.terminals) != 1:
            return StreamRejection.FINISH_CONFLICT if self.terminals else StreamRejection.NO_FINISH
        if not self.finished:
            return StreamRejection.FINISH_UNSUCCESSFUL
        reason = self.terminals[0].get("finish_reason")
        if isinstance(reason, str) and reason.lower() in ("length", "max_tokens"):
            return None
        if self.custom_payload:
            return StreamRejection.CUSTOM_CALL
        if self.arguments.keys() != self.named:
            return StreamRejection.NAME_MISSING  # Part of a call was lost, so none of them is confirmed.
        if self.unindexed and (self.unindexed > 1 or len(self.arguments) > 1):
            return StreamRejection.INDEX_MISSING  # Without an index, fragments cannot be told from calls.
        if self.chat_tools:
            # Modern calls require a distinct ID for each result. Fragments
            # of the same call can omit the ID after its first appearance.
            if not self.call_ids or self.arguments.keys() != self.call_ids.keys():
                return StreamRejection.CALL_ID_MISSING
            if len(set(self.call_ids.values())) != len(self.call_ids):
                return StreamRejection.CALL_ID_DUPLICATE
        # Some gateways send null, not an empty string, for a call without arguments.
        if not all(_complete_arguments(parts) or (not parts and index is not None) for index, parts in self.arguments.items()):
            return StreamRejection.ARGUMENTS_INCOMPLETE
        return None

    def preserve_guard_on_error(self, error: Exception) -> bool:
        """A failed read must not hide a guard already reached by the stream."""
        if isinstance(error, FutureCancelledError):
            return False
        if self.rejection is not None:
            return True
        if self.invalidated or len(self.terminals) != 1:
            return False

        # Preserve text-only caps too, but never let a custom safety detector
        # hide a read failure following a successful reply.
        from deerflow.agents.middlewares.model_length_termination_detectors import default_detectors as length_detectors
        from deerflow.agents.middlewares.safety_finish_reason_middleware import detects_stream_safety

        terminal = AIMessageChunk(content="", response_metadata=self.terminals[0])
        if any(detector.detect(terminal) is not None for detector in length_detectors()):
            return True
        return not self.finished and detects_stream_safety(terminal)

    def marker(self, model_name: Any) -> ChatGenerationChunk | None:
        rejection = self.rejection
        if rejection is None:
            return None
        # Keep everything the model or a tool wrote out of the log and metadata.
        # The completion ID is the provider's text, so quote and bound it.
        logger.warning("Rejected a streamed tool reply: reason=%s model=%s completion_id=%.128r", rejection.value, model_name, self.response_id)
        metadata: dict[str, Any] = {STREAM_TRUNCATED_METADATA_KEY: True, STREAM_REJECTION_REASON: rejection.value}
        if self.invalidated or len(self.terminals) > 1:
            metadata[STREAM_TERMINAL_INVALIDATED] = True
        if len(self.terminals) > 1:
            metadata[STREAM_TERMINAL_SIGNALS] = self.terminals
        return ChatGenerationChunk(message=AIMessageChunk(content="", response_metadata=metadata))


class _ResponsesStreamClient:
    """Observe SDK events on one request before LangChain drops envelope information."""

    def __init__(self, client: Any, tracker: _StreamEndTracker, asynchronous: bool):
        self._client = client
        self._tracker = tracker
        self._asynchronous = asynchronous

    @property
    def base_url(self):
        return self._client.base_url

    @property
    def responses(self):
        return SimpleNamespace(create=self._acreate if self._asynchronous else self._create)

    @property
    def with_raw_response(self):
        return SimpleNamespace(responses=SimpleNamespace(create=self._araw if self._asynchronous else self._raw))

    def _create(self, **kwargs):
        return self._observe(self._client.responses.create(**kwargs))

    async def _acreate(self, **kwargs):
        return self._aobserve(await self._client.responses.create(**kwargs))

    def _raw(self, **kwargs):
        raw = self._client.with_raw_response.responses.create(**kwargs)
        return SimpleNamespace(headers=raw.headers, parse=lambda: self._observe(raw.parse()))

    async def _araw(self, **kwargs):
        raw = await self._client.with_raw_response.responses.create(**kwargs)
        return SimpleNamespace(headers=raw.headers, parse=lambda: self._aobserve(raw.parse()))

    @contextmanager
    def _observe(self, manager):
        def events(stream):
            for event in stream:
                self._tracker.observe_envelope(event)
                yield event

        with manager as stream:
            yield events(stream)

    @asynccontextmanager
    async def _aobserve(self, manager):
        async def events(stream):
            async for event in stream:
                self._tracker.observe_envelope(event)
                yield event

        async with manager as stream:
            yield events(stream)


class OpenAIStreamTruncationMixin:
    """Mark a streamed reply that ended mid tool call.

    OpenAI-compatible streams close a reply with a chunk that carries
    ``finish_reason`` (Chat Completions) or with a terminal ``response.*`` event
    (Responses API). On silent EOF LangChain can complete partial JSON while
    merging chunks. A read or decoding failure can instead trigger a retry
    that repeats earlier actions. Give the same interruption marker to
    ``ModelLengthFinishReasonMiddleware`` in both cases. Catch only failures
    advancing the provider iterator, leaving consumer errors and cancellation
    alone. See bytedance/deer-flow#8900.
    """

    def _normalize_chat_chunk(self, chunk: dict, info: dict | None) -> tuple[dict, dict | None]:
        """Join call fragments, keep finish-only frames and classify malformed arguments.

        Every adapter calls this once for each frame, before conversion.
        """
        source = chunk if chunk.get("choices") else chunk.get("chunk") or {}
        choices = source.get("choices")
        if not choices:
            return chunk, info
        choice = choices[0]
        tracker = getattr(self, "_chat_stream_tracker", None)
        if tracker is not None:
            tracker.observe_chat(source, choice)
        reason = choice.get("finish_reason")
        if reason is not None and not isinstance(reason, str):
            # LangChain merges terminal metadata before it sees the guard.
            # A type mismatch there must not turn an earlier write into a retry.
            if tracker is not None:
                tracker.invalidate(StreamRejection.MALFORMED_PAYLOAD)
            info = {**(info or {}), STREAM_TERMINAL_INVALIDATED: True}
            choice = {**choice, "finish_reason": None}
        delta = choice.get("delta")
        if delta is None and choice.get("finish_reason"):
            # The pinned converter drops null deltas before reading the reason.
            delta = {}
        elif isinstance(delta, dict):
            # A rejected SDK chunk can otherwise turn an earlier write into a
            # retry. Do not stringify invalid arguments or mutate the SDK input.
            def checked(function):
                nonlocal info
                if not isinstance(function, dict):
                    info = {**(info or {}), STREAM_TERMINAL_INVALIDATED: True}
                    return {}
                for key in ("name", "arguments"):
                    if function.get(key) is not None and not isinstance(function[key], str):
                        info = {**(info or {}), STREAM_TERMINAL_INVALIDATED: True}
                        function = {**function, key: ""}
                return function

            if legacy := delta.get("function_call"):
                delta = {**delta, "function_call": checked(legacy)}
            if calls := delta.get("tool_calls"):
                joined, fault = (tracker.fragments if tracker is not None else ToolCallFragments()).join(calls)
                if fault is not None:
                    if tracker is not None:
                        tracker.invalidate(fault)
                    info = {**(info or {}), STREAM_TERMINAL_INVALIDATED: True}
                delta = {**delta, "tool_calls": joined}
        if choice is choices[0] and delta is choice.get("delta"):
            return chunk, info
        normalized = {**source, "choices": [{**choice, "delta": delta}, *choices[1:]]}
        return (normalized if source is chunk else {**chunk, "chunk": normalized}), info

    def _convert_chunk_to_generation_chunk(self, chunk: dict, default_chunk_class: type, base_generation_info: dict | None) -> ChatGenerationChunk | None:
        chunk, base_generation_info = self._normalize_chat_chunk(chunk, base_generation_info)
        return super()._convert_chunk_to_generation_chunk(chunk, default_chunk_class, base_generation_info)

    def _stream_parent(self, tracker: _StreamEndTracker, kwargs: dict, *, asynchronous: bool):
        # LangChain calls a module-level Responses converter. Scope the SDK
        # observer to this invocation so concurrent streams cannot share state.
        if not self._use_responses_api({**kwargs, **self.model_kwargs}):
            # The Chat converter drops the completion and choice identities.
            # Observe them on the same per-invocation copy as the converter.
            return super(OpenAIStreamTruncationMixin, self.model_copy(update={"_chat_stream_tracker": tracker}))
        key = "root_async_client" if asynchronous else "root_client"
        client = _ResponsesStreamClient(getattr(self, key), tracker, asynchronous)
        return super(OpenAIStreamTruncationMixin, self.model_copy(update={key: client}))

    def _stream(self, *args: Any, **kwargs: Any) -> Iterator[ChatGenerationChunk]:
        tracker = _StreamEndTracker()
        with closing(self._stream_parent(tracker, kwargs, asynchronous=False)._stream(*args, **kwargs)) as chunks:
            while True:
                try:
                    chunk = next(chunks, None)
                except Exception as exc:
                    if not tracker.preserve_guard_on_error(exc):
                        raise
                    break
                if chunk is None:
                    break
                yield tracker.track(chunk)
        if (marker := tracker.marker(kwargs.get("model") or self.model_name)) is not None:
            yield marker

    async def _astream(self, *args: Any, **kwargs: Any) -> AsyncIterator[ChatGenerationChunk]:
        tracker = _StreamEndTracker()
        async with aclosing(self._stream_parent(tracker, kwargs, asynchronous=True)._astream(*args, **kwargs)) as chunks:
            while True:
                try:
                    chunk = await anext(chunks, None)
                except Exception as exc:
                    if not tracker.preserve_guard_on_error(exc):
                        raise
                    break
                if chunk is None:
                    break
                yield tracker.track(chunk)
        if (marker := tracker.marker(kwargs.get("model") or self.model_name)) is not None:
            yield marker


class GuardedChatOpenAI(OpenAIEmptyChoicesMixin, OpenAIStreamTruncationMixin, ChatOpenAI):
    """ChatOpenAI with typed handling for empty choices and truncated tool-call streams."""

    # The factory omits sampling from fixed Responses profiles. Retain their
    # defaults privately for bindings that switch model or disable reasoning.
    _sampling_defaults: dict = PrivateAttr(default_factory=dict)

    def defer_sampling_defaults(self, defaults: dict) -> None:
        """Validate environment strings as the client would when restoring sampling."""
        for key, raw in defaults.items():
            field = type(self).model_fields[key]
            try:
                value = TypeAdapter(field.rebuild_annotation()).validate_python(raw)
            except ValidationError:
                # A fixed Responses profile previously discarded this value.
                continue
            if value is not None:
                self._sampling_defaults[key] = value

    # Sync and async calls can use different injected SDK clients. Carry the
    # choice only to payload construction, without mutating the shared model.
    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs: Any) -> ChatResult:
        return await super()._agenerate(messages, stop=stop, run_manager=run_manager, _async_request=True, **kwargs)

    async def _astream(self, *args: Any, **kwargs: Any) -> AsyncIterator[ChatGenerationChunk]:
        async with aclosing(super()._astream(*args, _async_request=True, **kwargs)) as chunks:
            async for chunk in chunks:
                yield chunk

    def _get_request_payload(self, input_: LanguageModelInput, *, stop: list[str] | None = None, _async_request: bool = False, **kwargs: Any) -> dict:
        for key, value in self._sampling_defaults.items():
            if getattr(self, key) is None:
                kwargs.setdefault(key, value)
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        # LangChain has already chosen Responses (input) or Chat Completions (messages).
        if "input" in payload and "messages" not in payload:
            _filter_responses_sampling(payload, self.root_async_client if _async_request else self.root_client)
        return payload


class GuardedAzureChatOpenAI(OpenAIStreamTruncationMixin, AzureChatOpenAI):
    """Azure uses a sibling of ChatOpenAI and its own response handling."""
