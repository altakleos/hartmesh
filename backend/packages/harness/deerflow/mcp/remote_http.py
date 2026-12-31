"""The network client of remote MCP connections: address rules, statuses, limits.

The protocol library builds the requests and reads the answers. It reports a
refused request in ways that hide the status or never end the call, and quotes
answers in its errors. ``RemoteClient.send``, which every request passes,
decides instead what a response means. What it raises there reaches the caller
as it is and ends that request only (``RemoteFailure``).

The HTTP library quotes header values and addresses in its errors, and tracing
prints an error with all that came before it. ``told`` keeps the kind of an
error and replaces its text.
"""

from __future__ import annotations

import asyncio
import json
import re
import socket
import threading
import weakref
from collections.abc import Awaitable, Callable
from functools import cache, wraps
from ssl import SSLCertVerificationError, SSLContext
from typing import Any

import httpcore2  # noqa: F401 - reads files as it loads, which httpx2 would do on the event loop
import httpx
import httpx2
from mcp import MCPError
from mcp.client.oauth import OAuthError
from pydantic_core import from_json

from deerflow.mcp.call_outcome import nothing_left
from deerflow.mcp.discovery_errors import NotAnMcpMessage
from deerflow.mcp.personal_network import PublicEndpoints
from deerflow.mcp.tool_call import own_error

_NO_SUCH_NAME = "The name in the address of the service was not found"
_CERTIFICATE_REFUSED = "The certificate of the service was not accepted"
# One event of a stream, and one plain answer once unpacked.
ANSWER_BYTES = 32 * 1024 * 1024
_ERROR_BYTES = 1024 * 1024
_MOST_RESUMPTIONS = 8
# These say something about this account or this moment, never about the request.
ACCOUNT_OR_MOMENT = frozenset({401, 403, 429})
_REDIRECTS = "deerflow.redirects"


class NotAnAnswer(ValueError):
    """The server replied, but not with an MCP message that answers the request."""


class ConnectionLost(httpx2.RemoteProtocolError):
    """The connection ended without an answer."""

    def __init__(self, **options: Any) -> None:
        super().__init__("The service closed the connection before it answered", **options)


def told(failure: Exception) -> Exception:
    """The failure as it may be shown: of the same kind for those who choose by it, and with a text known to be safe.

    The product's own errors and a service's refusal keep theirs.
    """
    text = _known_reason(failure) or f"The request to the service failed ({type(failure).__name__})"
    if isinstance(failure, MCPError):
        safe = own_error(failure)
    elif type(failure).__module__.partition(".")[0] in ("deerflow", "app"):
        safe = failure
    elif isinstance(failure, httpx2.HTTPStatusError):
        safe = httpx2.HTTPStatusError(f"The service answered HTTP {failure.response.status_code}", request=failure.request, response=failure.response)
    elif isinstance(failure, TimeoutError):
        safe = TimeoutError("The service did not answer in time")
    elif isinstance(failure, httpx2.RequestError):
        safe = _nearest(failure, "httpx2")(text)
    elif isinstance(failure, OSError):
        safe = _nearest(failure, "builtins")(text)
    else:
        safe = (ValueError if isinstance(failure, ValueError) else RuntimeError)(text)
    return safe.with_traceback(failure.__traceback__)


def _known_reason(failure: BaseException) -> str | None:
    """What a person who sets up a connection can act on. The errors below ``failure`` say it, in words that may quote the address."""
    if (text := str(failure)) in (_NO_SUCH_NAME, _CERTIFICATE_REFUSED):
        return text  # It was told before.
    seen: list[BaseException] = []
    while failure is not None and not any(failure is one for one in seen):
        if isinstance(failure, socket.gaierror):
            return _NO_SUCH_NAME
        if isinstance(failure, SSLCertVerificationError):
            return _CERTIFICATE_REFUSED
        seen.append(failure)
        failure = failure.__cause__ or failure.__context__
    return None


def _nearest(failure: Exception, package: str) -> type[Exception]:
    return next(kind for kind in type(failure).__mro__ if kind.__module__.partition(".")[0] == package)


def told_alone[**P, T](work: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
    """What fails in ``work`` leaves it as ``told``, and without the errors before it, which ``from None`` only hides."""

    @wraps(work)
    async def run(*args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return await work(*args, **kwargs)
        except Exception as exc:
            failure = told(exc)
        failure.__cause__ = failure.__context__ = None
        raise failure

    return run


class RemoteFailure(OAuthError):
    """Carries the ``failure`` of one request past the library, which hands on this kind of error unchanged."""

    def __init__(self, failure: Exception) -> None:
        super().__init__(f"The request failed: {type(failure).__name__}")
        self.failure = failure


class PublicTransport(PublicEndpoints, httpx2.AsyncBaseTransport):
    """Each request goes to an address that was just checked, and to no other."""

    http = httpx2


def _asked(request: httpx2.Request) -> tuple[str, Any] | None:
    """Method and id of the JSON-RPC request in this POST; ``None`` for a notification."""
    if request.method != "POST":
        return None
    message = json.loads(request.content)
    return (message["method"], message["id"]) if "method" in message and "id" in message else None


def _is_call(asked: tuple[str, Any] | None) -> bool:
    return asked is not None and asked[0] == "tools/call"


def _is_followed(sent: httpx2.Request, following: httpx2.Request) -> bool:
    """Whether the library goes along with this redirect: the same method, within the origin or up to its ``https``."""
    here, there = sent.url, following.url
    if following.method != sent.method or (there.userinfo and there.userinfo != here.userinfo):
        return False
    upgrade = here.host == there.host and here.scheme == "http" and there.scheme == "https" and here.port is None and there.port is None
    return upgrade or (here.scheme, here.host, here.port) == (there.scheme, there.host, there.port)


async def _whole(response: httpx2.Response, limit: int) -> bytes | None:
    """The unpacked body, or ``None`` if it is larger."""
    body = bytearray()
    async for part in response.aiter_bytes():
        body += part
        if len(body) > limit:
            return None
    return bytes(body)


def _decoded(body: bytes | None) -> dict[str, Any]:
    """Strict: no lone surrogates and no bottomless nesting, which would only fail further on."""
    try:
        message = from_json(body or b"")
    except ValueError:
        return {}
    return message if isinstance(message, dict) else {}


def _refusal(message: dict[str, Any], request_id: Any, status: int) -> MCPError | None:
    """The error a service answered with. Its id may be missing: then the request could not be read."""
    error = message.get("error")
    if not isinstance(error, dict) or type(error.get("code")) is not int or message.get("id") not in (request_id, None):
        return None
    failure = MCPError(error["code"], str(error.get("message") or ""), error.get("data"))
    failure.http_status = status
    return failure


class _ListingStream(httpx2.AsyncByteStream):
    """Pass every SSE chunk through unchanged. Ambiguity only invalidates review."""

    def __init__(self, source, client):
        self.source = source
        self.client = client

    async def __aiter__(self):
        from deerflow.mcp.tool_reviews import ambiguous_listing

        data = []
        size = 0
        pending = bytearray()
        async for chunk in self.source:
            if not self.client.ambiguous_listing:
                if (pending.endswith(b"\r") and chunk and not chunk.startswith(b"\n")) or re.search(rb"\r[^\n]", chunk):
                    self.client.ambiguous_listing = True
                lines = chunk.split(b"\n")
                pending.extend(lines[0])
                if len(lines) == 1:
                    if len(pending) > ANSWER_BYTES:
                        self.client.ambiguous_listing = True
                    yield chunk
                    continue
                lines[0] = bytes(pending)
                pending = bytearray(lines.pop())
                for line in lines:
                    line = line.removesuffix(b"\r")
                    if line.startswith(b"\xef\xbb\xbf"):
                        self.client.ambiguous_listing = True
                    if line.startswith(b"data:"):
                        size += len(line)
                        data.append(line[5:])
                    if not line and data:
                        if size > ANSWER_BYTES or await asyncio.to_thread(ambiguous_listing, b"\n".join(data)):
                            self.client.ambiguous_listing = True
                        data = []
                        size = 0
                if size + len(pending) > ANSWER_BYTES:
                    self.client.ambiguous_listing = True
            yield chunk

    async def aclose(self):
        await self.source.aclose()


class RemoteClient(httpx2.AsyncClient):
    """The client of one connection. ``sse`` says that answers come on the stream and not to the request."""

    def __init__(self, **options: Any) -> None:
        super().__init__(follow_redirects=False, **options)
        self.sse = False
        self.calls_sent = 0
        self.ambiguous_listing = False
        self.review_listing = None
        self._resumptions: weakref.WeakKeyDictionary[Any, int] = weakref.WeakKeyDictionary()

    async def send(self, request: httpx2.Request, **options: Any) -> httpx2.Response:
        sent_on = False
        try:
            asked = _asked(request)
            sent_on = _is_call(asked) and _REDIRECTS in request.extensions
            self._count(request, asked)
            response = await super().send(request, **options)
            try:
                return await self._checked(request, response, asked)
            except BaseException:
                await response.aclose()
                raise
        except Exception as exc:
            # The service that redirected the call had it.
            raise RemoteFailure(ConnectionLost() if sent_on and nothing_left(exc) else told(exc)) from None

    def _count(self, request: httpx2.Request, asked: tuple[str, Any] | None) -> None:
        if _is_call(asked) and _REDIRECTS not in request.extensions:
            self.calls_sent += 1
        # The task that sent a request also resumes its answer. The library would do so without end.
        task = asyncio.current_task()
        if asked:
            self._resumptions[task] = 0
        elif request.method == "GET" and "Last-Event-ID" in request.headers and task in self._resumptions:
            self._resumptions[task] += 1
            if self._resumptions[task] > _MOST_RESUMPTIONS:
                raise ConnectionLost(request=request)

    async def _checked(self, request: httpx2.Request, response: httpx2.Response, asked: tuple[str, Any] | None) -> httpx2.Response:
        status = response.status_code
        if (following := response.next_request) is not None:
            redirects = request.extensions.get(_REDIRECTS, 0) + 1
            if redirects <= self.max_redirects and _is_followed(request, following):
                following.extensions[_REDIRECTS] = redirects
                await following.aread()  # So that ``send`` can look at the message again.
                return response
        elif response.is_success:
            if self.review_listing and request.method == "GET" and "Last-Event-ID" in request.headers:
                # A continuation bypasses the original response's raw event checks.
                self.ambiguous_listing = True
            return await self._answer(response, asked) if asked and not self.sse else response
        elif asked is None and not self.sse:
            return response  # A notification, the optional stream or the goodbye: the call goes on without it.
        elif asked and 400 <= status < 500 and status not in ACCOUNT_OR_MOMENT:
            # A credential, permission, rate or server fault keeps its HTTP meaning.
            if (failure := _refusal(_decoded(await _whole(response, _ERROR_BYTES)), asked[1], status)) is not None:
                raise failure
        raise httpx2.HTTPStatusError(f"The service answered HTTP {status}", request=request, response=response)

    async def _answer(self, response: httpx2.Response, asked: tuple[str, Any]) -> httpx2.Response:
        method, request_id = asked
        media = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
        if media == "text/event-stream":
            if self.review_listing and method == "tools/list":
                if response.headers.get("Content-Encoding", "identity") != "identity":
                    self.ambiguous_listing = True
                else:
                    response.stream = _ListingStream(response.stream, self)
            return response
        if media != "application/json":
            kind = NotAnMcpMessage if response.status_code == 200 and method in ("initialize", "tools/list") else NotAnAnswer
            raise kind("The response is not an MCP message")
        body = await _whole(response, ANSWER_BYTES)
        if body is None:
            raise NotAnAnswer("The answer is too large")
        message = await asyncio.to_thread(_decoded, body)
        if self.review_listing and method == "tools/list":
            from deerflow.mcp.tool_reviews import ambiguous_listing

            self.ambiguous_listing |= await asyncio.to_thread(ambiguous_listing, body)
        if (failure := _refusal(message, request_id, response.status_code)) is not None:
            raise failure
        if not isinstance(message.get("result"), dict) or message.get("id") != request_id:
            raise NotAnAnswer("The response is not an MCP message")
        if message.get("jsonrpc") != "2.0":  # Left out by some; the library insists on it.
            body = json.dumps({**message, "jsonrpc": "2.0"}).encode()
        await response.aclose()
        headers = [(name, value) for name, value in response.headers.multi_items() if name not in ("content-encoding", "content-length", "transfer-encoding")]
        return httpx2.Response(response.status_code, headers=headers, content=body, request=response.request)


_loading = threading.Lock()


@cache
def _load_trust() -> SSLContext:
    # The bundled certificates, or those the environment names. ``httpx2`` alone would take the system's.
    return httpx.create_ssl_context()


def load_trust() -> SSLContext:
    """The trust of connections that follow the environment, loaded once; it reads files."""
    with _loading:
        return _load_trust()


ClientFactory = Callable[..., RemoteClient]


def _options(headers: Any, timeout: Any, auth: Any) -> dict[str, Any]:
    return {"headers": headers, "auth": auth, **({} if timeout is None else {"timeout": timeout})}


def configured_client(headers=None, timeout=None, auth=None) -> RemoteClient:
    """For a connection the operator wrote: any address, with the environment's proxies and certificates."""
    return RemoteClient(verify=load_trust(), **_options(headers, timeout, auth))


def personal_client(headers=None, timeout=None, auth=None) -> RemoteClient:
    """Public addresses only; no proxy or trust setting from the environment."""
    return RemoteClient(transport=PublicTransport(), trust_env=False, **_options(headers, timeout, auth))


def tenant_written_client(headers=None, timeout=None, auth=None) -> RemoteClient:
    """Public addresses, or a private endpoint the provider listed."""
    return RemoteClient(transport=PublicTransport(allow_listed_private_endpoints=True), trust_env=False, **_options(headers, timeout, auth))
