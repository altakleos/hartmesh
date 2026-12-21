"""OpenAI-compatible adapters that preserve structured response failures."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import aclosing
from typing import Any
from urllib.parse import urlsplit

from langchain_core.language_models import LanguageModelInput
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_openai import ChatOpenAI
from pydantic import PrivateAttr, TypeAdapter, ValidationError

from deerflow.models.response_errors import EmptyModelResponseError
from deerflow.models.sampling import SamplingFilter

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


class OpenAIEmptyChoicesMixin(SamplingFilter):
    """Raise a typed error before LangChain indexes an empty choices list."""

    def _create_chat_result(self, response: Any, generation_info: dict | None = None) -> ChatResult:
        choices = response.get("choices") if isinstance(response, dict) else getattr(response, "choices", None)
        if isinstance(choices, (list, tuple)) and not choices:
            raise EmptyModelResponseError("Model returned an HTTP-success response with an empty choices list")
        return super()._create_chat_result(response, generation_info=generation_info)


class GuardedChatOpenAI(OpenAIEmptyChoicesMixin, ChatOpenAI):
    """ChatOpenAI with typed handling for valid HTTP responses with no choices."""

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
