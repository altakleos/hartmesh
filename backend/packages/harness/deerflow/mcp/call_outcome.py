"""What a failed ``tools/call`` means for whoever may repeat it.

A lost connection says nothing about the action: the service may have done it
and only the answer is missing. A call counts as not sent only if no connection
came about.
"""

from __future__ import annotations

import anyio
import httpx
from mcp.shared.exceptions import McpError
from mcp.types import CONNECTION_CLOSED

_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.ProxyError, httpx.UnsupportedProtocol, httpx.LocalProtocolError)
_LOST = (httpx.TransportError, httpx.DecodingError, OSError, anyio.ClosedResourceError, anyio.BrokenResourceError, anyio.EndOfStream)
# What the protocol library calls a session that the service no longer knows. A service's own codes are negative.
_SESSION_LOST = 32600


class CallOutcomeUnknown(RuntimeError):
    """The call may have reached the service, and nobody knows what became of it. ``guidance`` is told to the model."""

    guidance = "The outside action could not be confirmed. Check the service before repeating it."

    def __init__(self) -> None:
        super().__init__(self.guidance)


class CallTimedOut(CallOutcomeUnknown, TimeoutError):
    """The same, because no answer came in time."""

    guidance = "The outside service took too long. Check whether the action completed before repeating it."


def _parts(failure: BaseException) -> list[BaseException]:
    return [part for child in failure.exceptions for part in _parts(child)] if isinstance(failure, BaseExceptionGroup) else [failure]


def _lost(failure: BaseException) -> bool:
    from deerflow.mcp.stateless_http import NotAnAnswer

    if isinstance(failure, httpx.HTTPStatusError):
        return failure.response.status_code >= 500 or failure.response.status_code == 408
    if isinstance(failure, McpError):
        return failure.error.code == _SESSION_LOST or (failure.error.code, failure.error.message) == (CONNECTION_CLOSED, "Connection closed")
    return isinstance(failure, (*_LOST, NotAnAnswer)) and not isinstance(failure, _NOT_SENT)


def unknown_outcome(failure: BaseException) -> CallOutcomeUnknown | None:
    """What to raise for this failure of a call that was handed over, or ``None`` if the failure itself says what happened."""
    parts = _parts(failure)
    if not any(_lost(part) for part in parts):
        return None
    return CallTimedOut() if any(isinstance(part, TimeoutError | httpx.TimeoutException) for part in parts) else CallOutcomeUnknown()
