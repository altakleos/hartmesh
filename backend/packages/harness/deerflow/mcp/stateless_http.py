"""MCP over HTTP without a handshake (revision ``2026-07-28``), and how to tell who takes it.

Up to ``2025-11-25``, client and server settle on a version in ``initialize``.
Since ``2026-07-28`` every request stands alone: ``params._meta`` names version,
client and capabilities, and headers repeat version, method and tool name.
Servers that take either form answer 400 to a request with parts of each.

``ask`` sends ``server/discover`` and ``forms`` remembers the outcome per
address, in this process. Real work is no test, because an older server may act
on a request that it only half understands. The rules:

- Only a version list with ``STATELESS_VERSION`` means stateless. Everything else
  means the handshake: for long after a clear no, for a while after an answer
  that settles nothing, and just this once where no server was reached or the
  sign-in was refused.
- What is remembered yields to what happens. A server that refuses the stateless
  form gets the handshake for a while; one that refuses the handshake is asked
  again (``remote_calls``).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import re
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass
from threading import Lock
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from mcp import types
from mcp.shared._httpx_utils import create_mcp_http_client, stream_within_origin
from mcp.shared.exceptions import McpError
from pydantic_core import from_json

logger = logging.getLogger(__name__)

STATELESS_VERSION = "2026-07-28"
ASK_SECONDS = 3.0
CLEAR_SECONDS = 3600.0
UNCLEAR_SECONDS = 600.0

_UNSUPPORTED_VERSION, _HEADER_MISMATCH, _UNKNOWN_METHOD = -32022, -32020, -32601
_INVALID_PARAMS, _MISSING_CAPABILITY = -32602, -32021
# These say something about this account or this moment, never about the form.
_ACCOUNT_OR_MOMENT = frozenset({401, 403, 429})


class NotAnAnswer(ValueError):
    """The server replied, but not with an MCP message that answers the request."""


class FormMemory:
    """Which form each address took last. Bounded, in memory, and never the only way to the truth."""

    def __init__(self, limit: int = 256) -> None:
        self._limit = limit
        self._entries: OrderedDict[str, tuple[float, bool]] = OrderedDict()
        self._lock = Lock()  # Listings run on more than one event loop.

    @staticmethod
    def _key(connection: dict[str, Any]) -> str:
        # The query can tell two services apart, and can hold a credential.
        url = urlsplit(connection["url"])
        return hashlib.sha256(repr((url.scheme, url.hostname, url.port, url.path, url.query)).encode()).hexdigest()

    def known(self, connection: dict[str, Any]) -> bool | None:
        with self._lock:
            entry = self._entries.get(self._key(connection))
        return entry[1] if entry is not None and time.monotonic() < entry[0] else None

    def remember(self, connection: dict[str, Any], stateless: bool, seconds: float) -> None:
        key = self._key(connection)
        with self._lock:
            self._entries[key] = (time.monotonic() + seconds, stateless)
            self._entries.move_to_end(key)
            if len(self._entries) > self._limit:
                self._entries.popitem(last=False)

    def forget(self, connection: dict[str, Any]) -> None:
        with self._lock:
            self._entries.pop(self._key(connection), None)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)


forms = FormMemory()


@dataclass(frozen=True)
class Finding:
    """What asking showed. ``reason`` is for the operator log and holds no text of the server."""

    stateless: bool
    reason: str
    seconds: float | None  # How long it may be remembered.
    refused_sign_in: httpx.HTTPStatusError | None = None


async def ask(client: httpx.AsyncClient, connection: dict[str, Any], meta: dict[str, Any], *, limit: float | None = None) -> Finding:
    """Whether this server takes ``STATELESS_VERSION``. ``limit`` is the time that all of the opening may take."""
    seconds = ASK_SECONDS if limit is None else min(ASK_SECONDS, limit / 3)
    try:
        async with asyncio.timeout(seconds):
            result = await stateless_request(client, connection["url"], "server/discover", {"_meta": meta})
    except McpError as exc:
        code = exc.error.code
        clear = code in (_UNKNOWN_METHOD, _UNSUPPORTED_VERSION) or http_status(exc) in (404, 405)
        return Finding(False, f"rpc:{code}", CLEAR_SECONDS if clear else UNCLEAR_SECONDS)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status == 401:
            # An expired sign-in, or an older server that answers so to a method it does not know.
            return Finding(False, "http:401", None, exc)
        return Finding(False, f"http:{status}", CLEAR_SECONDS if status in (404, 405) else UNCLEAR_SECONDS)
    except TimeoutError:
        return Finding(False, "timeout", UNCLEAR_SECONDS)
    except NotAnAnswer:
        return Finding(False, "not-mcp", UNCLEAR_SECONDS)
    except Exception as exc:  # noqa: BLE001 - the handshake meets the same obstacle and reports it
        return Finding(False, type(exc).__name__, None)
    versions = result.get("supportedVersions")
    if isinstance(versions, list) and STATELESS_VERSION in versions:
        return Finding(True, "listed", CLEAR_SECONDS)
    return Finding(False, "not-listed", CLEAR_SECONDS if isinstance(versions, list) else UNCLEAR_SECONDS)


def http_status(error: McpError) -> int | None:
    return getattr(error, "http_status", None)


def refuses_form(failure: BaseException) -> bool:
    """Whether a refused stateless call can mean that the server no longer takes this form."""
    if isinstance(failure, McpError):
        code = failure.error.code
        if code in (_INVALID_PARAMS, _MISSING_CAPABILITY):
            return False  # It read the call and refuses what is in it.
        return code in (_UNSUPPORTED_VERSION, _HEADER_MISMATCH, _UNKNOWN_METHOD) or http_status(failure) in (400, 404, 405)
    return isinstance(failure, httpx.HTTPStatusError) and failure.response.status_code in (400, 404, 405)


def worth_a_handshake(failure: BaseException) -> bool:
    """Whether a failed stateless listing is worth repeating in the other form: the server answered, but not with tools."""
    if isinstance(failure, httpx.HTTPStatusError):
        return failure.response.status_code not in _ACCOUNT_OR_MOMENT
    return isinstance(failure, (McpError, ValueError))


@asynccontextmanager
async def stateless_client(connection: dict[str, Any]):
    """The connection's own HTTP client: its factory, headers, authentication and time limits."""
    from langchain_mcp_adapters import sessions

    def seconds(value: Any) -> float:
        return value.total_seconds() if hasattr(value, "total_seconds") else float(value)

    timeout = httpx.Timeout(
        seconds(connection.get("timeout", sessions.DEFAULT_STREAMABLE_HTTP_TIMEOUT)),
        read=seconds(connection.get("sse_read_timeout", sessions.DEFAULT_STREAMABLE_HTTP_SSE_READ_TIMEOUT)),
    )
    factory = connection.get("httpx_client_factory") or create_mcp_http_client
    async with factory(headers=connection.get("headers"), timeout=timeout, auth=connection.get("auth")) as client:
        yield client


async def stateless_request(client: httpx.AsyncClient, url: str, method: str, params: dict[str, Any], *, name: str | None = None, param_headers: dict[str, str] | None = None) -> dict[str, Any]:
    """One request, one answer: the ``result``, or ``McpError`` for a JSON-RPC error.

    Any other refusal is an ``httpx.HTTPStatusError`` whose text names no address.
    """
    request_id = uuid4().hex
    headers = {
        **(param_headers or {}),
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "MCP-Protocol-Version": STATELESS_VERSION,
        "Mcp-Method": method,
    }
    if name is not None:
        headers["Mcp-Name"] = header_text(name)
    message = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
    async with stream_within_origin(client, "POST", url, json=message, headers=headers) as response:
        status = response.status_code
        if not response.is_success:
            # A credential, permission, rate or server fault keeps its HTTP meaning.
            if 400 <= status < 500 and status not in _ACCOUNT_OR_MOMENT:
                _raise_rpc_error(_decoded(await response.aread()), request_id, status)
            raise httpx.HTTPStatusError(f"The service answered HTTP {status}", request=response.request, response=response)
        media = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
        if media == "text/event-stream":
            answer = await _streamed_answer(response, request_id)
        elif media == "application/json":
            answer = _decoded(await response.aread())
        else:
            raise NotAnAnswer("The response is not an MCP message")
    _raise_rpc_error(answer, request_id, status)
    result = answer.get("result") if isinstance(answer, dict) and answer.get("id") == request_id else None
    if not isinstance(result, dict):
        raise NotAnAnswer("The response is not an MCP message")
    return result


async def _streamed_answer(response: httpx.Response, request_id: str) -> Any:
    from httpx_sse import EventSource

    async for event in EventSource(response).aiter_sse():
        message = _decoded(event.data) if event.event == "message" else None
        # Progress and log notifications may come before the answer.
        if isinstance(message, dict) and (("result" in message and message.get("id") == request_id) or ("error" in message and message.get("id") in (request_id, None))):
            return message
    raise httpx.RemoteProtocolError("The service closed the connection before it answered")


def _decoded(data: bytes | str) -> Any:
    """Strict: no lone surrogates and no bottomless nesting, which would only fail further on."""
    try:
        return from_json(data)
    except ValueError:
        return None


def _raise_rpc_error(answer: Any, request_id: str, status: int) -> None:
    error = answer.get("error") if isinstance(answer, dict) and answer.get("id") in (request_id, None) else None
    if isinstance(error, dict) and type(error.get("code")) is int:
        failure = McpError(types.ErrorData(code=error["code"], message=str(error.get("message") or ""), data=error.get("data")))
        failure.http_status = status
        raise failure


# --- headers copied from the request -----------------------------------------

_PLAIN = re.compile(r"[\x21-\x7e]([\x20-\x7e]*[\x21-\x7e])?")
_ENCODED = re.compile(r"=\?base64\?.*\?=")
_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
_SAFE_INTEGER = 2**53 - 1
_HEADER_LIMIT = 4096


def header_text(value: str) -> str:
    """The value itself where a header can hold it, otherwise the specification's Base64 form."""
    if _PLAIN.fullmatch(value) and not _ENCODED.fullmatch(value):
        return value
    return f"=?base64?{base64.b64encode(value.encode()).decode('ascii')}?="


class HeaderAnnotationError(ValueError):
    """A tool asks for a header (``x-mcp-header``) in a way the specification forbids."""


def _annotations(schema: Any) -> int:
    """Every annotation in the schema, wherever it stands."""
    if isinstance(schema, dict):
        found = int("x-mcp-header" in schema)
        for key, value in schema.items():
            if key in ("properties", "$defs", "definitions") and isinstance(value, dict):
                found += sum(_annotations(inner) for inner in value.values())  # These keys are names, not keywords.
            elif key not in ("default", "const", "enum", "examples"):
                found += _annotations(value)
        return found
    return sum(_annotations(value) for value in schema) if isinstance(schema, list) else 0


def _annotated(schema: Any, path: tuple[str, ...] = ()):
    properties = schema.get("properties") if isinstance(schema, dict) else None
    for key, inner in properties.items() if isinstance(properties, dict) else ():
        if isinstance(inner, dict):
            if "x-mcp-header" in inner:
                yield (*path, key), inner["x-mcp-header"], inner.get("type")
            yield from _annotated(inner, (*path, key))


def header_parameters(schema: Any) -> list[tuple[tuple[str, ...], str]]:
    """Where a tool's arguments must be repeated in headers: ``(path, header name)``."""
    found = list(_annotated(schema))
    if any(not isinstance(name, str) or not _TOKEN.fullmatch(name) for _, name, _ in found):
        raise HeaderAnnotationError("a header name is not valid")
    if any(kind not in ("string", "integer", "boolean") for _, _, kind in found):
        raise HeaderAnnotationError("a value of this type cannot be sent in a header")
    if len({name.lower() for _, name, _ in found}) != len(found):
        raise HeaderAnnotationError("a header name is used twice")
    if _annotations(schema) != len(found):
        raise HeaderAnnotationError("a header is asked for where its value cannot be found")
    return [(path, name) for path, name, _ in found]


def parameter_headers(schema: Any, arguments: dict[str, Any] | None) -> dict[str, str]:
    headers = {}
    for path, name in header_parameters(schema):
        value: Any = arguments
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if value is None:
            continue
        if isinstance(value, bool):
            text = "true" if value else "false"
        elif isinstance(value, (int, float)):
            if not abs(value) <= _SAFE_INTEGER or value != int(value):
                raise HeaderAnnotationError("a number cannot be sent in a header")
            text = str(int(value))
        elif isinstance(value, str):
            text = value
        else:
            raise HeaderAnnotationError("a value of this type cannot be sent in a header")
        headers[f"Mcp-Param-{name}"] = header_text(text)
        if len(headers[f"Mcp-Param-{name}"]) > _HEADER_LIMIT:
            raise HeaderAnnotationError("a value is too long for a header")
    return headers


def usable_tools(tools: list[types.Tool]) -> list[types.Tool]:
    """Without the tools whose header annotations are invalid; one bad tool does not cost the others."""
    kept = []
    for tool in tools:
        try:
            header_parameters(tool.inputSchema)
        except HeaderAnnotationError as exc:
            logger.warning("mcp: the tool %s was left out: %s", tool.name if _TOKEN.fullmatch(tool.name) else "<other>", exc)
        else:
            kept.append(tool)
    return kept
