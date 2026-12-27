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
from functools import wraps

import httpx
import httpx2

from deerflow.mcp.discovery_errors import EndpointAddressRefused, InvalidCredentialHeader
from deerflow.mcp.service_questions import ConnectionChangedError, ServiceAsksFirst, ServiceQuestionExpired
from deerflow.mcp.tool_call import McpError

_NOT_SENT = (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout, httpx2.ProxyError, httpx2.UnsupportedProtocol, httpx2.LocalProtocolError, EndpointAddressRefused, InvalidCredentialHeader)


class CallOutcomeUnknown(RuntimeError):
    """The call may have reached the service, and nobody knows what became of it. ``guidance`` is told to the model."""

    guidance = "The outside action could not be confirmed. Check the service before repeating it."

    def __init__(self) -> None:
        super().__init__(self.guidance)


class CallTimedOut(CallOutcomeUnknown, TimeoutError):
    """The same, because no answer came in time."""

    guidance = "The outside service took too long. Check whether the action completed before repeating it."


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
        if _open(earlier, exc) and not isinstance(exc, CallOutcomeUnknown) and all(isinstance(part, httpx.HTTPError | httpx2.HTTPError | OSError) for part in _parts(exc)):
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
    from deerflow.mcp.wire import HeaderAnnotationError

    return isinstance(failure, (*_NOT_SENT, HeaderAnnotationError))


def _refused(failure: BaseException) -> bool:
    if isinstance(failure, httpx2.HTTPStatusError):
        status = failure.response.status_code
        # 404 to a request of a session: the service no longer knows the session.
        return 400 <= status < 500 and status != 408 and not (status == 404 and "mcp-session-id" in failure.request.headers)
    return isinstance(failure, McpError)


def unknown_outcome(failure: BaseException) -> CallOutcomeUnknown | None:
    """For a failure after the call left; ``None`` if the service refused or no connection came about."""
    parts = _parts(failure)
    if all(_not_sent(part) or _refused(part) for part in parts):
        return None
    late = any(isinstance(part, TimeoutError | httpx2.TimeoutException) for part in parts)
    return CallTimedOut() if late else CallOutcomeUnknown()


def nothing_left(failure: BaseException) -> bool:
    """Whether no connection came about for this one request."""
    return all(_not_sent(part) for part in _parts(failure))


def outcome(failure: BaseException, calls_sent: int) -> Exception | None:
    """What to raise for this failure of a call that was handed over, or ``None`` if the failure itself says what happened.

    ``calls_sent`` is how often the HTTP client was given the call.
    """
    unknown = unknown_outcome(failure)
    if unknown is not None and not calls_sent:
        return httpx2.ConnectError("The connection was lost before the call left")
    return unknown
