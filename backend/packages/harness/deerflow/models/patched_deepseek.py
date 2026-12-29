"""Patched ChatDeepSeek that preserves reasoning_content in multi-turn conversations.

This module provides a patched version of ChatDeepSeek that properly handles
reasoning_content when sending messages back to the API. The original implementation
stores reasoning_content in additional_kwargs but doesn't include it when making
subsequent API calls, which causes errors with APIs that require reasoning_content
on all assistant messages when thinking mode is enabled.
"""

from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import aclosing, closing, contextmanager
from contextvars import ContextVar
from typing import Any
from urllib.parse import urlsplit

import openai
from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.messages.ai import UsageMetadata, add_usage, subtract_usage
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_deepseek import ChatDeepSeek

from deerflow.models.assistant_payload_replay import restore_assistant_payloads, restore_reasoning_content
from deerflow.models.openai_response import OpenAIEmptyChoicesMixin, OpenAIStreamTruncationMixin
from deerflow.utils.thinking import THINKING_GONE_KEY

# Kimi K3.1 models, which supply their own sampling and take no thinking switch
# at the address of a model provider whose entry lists them.
MOONSHOT_K31_MODELS = frozenset({"kimi-k3.1-pro", "kimi-k3.1-pro-highspeed"})


class _StreamUsage:
    """Remember the usage already reported by one streaming request."""

    def __init__(self) -> None:
        self._reported = UsageMetadata(input_tokens=0, output_tokens=0, total_tokens=0)

    @contextmanager
    def bind(self) -> Iterator[None]:
        token = _active_stream_usage.set(self)
        try:
            yield
        finally:
            _active_stream_usage.reset(token)

    def delta(self, snapshot: UsageMetadata) -> UsageMetadata:
        increment = subtract_usage(snapshot, self._reported)
        # Cache counters may be omitted from an intermediate snapshot. Keep
        # their prior values and own a copy independent of the emitted chunk.
        self._reported = add_usage(self._reported, increment)
        return increment


_active_stream_usage: ContextVar[_StreamUsage | None] = ContextVar("deepseek_stream_usage", default=None)


def _is_moonshot_k31_request(api_base: str | None, payload: dict[str, Any]) -> bool:
    """Match the official endpoint and model that the SDK will actually send.

    The endpoint is the address of the bundled entry (``model_providers/``)
    that lists the model; the client has no configuration to read a pack's from.
    """
    extra_body = payload.get("extra_body")
    model = extra_body.get("model", payload.get("model")) if isinstance(extra_body, Mapping) else payload.get("model")
    if not isinstance(model, str) or model not in MOONSHOT_K31_MODELS:
        return False
    # Imported here: the catalogue reads the service pack, whose package imports the models.
    from deerflow.config.model_provider_catalog import addresses_of, origin

    try:
        path = urlsplit(api_base or "").path.rstrip("/")
        return any(origin(api_base or "") == origin(address) and path == urlsplit(address).path.rstrip("/") for address in addresses_of(model))
    except ValueError:
        return False


def _normalize_moonshot_k31_payload(payload: dict[str, Any]) -> None:
    """Let K3.1 supply its fixed sampling values; it accepts no thinking switch."""
    omitted = {"thinking", "temperature", "top_p", "n", "presence_penalty", "frequency_penalty"}
    for key in omitted:
        payload.pop(key, None)
    extra_body = payload.get("extra_body")
    if isinstance(extra_body, Mapping):
        # The SDK merges extra_body last. Copy it to preserve caller-owned values.
        payload["extra_body"] = {key: value for key, value in extra_body.items() if key not in omitted}


def _thinking_enabled(*sources: Any) -> bool:
    """Return whether the request explicitly enables DeepSeek thinking mode."""
    for source in sources:
        if not isinstance(source, dict):
            continue
        thinking = source.get("thinking")
        if isinstance(thinking, dict) and thinking.get("type") == "enabled":
            return True
        extra_body = source.get("extra_body")
        if isinstance(extra_body, dict):
            nested = extra_body.get("thinking")
            if isinstance(nested, dict) and nested.get("type") == "enabled":
                return True
    return False


def _restore_deepseek_assistant_payload(
    payload_msg: dict[str, Any],
    orig_msg: AIMessage,
    *,
    thinking_enabled: bool,
    thinking_gone: bool = False,
) -> None:
    """Restore assistant history and required thinking-mode placeholders."""
    restore_reasoning_content(payload_msg, orig_msg)
    has_tool_calls = bool(payload_msg.get("tool_calls"))
    if has_tool_calls and payload_msg.get("content") is None:
        # DeepSeek requires an empty string, rather than null, for tool-call history.
        payload_msg["content"] = ""
    if thinking_enabled and has_tool_calls and "reasoning_content" not in payload_msg:
        # Thinking-mode tool turns require this field even when no reasoning was emitted.
        payload_msg["reasoning_content"] = ""
    if thinking_gone:
        # With tools the service asks for the field on every answer, whether it called one or not.
        payload_msg.setdefault("reasoning_content", "")


def _native_cache_read(usage: Any) -> int | None:
    """Read DeepSeek's native cache count only when no standard count was sent."""
    if isinstance(usage, openai.BaseModel):
        usage = usage.model_dump()
    if not isinstance(usage, Mapping):
        return None
    details = usage.get("prompt_tokens_details")
    if isinstance(details, Mapping) and details.get("cached_tokens") is not None:
        return None
    cached = usage.get("prompt_cache_hit_tokens")
    prompt = usage.get("prompt_tokens")
    if type(cached) is int and type(prompt) is int and 0 <= cached <= prompt:
        return cached
    return None


class GuardedChatDeepSeek(OpenAIEmptyChoicesMixin, OpenAIStreamTruncationMixin, ChatDeepSeek):
    """DeepSeek response guards and native prompt-cache usage normalization."""

    def _create_chat_result(self, response: dict | openai.BaseModel, generation_info: dict | None = None) -> ChatResult:
        result = super()._create_chat_result(response, generation_info)
        raw_usage = response.get("usage") if isinstance(response, dict) else getattr(response, "usage", None)
        cached = _native_cache_read(raw_usage)
        if cached is not None:
            for generation in result.generations:
                if usage := generation.message.usage_metadata:
                    usage.setdefault("input_token_details", {})["cache_read"] = cached
        return result

    def _convert_chunk_to_generation_chunk(self, chunk: dict, default_chunk_class: type, base_generation_info: dict | None) -> ChatGenerationChunk | None:
        result = super()._convert_chunk_to_generation_chunk(chunk, default_chunk_class, base_generation_info)
        cached = _native_cache_read(chunk.get("usage"))
        if result is not None and cached is not None and (usage := result.message.usage_metadata):
            usage.setdefault("input_token_details", {})["cache_read"] = cached
        return result


class PatchedChatDeepSeek(GuardedChatDeepSeek):
    """ChatDeepSeek with proper reasoning_content preservation.

    When using thinking/reasoning enabled models, the API expects reasoning_content
    to be present on ALL assistant messages in multi-turn conversations. This patched
    version ensures reasoning_content from additional_kwargs is included in the
    request payload.
    """

    @classmethod
    def is_lc_serializable(cls) -> bool:
        return True

    @property
    def lc_secrets(self) -> dict[str, str]:
        return {"api_key": "DEEPSEEK_API_KEY", "openai_api_key": "DEEPSEEK_API_KEY"}

    def _get_request_payload(
        self,
        input_: LanguageModelInput,
        *,
        stop: list[str] | None = None,
        **kwargs: Any,
    ) -> dict:
        """Get request payload with reasoning_content preserved.

        Overrides the parent method to inject reasoning_content from
        additional_kwargs into assistant messages in the payload.
        """
        original_messages = self._convert_input(input_).to_messages()
        request_messages = [message for message in original_messages if not (isinstance(message, AIMessage) and (message.additional_kwargs or {}).get("deerflow_error_fallback"))]

        # Call parent to get the base payload
        payload = super()._get_request_payload(request_messages, stop=stop, **kwargs)

        moonshot_k31 = _is_moonshot_k31_request(self.api_base, payload)
        if moonshot_k31:
            _normalize_moonshot_k31_payload(payload)

        request_thinking_enabled = moonshot_k31 or _thinking_enabled(
            payload,
            kwargs,
            {"extra_body": getattr(self, "extra_body", None)},
        )
        thinking_gone = any(isinstance(message, AIMessage) and message.additional_kwargs.get(THINKING_GONE_KEY) for message in request_messages)
        restore_assistant_payloads(
            payload.get("messages", []),
            request_messages,
            lambda payload_msg, orig_msg: _restore_deepseek_assistant_payload(
                payload_msg,
                orig_msg,
                thinking_enabled=request_thinking_enabled,
                thinking_gone=thinking_gone,
            ),
        )

        return payload

    def _create_chat_result(
        self,
        response: dict | openai.BaseModel,
        generation_info: dict | None = None,
    ) -> ChatResult:
        """Preserve Moonshot's ``cache_write_tokens`` in the usage metadata.

        The locked ``langchain-openai==1.2.1`` conversion reads
        ``prompt_tokens_details.cached_tokens`` (mapped to ``cache_read``) but
        not ``cache_write_tokens``, so providers such as Kimi K3.1 lose their
        cache-creation count before it reaches the usage journal (#7426).
        Restore it as ``input_token_details["cache_creation"]`` from the raw
        SDK response.
        """
        result = super()._create_chat_result(response, generation_info)

        if not isinstance(response, openai.BaseModel):
            return result
        prompt_details = getattr(getattr(response, "usage", None), "prompt_tokens_details", None)
        cache_write_tokens = getattr(prompt_details, "cache_write_tokens", None)
        if cache_write_tokens is None:
            return result
        for generation in result.generations:
            usage = getattr(generation.message, "usage_metadata", None)
            if not usage:
                continue
            input_details = usage.setdefault("input_token_details", {})
            input_details["cache_creation"] = cache_write_tokens
        return result

    def _stream(self, *args: Any, **kwargs: Any) -> Iterator[ChatGenerationChunk]:
        usage = _StreamUsage()
        with closing(super()._stream(*args, **kwargs)) as chunks:
            while True:
                # The parent converts the chunk before callbacks. Restore the
                # context before yielding so another iterator can run here.
                with usage.bind():
                    chunk = next(chunks, None)
                if chunk is None:
                    return
                yield chunk

    async def _astream(self, *args: Any, **kwargs: Any) -> AsyncIterator[ChatGenerationChunk]:
        usage = _StreamUsage()
        async with aclosing(super()._astream(*args, **kwargs)) as chunks:
            while True:
                with usage.bind():
                    chunk = await anext(chunks, None)
                if chunk is None:
                    return
                yield chunk

    def _convert_chunk_to_generation_chunk(
        self,
        chunk: dict,
        default_chunk_class: type,
        base_generation_info: dict | None,
    ) -> ChatGenerationChunk | None:
        """Preserve cache writes and normalize running totals before callbacks."""
        generation_chunk = super()._convert_chunk_to_generation_chunk(
            chunk,
            default_chunk_class,
            base_generation_info,
        )
        if generation_chunk is None or not isinstance(generation_chunk.message, AIMessageChunk):
            return generation_chunk
        message = generation_chunk.message
        usage = message.usage_metadata
        if not usage:
            return generation_chunk
        prompt_details = ((chunk or {}).get("usage") or {}).get("prompt_tokens_details") or {}
        cache_write_tokens = prompt_details.get("cache_write_tokens")
        if cache_write_tokens is not None:
            usage.setdefault("input_token_details", {})["cache_creation"] = cache_write_tokens
        stream_usage = _active_stream_usage.get()
        if stream_usage is not None:
            message.usage_metadata = stream_usage.delta(usage)
        return generation_chunk
