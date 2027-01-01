"""Remote (``http`` and ``sse``) MCP servers: listing their tools, and calling them.

The protocol library builds the requests, streams and headers. The product's
own rules stand between it and the wire:

- **One form of the protocol per request.** An ``http`` server that takes
  revision ``2026-07-28`` gets the stateless form: no ``initialize``, and the
  version in ``_meta`` and in the headers alike. Every other server, and every
  ``sse`` one, gets ``initialize`` and never the per-request version.
- **How to tell who takes it.** ``server/discover`` asks, and ``forms``
  remembers the outcome per address, in this process. Real work is no test,
  because an older server may act on a request that it only half understands.
  Only a version list with ``STATELESS_VERSION`` means stateless. A clear no is
  remembered for long. Any other answer may be about one account or one
  moment, so it is remembered only once the handshake has worked, and for a
  while. What is remembered yields to what happens: a server that refuses the
  stateless form gets the handshake for a while, one that refuses the
  handshake is asked again.
- **``_meta`` on each request** (``Exchange``): client name and release, and
  form elicitation where a person can be asked (``service_questions``). Nothing
  of the run's trace.
- **A question instead of an answer.** A result of ``resultType:
  "input_required"`` raises ``ServiceAsksFirst``; a replay of the same call
  carries ``requestState`` and ``inputResponses`` (``replaying``).
- **Answers are read here**, not by the library: it checks them after the
  action was done and would report a finished call as failed. A result without
  ``content`` is one. One tool that cannot be read does not cost the others.
- **Complete answers.** Structured content follows the text blocks as JSON,
  except where the text already says the same value, also when the server
  wrapped it under a lone ``result`` (``whole_answer_json``). It goes ahead
  of them when every one is blank (``answer_json_position``). stdio conversion uses the same two rules.
- **The answer's shape in the operator log** (``answer_shape``): one INFO line
  with types, counts and declared key names, never a value, a text, an error
  message or an address.

One connection serves one listing or one call and is never shared
(``_opened``). A ``tools/call`` is never sent twice. ``remote_http`` decides
what an HTTP response means. Local servers are called through ``session_pool``.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import re
import time
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from functools import cache
from importlib.metadata import PackageNotFoundError, version
from threading import Lock
from typing import Any
from urllib.parse import urlsplit

import httpx2
from mcp import ClientSession, MCPError, types
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import ConnectionClosedError, RequestTimeoutError
from mcp.shared.inbound import find_invalid_x_mcp_header, mcp_param_headers, x_mcp_header_map
from pydantic import ValidationError

from deerflow.mcp.answer_shape import answer_shape, shape_logger
from deerflow.mcp.call_checkpoint import Dispatch, Rules, rules_for
from deerflow.mcp.call_outcome import CallOutcomeUnknown, one_attempt, outcome
from deerflow.mcp.headers import apply_header_overrides
from deerflow.mcp.library_logs import replace_library_texts
from deerflow.mcp.remote_http import ACCOUNT_OR_MOMENT, ANSWER_BYTES, ConnectionLost, NotAnAnswer, RemoteClient, RemoteFailure, configured_client, load_trust, told, told_alone
from deerflow.mcp.service_questions import ConnectionChangedError, ServiceAsksFirst, ServiceQuestionExpired, catalogue_account, read_form, read_request_state
from deerflow.mcp.tool_call import McpError, ToolAnswer, answer_json_position, own_error, texts_of, whole_answer_json
from deerflow.mcp.traces import WithoutRefusalTexts, outside_traces, without_trace_keys

logger = logging.getLogger(__name__)
replace_library_texts()

REMOTE_TRANSPORTS = frozenset({"http", "sse"})
STATELESS_VERSION = "2026-07-28"
CLEAR_SECONDS = 3600.0
UNCLEAR_SECONDS = 600.0
ASK_SECONDS = 3.0
# To connect and send, and the longest silence while an answer is awaited.
HTTP_SECONDS = 30.0
SSE_SECONDS = 5.0
SILENT_SECONDS = 300.0
# For one call. A service that keeps a stream alive and never answers would hold it for good.
CALL_SECONDS = 3600.0
_MAX_PAGES = 1000
_HEADER_LIMIT = 4096
_SAFE_INTEGER = 2**53 - 1
_PARSE_ERROR, _UNSUPPORTED_VERSION, _HEADER_MISMATCH, _UNKNOWN_METHOD = -32700, -32022, -32020, -32601
_MISSING_CAPABILITY = -32021
# JSON-RPC "invalid params": how a service is assumed to refuse a stored question it no longer takes.
_STATE_REFUSED = -32602
PROTOCOL_VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
CLIENT_INFO_KEY = "io.modelcontextprotocol/clientInfo"
CLIENT_CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
CAPABILITIES = {"elicitation": {"form": {}}}
_declares_questions = True  # Tests switch it off to see a service that requires the declaration.
_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")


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


@dataclass(frozen=True, repr=False)
class Replay:
    tool: str
    state: str
    responses: dict
    binding: str
    round: int
    sent: list = field(default_factory=list)  # Not empty once the answer was handed to the service, which may have acted on it.
    harmless: bool = False  # The person declined, and no earlier answer was lost: whatever comes back, nothing was done.


replaying: ContextVar[Replay | None] = ContextVar("deerflow_mcp_replaying", default=None)
# A shorter time limit that a caller of a listing has set around it.
listing_ceiling: ContextVar[float | None] = ContextVar("deerflow_mcp_listing_ceiling", default=None)


def _binding(connection: dict, server: str, scope: str, *, stateless: bool = False) -> str:
    """Compare destinations without storing an address or any credential.

    The form belongs to it: a server that is sent an answer in the other form
    may read it as a new call and run what the person declined.
    """
    if server.startswith("catalogue:"):
        account = catalogue_account.get()
        if account is None:
            raise ConnectionChangedError
        parts = (server, *account)
    else:
        url = urlsplit(connection["url"])
        parts = (server, scope, url.scheme, url.hostname, url.port, url.path)
    if stateless:
        parts = (*parts, STATELESS_VERSION)
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


@cache
def _release() -> str:
    try:
        return version("deerflow-harness")
    except PackageNotFoundError:
        return "unknown"


def client_identity() -> types.Implementation:
    """Client name and version: the configured product name and this release. Reads files."""
    from deerflow.config import app_config
    from deerflow.config.ui_config import DEFAULT_PRODUCT_NAME, product_name

    try:
        name = product_name(app_config.get_app_config())
    except Exception:
        name = DEFAULT_PRODUCT_NAME
    return types.Implementation(name=name, version=_release())


def client_meta(identity: types.Implementation, *, stateless: bool, questions: bool = True) -> dict[str, Any]:
    """``_meta`` of a listing or call. Only the stateless form names a version, and only its own.

    ``questions`` says that a person can be asked during this request.
    """
    meta: dict[str, Any] = {CLIENT_INFO_KEY: {"name": identity.name, "version": identity.version}}
    if questions and _declares_questions:
        meta[CLIENT_CAPABILITIES_KEY] = CAPABILITIES
    if stateless:
        # The capabilities are required here, also when there are none.
        meta = {PROTOCOL_VERSION_KEY: STATELESS_VERSION, CLIENT_CAPABILITIES_KEY: {}, **meta}
    return meta


class HeaderAnnotationError(ValueError):
    """A tool asks for a header (``x-mcp-header``) in a way the specification forbids."""


def header_arguments(schema: Any, arguments: dict[str, Any] | None) -> dict[str, Any] | None:
    """The arguments of a tool that wants some repeated in headers, or an error if a header cannot hold one.

    A whole number written as ``2.0`` becomes ``2``: the service compares the texts.
    """
    if find_invalid_x_mcp_header(schema) is not None:
        raise HeaderAnnotationError("The tool asks for headers in a way that is not allowed")
    wanted = x_mcp_header_map(schema)
    arguments = copy.deepcopy(arguments)
    for path in wanted:
        holder: Any = arguments
        for key in path[:-1]:
            holder = holder.get(key) if isinstance(holder, dict) else None
        value = holder.get(path[-1]) if isinstance(holder, dict) else None
        if isinstance(value, int | float) and not isinstance(value, bool):
            if not abs(value) <= _SAFE_INTEGER or value != int(value):
                raise HeaderAnnotationError("A number cannot be sent in a header")
            holder[path[-1]] = int(value)
        elif not isinstance(value, bool | str | None):
            raise HeaderAnnotationError("A value of this type cannot be sent in a header")
    if any(len(value) > _HEADER_LIMIT for value in mcp_param_headers(wanted, arguments or {}).values()):
        raise HeaderAnnotationError("A value is too long for a header")
    return arguments


# What the library is told in place of an answer that is read here.
_ANSWERED = {"resultType": "complete"}
_LISTED = {"resultType": "complete", "ttlMs": 0, "cacheScope": "private"}


class Exchange:
    """The product's rules for the messages of one connection, between the library's session and its wire.

    It keeps each result as the server sent it (``raw``) and tells the library
    only that there was one.
    """

    def __init__(self, identity: types.Implementation, *, questions: bool = True) -> None:
        self._meta = {stateless: client_meta(identity, stateless=stateless, questions=questions) for stateless in (True, False)}
        self.raw: dict[str, Any] | None = None
        self.dispatch: Dispatch | None = None
        self.answering: dict[str, Any] = {}  # The answer to a question, sent with the call.
        self.known_tool: dict[str, Any] | None = None  # Told to the library in place of a listing.

    async def __call__(self, message: Any, call_next: Any) -> dict[str, Any]:
        method = message.method
        if method not in ("server/discover", "tools/list", "tools/call"):
            return await without_trace_keys(message, call_next)
        if method == "tools/list" and self.known_tool is not None:
            return {**_LISTED, "tools": [self.known_tool]}
        stateless = method == "server/discover" or message.context.protocol_version == STATELESS_VERSION
        extra = self.answering if method == "tools/call" else {}
        if method == "tools/call" and self.dispatch:
            self.dispatch.outgoing(message.params.get("name"), message.params.get("arguments", {}))
        self.raw = await call_next(replace(message, params={**message.params, **extra, "_meta": self._meta[stateless]}))
        if method == "tools/call":
            return {**_ANSWERED, "content": []}
        if method == "tools/list":
            return {**_LISTED, "tools": []}
        return {**_LISTED, "supportedVersions": [STATELESS_VERSION], "capabilities": {}}


_LEFT_OUT = "mcp: the tool %s was left out: %s"


def _readable_tools(page: dict[str, Any], *, stateless: bool) -> list[types.Tool]:
    """The tools of one page. One that cannot be read, or asks for impossible headers, does not cost the others."""
    if not isinstance(page.get("tools"), list):
        raise NotAnAnswer("The response is not a list of tools")
    kept = []
    for listed in page["tools"]:
        try:
            tool = types.Tool.model_validate(listed, by_name=False)
        except ValidationError:
            name = listed.get("name") if isinstance(listed, dict) else None
            logger.warning(_LEFT_OUT, name if isinstance(name, str) and _TOKEN.fullmatch(name) else "<other>", "its description is not valid")
            continue
        if stateless and find_invalid_x_mcp_header(tool.input_schema) is not None:
            logger.warning(_LEFT_OUT, tool.name if _TOKEN.fullmatch(tool.name) else "<other>", "it asks for headers in a way that is not allowed")
            continue
        kept.append(tool)
    return kept


class Sender:
    """Listings and calls on one connection, in the form that was settled for it."""

    def __init__(self, session: ClientSession, exchange: Exchange, client: RemoteClient, connection: dict[str, Any]) -> None:
        self.protocol = session.protocol_version
        self.stateless = self.protocol == STATELESS_VERSION
        self._session = session
        self._exchange = exchange
        self._client = client
        self._connection = connection
        self.review_listing = getattr(client, "review_listing", None)
        if self.review_listing:
            from deerflow.mcp.tool_reviews import Listing

            self.listing = Listing()
        self.complete = True
        self.dispatch: Dispatch | None = None

    @property
    def calls_sent(self) -> int:
        return self._client.calls_sent

    async def _result(self, request: Any) -> dict[str, Any]:
        await request
        if self.stateless:
            forms.remember(self._connection, True, CLEAR_SECONDS)
        return self._exchange.raw or {}

    async def list(self, cursor: str | None) -> tuple[list[types.Tool], str | None]:
        page = await self._result(self._session.list_tools(params=types.PaginatedRequestParams(cursor=cursor)))
        following = page.get("nextCursor")
        kept = _readable_tools(page, stateless=self.stateless)
        if self.review_listing:
            if not await asyncio.to_thread(self.listing.extend, page["tools"]):
                self.complete = False
            if self._client.ambiguous_listing or len(kept) != len(page["tools"]) or (following is not None and not (isinstance(following, str) and following)) or page.get("resultType", "complete") != "complete":
                self.complete = False
        return kept, following if isinstance(following, str) else None

    async def call(self, name: str, arguments: dict[str, Any] | None, extra: dict[str, Any], input_schema: Any) -> dict[str, Any]:
        """The result as the server sent it: an answer or a question."""
        self._exchange.answering = extra
        if self.stateless and "x-mcp-header" in str(input_schema):
            arguments = header_arguments(input_schema, arguments)
            await self._make_known(name, input_schema)
        self._exchange.dispatch = self.dispatch
        try:
            result = await self._result(self._session.call_tool(name, arguments))
        except Exception as exc:
            if self.stateless and refuses_form(_plain(exc)):
                forms.remember(self._connection, False, UNCLEAR_SECONDS)
            raise
        if result.get("resultType", "complete") not in ("complete", "input_required"):
            raise NotAnAnswer("The service sent a kind of result that is not known")
        if not isinstance(result.get("content"), list | None):
            raise NotAnAnswer("The service sent an answer that cannot be read")
        return result

    async def _make_known(self, name: str, input_schema: Any) -> None:
        """Let the library learn which arguments the tool wants repeated in headers. Nothing is sent."""
        self._exchange.known_tool = {"name": name, "inputSchema": {**input_schema, "type": "object"}}
        await self._session.list_tools()


# --- the connection ----------------------------------------------------------


def _plain(failure: Exception) -> Exception:
    """What went wrong with a request, out of the library's groups and wrappers and without its text, which quotes answers."""
    if isinstance(failure, ExceptionGroup):
        inner = [_plain(child) for child in failure.exceptions]
        return next((child for child in inner if not isinstance(child, httpx2.RemoteProtocolError)), inner[0])
    if isinstance(failure, RemoteFailure):
        return told(failure.failure)
    if isinstance(failure, ConnectionClosedError):
        if isinstance(failure.__cause__, httpx2.RequestError):
            return told(failure.__cause__)
        return ConnectionLost()
    if isinstance(failure, RequestTimeoutError):
        return told(TimeoutError())
    if isinstance(failure, ValidationError) or (isinstance(failure, MCPError) and failure.code == _PARSE_ERROR):
        return NotAnAnswer("The response is not an MCP message")
    if isinstance(failure, MCPError) and own_error(failure).message.startswith("SSE stream failed: "):
        # The library ends the request like this, as if the service had refused, when an event is too large.
        return NotAnAnswer("The answer is too large")
    return told(failure)


@asynccontextmanager
async def _connected(connection: dict[str, Any], identity: types.Implementation, exchange: Exchange) -> AsyncIterator[tuple[ClientSession, RemoteClient]]:
    """A connection of its own, on which nothing was settled yet.

    What fails while it opens leaves here as a single plain error. The caller
    keeps what fails inside until it is closed; closing then changes nothing.
    """
    options = {"headers": connection.get("headers"), "auth": connection.get("auth")}
    factory = connection.get("httpx_client_factory")
    if factory is None:
        await asyncio.to_thread(load_trust)
        factory = configured_client
    clients: list[RemoteClient] = []

    def sse_factory(**given: Any) -> RemoteClient:
        client = factory(**given)
        client.sse = True
        clients.append(client)
        return client

    @asynccontextmanager
    async def streams() -> AsyncIterator[tuple[Any, Any]]:
        if connection["transport"] == "sse":
            # The library would wait without end for an address to post to, also after one it refuses.
            async with (
                asyncio.timeout(SILENT_SECONDS) as opening,
                sse_client(connection["url"], timeout=SSE_SECONDS, sse_read_timeout=SILENT_SECONDS, httpx_client_factory=sse_factory, max_sse_event_size=ANSWER_BYTES, **options) as opened,
            ):
                opening.reschedule(None)
                yield opened
            return
        async with factory(timeout=httpx2.Timeout(HTTP_SECONDS, read=SILENT_SECONDS), **options) as client:
            clients.append(client)
            async with streamable_http_client(connection["url"], http_client=client, max_sse_event_size=ANSWER_BYTES, keep_open_on_network_error=True) as opened:
                yield opened

    finished = False
    with outside_traces():
        try:
            async with streams() as (read, write), ClientSession(WithoutRefusalTexts(read), write, client_info=identity, middleware=[exchange], validate_tool_results=False) as session:
                yield session, clients[-1]
                finished = True
        except Exception as exc:
            if not finished:
                raise _plain(exc) from None
            logger.debug("mcp: a connection did not close cleanly (%s)", type(exc).__name__)


@dataclass(frozen=True)
class Finding:
    """What asking showed. ``reason`` is for the operator log and holds no text of the server."""

    stateless: bool
    reason: str
    clear: bool = False
    refused_sign_in: Exception | None = None


async def ask(session: ClientSession, exchange: Exchange, *, limit: float | None = None) -> Finding:
    """Whether this server takes ``STATELESS_VERSION``. ``limit`` is the time that all of the opening may take."""
    seconds = ASK_SECONDS if limit is None else min(ASK_SECONDS, limit / 3)
    try:
        async with asyncio.timeout(seconds):
            await session.send_discover(STATELESS_VERSION)
    except Exception as exc:  # noqa: BLE001 - the handshake meets the same obstacle and reports it
        failure = _plain(exc)
        if isinstance(failure, McpError):
            return Finding(False, f"rpc:{failure.code}", failure.code in (_UNKNOWN_METHOD, _UNSUPPORTED_VERSION) or failure.http_status in (404, 405))
        if isinstance(failure, httpx2.HTTPStatusError):
            status = failure.response.status_code
            # 401 is an expired sign-in, or an older server's word for a method it does not know.
            return Finding(False, f"http:{status}", status in (404, 405), failure if status == 401 else None)
        if isinstance(failure, TimeoutError):
            return Finding(False, "timeout")
        return Finding(False, "not-mcp" if isinstance(failure, NotAnAnswer) else type(failure).__name__)
    versions = (exchange.raw or {}).get("supportedVersions")
    if isinstance(versions, list) and STATELESS_VERSION in versions:
        return Finding(True, "listed", True)
    return Finding(False, "not-listed", isinstance(versions, list))


def refuses_form(failure: BaseException) -> bool:
    """Whether a refused stateless call can mean that the server no longer takes this form."""
    if isinstance(failure, McpError):
        if failure.code in (_STATE_REFUSED, _MISSING_CAPABILITY):
            return False  # It read the call and refuses what is in it.
        return failure.code in (_UNSUPPORTED_VERSION, _HEADER_MISMATCH, _UNKNOWN_METHOD) or failure.http_status in (400, 404, 405)
    return isinstance(failure, httpx2.HTTPStatusError) and failure.response.status_code in (400, 404, 405)


def worth_a_handshake(failure: BaseException) -> bool:
    """Whether a failed stateless listing is worth repeating in the other form: the server answered, but not with tools."""
    if isinstance(failure, httpx2.HTTPStatusError):
        return failure.response.status_code not in ACCOUNT_OR_MOMENT
    return isinstance(failure, McpError | ValueError)


def _refused(failure: BaseException) -> bool:
    """Whether the server answered and refused, rather than being slow, absent, busy or out of order."""
    status = failure.response.status_code if isinstance(failure, httpx2.HTTPStatusError) else None
    return isinstance(failure, McpError) or (status is not None and (400 <= status < 500 or status == 501) and status not in (403, 408, 429))


@asynccontextmanager
async def _opened(
    connection: dict[str, Any], identity: types.Implementation, init_timeout: float | None, *, server: str, tool: str, stateless: bool | None = None, ask_limit: float | None = None, replay_round: int = 0, questions: bool = True
) -> AsyncIterator[Sender]:
    """The sender for this server. ``stateless`` fixes the form; otherwise it is remembered or asked.

    Nothing but the question and the handshake is sent here, so a refused
    handshake can be followed by asking again without doing any work twice.
    The caller keeps what fails inside and raises it after this has closed.
    """
    protocol = None
    fixed = stateless is not None or connection.get("transport") != "http"
    form = bool(stateless) if fixed else forms.known(connection)
    found: Finding | None = None
    refused: BaseException | None = None  # A refused handshake that had only been remembered.
    try:
        while True:
            failure: BaseException | None = None
            exchange = Exchange(identity, questions=questions)
            async with _connected(connection, identity, exchange) as (session, client):
                if form is None:
                    started = time.monotonic()
                    found = await ask(session, exchange, limit=ask_limit or init_timeout)
                    form = found.stateless
                    if found.clear:
                        forms.remember(connection, form, CLEAR_SECONDS)
                    shape_logger.info("mcp form server=%s form=%s reason=%.40s ms=%d", server, "stateless" if form else "handshake", found.reason, (time.monotonic() - started) * 1000)
                if form:
                    session.adopt(types.DiscoverResult(supported_versions=[STATELESS_VERSION], capabilities=types.ServerCapabilities(), ttl_ms=0, cache_scope="private"))
                elif refused is not None:
                    failure = refused
                else:
                    try:
                        async with asyncio.timeout(init_timeout):
                            await session.initialize()
                    except Exception as exc:
                        failure = _plain(exc)
                if failure is None:
                    if not form and found is not None and not found.clear:
                        forms.remember(connection, False, UNCLEAR_SECONDS)
                    sender = Sender(session, exchange, client, connection)
                    protocol = sender.protocol
                    yield sender
                    return
            if refused is not None:
                forms.forget(connection)
                raise refused
            if fixed or not _refused(failure):
                raise failure
            forms.forget(connection)
            if found is None:
                refused, form = failure, None
                continue
            status = failure.http_status if isinstance(failure, McpError) else failure.response.status_code
            if found.refused_sign_in is not None and status in (400, 405):
                # It wants the other form, with a sign-in that holds. Any other
                # failure is its own: a 401 here would end a good sign-in.
                raise found.refused_sign_in
            raise failure
    except Exception as exc:
        answer_shape(server=server, tool=tool, protocol=protocol, failure=exc, replay_round=replay_round)
        raise


# --- listings and calls --------------------------------------------------------


@told_alone
async def list_remote_tools(connection: dict[str, Any], *, server: str, limit: float | None = None) -> list[types.Tool]:
    """Every page of ``tools/list``. ``limit`` is the time the caller gives all of it.

    A server that says it takes the stateless form but does not list its tools
    that way gets the handshake in the same attempt. Reading a list twice does
    no harm; a call is never repeated like this.
    """
    started = time.monotonic()
    limit = min((value for value in (limit, listing_ceiling.get()) if value is not None), default=None)
    identity = await asyncio.to_thread(client_identity)
    tools, stateless, failure = await _list_tools(connection, identity, server, limit)
    if stateless and failure is not None and worth_a_handshake(failure):
        opened: list[bool] = []
        try:
            # Ends before the caller's limit does, so that the first error still reaches the caller.
            async with asyncio.timeout(None if limit is None else started + limit * 0.95 - time.monotonic()):
                tools, _, again = await _list_tools(connection, identity, server, limit, stateless=False, opened=opened)
        except Exception as exc:
            again = exc
        if again is None:
            seconds = CLEAR_SECONDS if refuses_form(failure) else UNCLEAR_SECONDS
            forms.remember(connection, False, seconds)
            failure = None
        else:
            forms.forget(connection)
            from deerflow.mcp.service_connections import http_status_of

            # Only to the listing itself: some services answer ``initialize`` with 401 whatever the sign-in.
            if opened and http_status_of(again) == 401:
                failure = again  # The sign-in has to be renewed.
    elif failure is not None and not stateless and _refused(failure):
        forms.forget(connection)
    if failure is not None:
        raise failure
    return tools


async def _list_tools(connection: dict[str, Any], identity: types.Implementation, server: str, limit: float | None, *, stateless: bool | None = None, opened: list[bool] | None = None) -> tuple[list[types.Tool], bool, BaseException | None]:
    tools: list[types.Tool] = []
    failure: BaseException | None = None
    async with _opened(connection, identity, None, server=server, tool="tools/list", stateless=stateless, ask_limit=limit) as sender:
        if opened is not None and not sender.stateless:
            opened.append(True)  # ``initialize`` has worked.
        try:
            tools = await _all_pages(sender)
            if sender.review_listing:
                await asyncio.to_thread(sender.review_listing, sender.listing.tools, sender.complete)
        except Exception as exc:  # Raised once the connection is closed: inside, the library would wrap it.
            failure = _plain(exc)
    answer_shape(server=server, tool="tools/list", protocol=sender.protocol, failure=failure, tools=None if failure else len(tools))
    return tools, sender.stateless, failure


def _not_read(replay: Replay | None, failure: BaseException | None) -> None:
    """A service that refuses the sign-in has not read the answer that came with it."""
    from deerflow.mcp.service_connections import http_status_of

    if replay is not None and failure is not None and http_status_of(failure) == 401:
        replay.sent.clear()


@dataclass
class TaskCall:
    """What sets a durable task's call apart from one in a conversation.

    Nobody can answer a question, so none is declared. ``call_timeout`` bounds
    the call, and the caller's ``init_timeout`` everything before it. The
    descriptions of the tools are not at hand after a restart, but the
    stateless form needs them for a tool's own headers: they are listed on the
    call's connection when ``schemas`` does not have them yet.
    """

    call_timeout: float | None
    schemas: dict[str, Any]


class EndlessList(RuntimeError):
    """A list of tools that goes on after the most pages that are read."""


async def _all_pages(sender: Sender) -> list[types.Tool]:
    tools: list[types.Tool] = []
    cursor = None
    for _ in range(_MAX_PAGES):
        page, cursor = await sender.list(cursor)
        tools.extend(page)
        if not cursor:
            return tools
    raise EndlessList(f"Reached max of {_MAX_PAGES} iterations while listing tools.")


class TaskNotOpened(TimeoutError):
    """The time for opening the connection of a durable task has passed."""


async def _task_input_schema(sender: Sender, task: TaskCall, name: str) -> Any:
    if not sender.stateless:
        return None
    if name not in task.schemas:
        task.schemas.update({name: None, **{tool.name: tool.input_schema for tool in await _all_pages(sender)}})
    return task.schemas[name]


@one_attempt
@told_alone
async def call_remote_tool(
    connection: dict[str, Any],
    name: str,
    arguments: dict[str, Any] | None,
    *,
    server: str,
    init_timeout: float | None = None,
    omitted=None,
    output_schema: Any = None,
    input_schema: Any = None,
    server_name: str | None = None,
    connection_scope: str | None = None,
    task: TaskCall | None = None,
    rules: Rules | None = None,
) -> ToolAnswer:
    """One ``tools/call`` with the product's ``_meta``, read whole.

    A question raises ``ServiceAsksFirst``; while ``replaying`` names this
    tool, the call carries the stored state and the person's answer. A call
    whose end nobody knows raises ``CallOutcomeUnknown``.
    """
    identity = await asyncio.to_thread(client_identity)
    answer: ToolAnswer | None = None
    raw: dict[str, Any] | None = None
    failure: BaseException | None = None
    replay = replaying.get()
    scope = "personal" if connection_scope == "personal" else "company"
    bindings = {stateless: _binding(connection, server, scope, stateless=stateless) for stateless in (True, False)}
    replay = replay if replay is not None and replay.tool == name and task is None else None
    form = None
    if replay is not None:
        # The answer goes back in the form the question came in, whatever is remembered now.
        form = next((stateless for stateless, binding in bindings.items() if binding == replay.binding), None)
        if form is None:
            raise ConnectionChangedError
    replay_round = replay.round if replay else 0
    handed_over = False  # From then on a failure says nothing about the action.
    bring_up = asyncio.timeout(init_timeout if task else None)
    try:
        async with (
            bring_up,
            _opened(connection, identity, init_timeout, server=server, tool=name, stateless=form, replay_round=replay_round, questions=task is None) as sender,
        ):
            extra = {"requestState": replay.state, "inputResponses": replay.responses} if replay is not None else {}
            if replay is not None:
                replay.sent.append(True)
            try:
                if task:
                    input_schema = await _task_input_schema(sender, task, name)
                bring_up.reschedule(None)
                dispatch = Dispatch(bindings[sender.stateless], name, rules if rules and server.startswith("catalogue:") else Rules())
                sender.dispatch = dispatch
                handed_over = True
                async with asyncio.timeout(task.call_timeout if task else CALL_SECONDS):
                    raw = await sender.call(name, arguments, extra, input_schema)
                answer = ToolAnswer.from_wire(raw)
            except Exception as exc:  # Raised once the connection is closed: inside, the library would wrap it.
                failure = _plain(exc)
    except Exception as exc:
        if bring_up.expired():
            raise TaskNotOpened(f"MCP task session initialization for server {server_name!r} timed out after {init_timeout}s") from None
        exc = _plain(exc)
        _not_read(replay, exc)
        if handed_over and (known := outcome(exc, sender.calls_sent)) is not None:
            raise known from None
        raise
    _not_read(replay, failure)
    if sender.calls_sent > 1:
        logger.warning("mcp: one call left %d times for server=%s", sender.calls_sent, server)
    answer_shape(server=server, tool=name, protocol=sender.protocol, sent=sender.calls_sent, answer=answer, raw=raw, failure=failure, omitted=omitted, output_schema=output_schema, replay_round=replay_round)
    if failure is not None:
        if task is not None and isinstance(failure, McpError):
            task.schemas.clear()  # The service may have changed its tools.
        if replay is not None and isinstance(failure, McpError) and failure.code == _STATE_REFUSED:
            raise ServiceQuestionExpired() from None
        if handed_over and isinstance(failure, McpError):
            dispatch.received(None)
        raise (outcome(failure, sender.calls_sent) if handed_over else None) or failure
    try:
        if raw.get("resultType") == "input_required":
            raise ServiceAsksFirst(read_form(raw), read_request_state(raw), tool=name, server=server_name or server, scope=scope, connection_binding=bindings[sender.stateless])
        content = list(answer.content)
        if (extra := whole_answer_json(texts_of(content), answer.structuredContent)) is not None:
            content.insert(answer_json_position(answer.content, len(content)), {"type": "text", "text": extra})
        delivered = ToolAnswer(content=content, structuredContent=answer.structuredContent, isError=answer.isError, meta=answer.meta)
        dispatch.received(raw, delivered)
        return delivered
    except ServiceAsksFirst:
        raise
    except Exception:  # The action was done, and its answer cannot be read.
        raise CallOutcomeUnknown from None


def remote_call_interceptor(connection: dict[str, Any], *, server: str, init_timeout: float | None, omitted=lambda: None, server_name: str | None = None, connection_scope: str | None = None):
    """The innermost interceptor of a remote server: it sends the call itself.

    Headers the outer interceptors added replace the connection's own,
    case-insensitively. The handler is never called.
    Discovery binds each tool's ``outputSchema`` for the shape log and its
    ``inputSchema`` for the arguments a server wants repeated in headers.
    """

    async def send(request: Any, handler: Any, *, output_schema: Any = None, input_schema: Any = None) -> ToolAnswer:
        effective = connection
        if request.headers:
            effective = {**connection, "headers": apply_header_overrides(connection.get("headers") or {}, request.headers)}
        return await call_remote_tool(
            effective,
            request.name,
            request.args,
            server=server,
            init_timeout=init_timeout,
            omitted=omitted(),
            output_schema=output_schema,
            input_schema=input_schema,
            server_name=server_name,
            connection_scope=connection_scope,
            **({"rules": rules} if (rules := rules_for(request)) else {}),
        )

    return send
