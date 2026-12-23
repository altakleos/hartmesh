"""Keep the outbound model request inside the model's declared context window.

Compaction (``DeerFlowSummarizationMiddleware``) is the primary way history
shrinks, but it is an LLM call: it can be skipped, fail, or sit in the
chunk-limit cooldown. Nothing else bounds the assembled request today, so a
thread that outgrew the window keeps failing with a provider 400. This guard is
the backstop for those turns.

It runs at the model-call boundary and edits the request copy only. The stored
thread state, checkpoints and memory are untouched; when the request already
fits, the guard does nothing. It requires a declared window (``context_window``
on the model entry, attached to the model profile as ``max_input_tokens``);
without one there is no budget to enforce, and the overflow recovery in
``LLMErrorHandlingMiddleware`` still covers the provider rejection.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, override

from langchain.agents import AgentState
from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ModelCallResult, ModelRequest, ModelResponse
from langchain_core.messages import SystemMessage
from langchain_core.messages.utils import count_tokens_approximately

from deerflow.agents.middlewares.context_window import CONTEXT_TRIM_POLICY, replace_request_messages, trim_messages_to_budget

logger = logging.getLogger(__name__)

# Share of the window kept free for the completion and provider framing when the
# model entry does not declare an output cap. Provider rejects in the field are
# reported in total tokens, so the guard budgets against the same total.
_DEFAULT_OUTPUT_RESERVE_RATIO = 0.1
_MIN_OUTPUT_RESERVE_TOKENS = 1024


@dataclass
class AttemptBudget:
    """Share the physical request with the enclosing retry loop for this attempt only."""

    retry_target: int | None = None
    outbound: Any = None

    @contextmanager
    def capture(self) -> Iterator[None]:
        self.outbound = None
        token = _attempt.set(self)
        try:
            yield
        finally:
            _attempt.reset(token)


_attempt: ContextVar[AttemptBudget | None] = ContextVar("model_attempt_budget", default=None)


class ContextBudgetMiddleware(AgentMiddleware[AgentState]):
    """Trim the request copy when it would exceed the model's context window."""

    def __init__(self, max_input_tokens: int | None = None, *, output_reserve_tokens: int | None = None, fallback_models: Sequence[Any] = ()) -> None:
        super().__init__()
        self._fallback_models = tuple(fallback_models)
        self._max_input_tokens = max_input_tokens if type(max_input_tokens) is int and max_input_tokens > 0 else None
        self._output_reserve_tokens = output_reserve_tokens if type(output_reserve_tokens) is int and output_reserve_tokens > 0 else None

    @classmethod
    def from_model_config(cls, model_config: Any, *, fallback_models: Sequence[Any] = ()) -> ContextBudgetMiddleware:
        window = getattr(model_config, "context_window", None)
        output_cap = getattr(model_config, "max_tokens", None)
        return cls(window, output_reserve_tokens=output_cap, fallback_models=fallback_models)

    def release_policy_parameters(self) -> dict[str, object]:
        return {
            "context_trim_policy": CONTEXT_TRIM_POLICY,
            "max_input_tokens": self._max_input_tokens,
            "output_reserve_tokens": self._output_reserve_tokens,
            "default_output_reserve_ratio": _DEFAULT_OUTPUT_RESERVE_RATIO,
            "min_output_reserve_tokens": _MIN_OUTPUT_RESERVE_TOKENS,
        }

    def _budget_for(self, request: ModelRequest) -> int | None:
        window = self._max_input_tokens
        output_cap = self._output_reserve_tokens
        for fallback in self._fallback_models:
            if getattr(fallback, "model", None) is getattr(request, "model", None):
                window = getattr(fallback, "context_window", None)
                output_cap = getattr(fallback, "output_cap", None)
                break
        if type(window) is not int or window <= 0:
            window = None
            profile = getattr(getattr(request, "model", None), "profile", None)
            declared = profile.get("max_input_tokens") if isinstance(profile, dict) else None
            if type(declared) is int and declared > 0:
                window = declared
        if window is None:
            return None
        reserve = output_cap if type(output_cap) is int and output_cap > 0 else max(_MIN_OUTPUT_RESERVE_TOKENS, int(window * _DEFAULT_OUTPUT_RESERVE_RATIO))
        return max(1, window - reserve)

    def _bounded_request(self, request: ModelRequest) -> ModelRequest:
        messages = getattr(request, "messages", None)
        if not isinstance(messages, list) or not messages:
            return request
        budget = self._budget_for(request)
        attempt = _attempt.get()
        if attempt and attempt.retry_target is not None:
            budget = min(budget, attempt.retry_target) if budget else attempt.retry_target
        if budget is None:
            return request
        system_message = getattr(request, "system_message", None)
        system_tokens = count_tokens_approximately([system_message]) if isinstance(system_message, SystemMessage) else 0
        total = count_tokens_approximately(list(messages)) + system_tokens
        if total <= budget:
            return request
        message_budget = budget - system_tokens
        if message_budget <= 0:
            logger.warning(
                "Request exceeds the model context window and the system message alone fills the budget: tokens=%d budget=%d system=%d",
                total,
                budget,
                system_tokens,
            )
            return request
        trimmed = trim_messages_to_budget(messages, target_tokens=message_budget)
        if trimmed is None:
            logger.warning(
                "Request exceeds the model context window and cannot be trimmed without dropping the active turn: tokens=%d budget=%d",
                total,
                budget,
            )
            return request
        logger.warning(
            "Request trimmed to fit the model context window: tokens=%d budget=%d messages=%d->%d",
            total,
            budget,
            len(messages),
            len(trimmed),
        )
        return replace_request_messages(request, trimmed) or request

    def bound_request(self, request: ModelRequest) -> ModelRequest:
        """Apply this guard's budget to one request copy.

        Rebinding uses the same trim as the final request guard. The latter
        also sizes content injected between the model switch and dispatch.
        """
        outbound = self._bounded_request(request)
        if (attempt := _attempt.get()) is not None:
            attempt.outbound = outbound
        return outbound

    @override
    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], ModelResponse],
    ) -> ModelCallResult:
        return handler(self.bound_request(request))

    @override
    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ) -> ModelCallResult:
        return await handler(self.bound_request(request))
