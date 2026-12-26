"""What a failed ``tools/call`` means for whoever may repeat it.

Once a call was handed over, a failure says nothing about the action: the
service may have done it, and only the answer is missing or cannot be read.
So every failure means "unknown", also one that nobody thought of. The
exceptions are named here: the service refused, or nothing left.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.shared.exceptions import McpError

from deerflow.mcp.discovery_errors import EndpointAddressRefused, InvalidCredentialHeader

_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.ProxyError, httpx.UnsupportedProtocol, httpx.LocalProtocolError, EndpointAddressRefused, InvalidCredentialHeader)
# What the protocol library says itself, in the service's name: the session is gone, or no answer came in time.
_LIBRARY_CODES = (32600, 408)


class CallOutcomeUnknown(RuntimeError):
    """The call may have reached the service, and nobody knows what became of it. ``guidance`` is told to the model."""

    guidance = "The outside action could not be confirmed. Check the service before repeating it."

    def __init__(self) -> None:
        super().__init__(self.guidance)


class CallTimedOut(CallOutcomeUnknown, TimeoutError):
    """The same, because no answer came in time."""

    guidance = "The outside service took too long. Check whether the action completed before repeating it."


@dataclass
class Requests:
    """What the HTTP clients of one call were given to send."""

    any: bool = False
    call: bool = False

    async def _note(self, request: httpx.Request) -> None:
        self.any = True
        self.call = self.call or b'"tools/call"' in request.content

    def watched(self, connection: dict[str, Any]) -> dict[str, Any]:
        factory = connection.get("httpx_client_factory") or create_mcp_http_client

        def build(*args: Any, **options: Any) -> httpx.AsyncClient:
            client = factory(*args, **options)
            client.event_hooks["request"].append(self._note)
            return client

        return {**connection, "httpx_client_factory": build}

    def left_nothing(self, failure: BaseException) -> bool:
        """Whether it is certain that the call did not leave: the requests before it failed, or no connection came about."""
        return (self.any and not self.call) or all(_not_sent(part) for part in _parts(failure))

    def outcome(self, failure: BaseException) -> Exception | None:
        """What to raise for this failure of a call that was handed over, or ``None`` if the failure itself says what happened."""
        unknown = unknown_outcome(failure)
        if unknown is not None and self.left_nothing(failure):
            return httpx.ConnectError("The connection was lost before the call left")
        return unknown


def _parts(failure: BaseException) -> list[BaseException]:
    return [part for child in failure.exceptions for part in _parts(child)] if isinstance(failure, BaseExceptionGroup) else [failure]


def _not_sent(failure: BaseException) -> bool:
    from deerflow.mcp.stateless_http import HeaderAnnotationError

    return isinstance(failure, (*_NOT_SENT, HeaderAnnotationError))


def _refused(failure: BaseException) -> bool:
    if isinstance(failure, httpx.HTTPStatusError):
        return 400 <= failure.response.status_code < 500 and failure.response.status_code != 408
    return isinstance(failure, McpError) and failure.error.code not in _LIBRARY_CODES and failure.error.message != "Connection closed"


def unknown_outcome(failure: BaseException) -> CallOutcomeUnknown | None:
    """For a failure after the call left; ``None`` if the service refused or no connection came about."""
    parts = _parts(failure)
    if all(_not_sent(part) or _refused(part) for part in parts):
        return None
    late = any(isinstance(part, TimeoutError | httpx.TimeoutException) or (isinstance(part, McpError) and part.error.code == 408) for part in parts)
    return CallTimedOut() if late else CallOutcomeUnknown()
