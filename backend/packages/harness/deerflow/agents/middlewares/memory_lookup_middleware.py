"""Give a run's model what the run looked up, and save only that it looked.

Outside ``ModelContentCompatibilityMiddleware`` and ``ContextBudgetMiddleware``, so that
both work on what is really sent. Everything further out, the state and the hooks after
the model get the message without the question (``agents/memory/lookups.py``).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any, override

from langchain.agents import AgentState
from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ExtendedModelResponse, ModelCallResult, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage

from deerflow.agents.memory.lookups import RunLookups, run_lookups, without_lookups


class MemoryLookupMiddleware(AgentMiddleware[AgentState]):
    """Always in the lead chain: a conversation can hold lookups of a mode that is no longer in use."""

    @override
    def wrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelCallResult:
        lookups = run_lookups(request.runtime)
        return _saved(lookups, handler(_given(lookups, request)))

    @override
    async def awrap_model_call(self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelCallResult:
        lookups = run_lookups(request.runtime)
        return _saved(lookups, await handler(_given(lookups, request)))


def _given(lookups: RunLookups | None, request: ModelRequest) -> ModelRequest:
    if lookups is None:
        messages = without_lookups(request.messages)
    else:
        lookups.know(request.tools)
        messages = lookups.restore(request.messages)
        if (tools := lookups.still_offered(request.tools)) is not request.tools:
            request = request.override(tools=tools)
    return request if messages is request.messages else request.override(messages=messages)


def _saved(lookups: RunLookups | None, response: Any) -> Any:
    if lookups is None:
        return response
    if isinstance(response, ExtendedModelResponse):
        return replace(response, model_response=_saved(lookups, response.model_response))
    if isinstance(response, AIMessage):
        return lookups.take(response)
    result = [lookups.take(message) if isinstance(message, AIMessage) else message for message in response.result]
    return response if all(one is other for one, other in zip(result, response.result, strict=True)) else replace(response, result=result)
