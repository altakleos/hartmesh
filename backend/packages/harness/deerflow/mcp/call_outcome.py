"""What a failed ``tools/call`` means for whoever may repeat it.

Once a call was handed over, a failure says nothing about the action: the
service may have done it, and only the answer is missing or cannot be read.
So every failure means "unknown", also one that nobody thought of. The
exceptions are named here: the service refused, or nothing left.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from typing import Any

import httpx
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.shared.exceptions import McpError

from deerflow.mcp.discovery_errors import EndpointAddressRefused, InvalidCredentialHeader
from deerflow.mcp.service_questions import ConnectionChangedError, ServiceAsksFirst, ServiceQuestionExpired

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
    """What the HTTP clients of one attempt were given to send."""

    any: bool = False
    calls: int = 0  # Above one, a redirect was followed: the call had arrived before.

    async def _note(self, request: httpx.Request) -> None:
        self.any = True
        try:
            self.calls += b'"tools/call"' in request.content
        except Exception:  # Not to be read, as after a redirect. It may have been the call, and noting must not stop it.
            self.calls += 1

    def watched(self, connection: dict[str, Any]) -> dict[str, Any]:
        factory = connection.get("httpx_client_factory") or create_mcp_http_client

        def build(*args: Any, **options: Any) -> httpx.AsyncClient:
            client = factory(*args, **options)
            client.event_hooks["request"].append(self._note)
            return client

        return {**connection, "httpx_client_factory": build}

    def outcome(self, failure: BaseException) -> Exception | None:
        """What to raise for this failure of a call that was handed over, or ``None`` if the failure itself says what happened."""
        unknown = unknown_outcome(failure)
        if unknown is not None:
            return httpx.ConnectError("The connection was lost before the call left") if self.any and not self.calls else unknown
        return CallOutcomeUnknown() if self.calls > 1 and any(_not_sent(part) for part in _parts(failure)) else None


# One call by the model, or by a durable task. An operator's interceptor may send it more than once.
# Its earlier attempts: ``False`` for one that ended with an error in the protocol, which can follow a half-done action.
_may_have_acted: ContextVar[list[bool] | None] = ContextVar("deerflow_mcp_may_have_acted", default=None)


def _open(earlier: list[bool], failure: BaseException) -> bool:
    """Whether an earlier attempt leaves the outcome open. After an error in the protocol, a clear refusal still says what it says."""
    return any(earlier) or (bool(earlier) and not all(_refused(part) for part in _parts(failure)))


@asynccontextmanager
async def one_tool_call():
    """Around all interceptors. Once an attempt may have acted, no later failure of a connection says that nothing was sent."""
    earlier: list[bool] = []
    token = _may_have_acted.set(earlier)
    try:
        yield
    except Exception as exc:
        # Also a connection of an interceptor's own, to another place.
        if _open(earlier, exc) and not isinstance(exc, CallOutcomeUnknown) and all(isinstance(part, httpx.HTTPError | OSError) for part in _parts(exc)):
            raise CallOutcomeUnknown from None
        raise
    finally:
        _may_have_acted.reset(token)


def one_attempt[**P, T](send: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
    """For what sends a call: remembers whether it may have acted, and gives a later attempt no other outcome than that."""

    @wraps(send)
    async def attempt(*args: P.args, **options: P.kwargs) -> T:
        earlier = _may_have_acted.get()
        earlier = [] if earlier is None else earlier
        try:
            answer = await send(*args, **options)
        except (ServiceAsksFirst, ServiceQuestionExpired, ConnectionChangedError):
            raise
        except CallOutcomeUnknown:
            earlier.append(True)
            raise
        except Exception as exc:
            if _open(earlier, exc):
                raise CallOutcomeUnknown from None
            if any(isinstance(part, McpError) for part in _parts(exc)):
                earlier.append(False)
            raise
        except BaseException:
            earlier.append(True)
            raise
        earlier.append(True)
        return answer

    return attempt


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
