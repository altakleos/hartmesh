"""Listing the tools of remote (``http`` and ``sse``) MCP servers, and calling them.

Listings and calls of every remote server, catalogue connections and those
added by address alike, go through here instead of the library's
``ClientSession.list_tools`` and ``call_tool``, because mcp 1.30.0 cannot do
what the product needs:

- **One form of the protocol per request.** An ``http`` server that takes
  revision ``2026-07-28`` gets the stateless form: no ``initialize``, and the
  version in ``_meta`` and in the headers alike. Every other server, and every
  ``sse`` one, gets ``initialize`` and never the per-request version, which
  belongs to the newer form only (``stateless_http``).
- **``_meta`` on each request.** Listings and calls of either form send
  ``io.modelcontextprotocol/clientInfo`` (configured product name plus
  release), which ``initialize`` names too, and
  ``io.modelcontextprotocol/clientCapabilities``. That declares form
  elicitation, since a server's approval form can be routed to the requester
  (``service_questions``).
- **A question instead of an answer.** A result of ``resultType:
  "input_required"`` raises ``ServiceAsksFirst``; a replay of the same call
  carries ``requestState`` and ``inputResponses`` beside ``_meta``
  (``replaying``).
- **A result without ``content``.** Newer protocol revisions allow it; the
  library's result model refuses it before any interceptor runs. Results are
  read with a permissive model and handed on as an ordinary ``CallToolResult``.
- **Complete answers.** Structured content follows the text blocks as JSON,
  except where the text already says the same value, also when the server
  wrapped it under a lone ``result`` (``whole_answer_json``). It goes ahead
  of them when every one is blank (``answer_json_position``). stdio conversion uses the same two rules.
- **The answer's shape in the operator log.** Each answer logs a single INFO
  line on ``deerflow.mcp.answer_shape``: types, counts and declared key names,
  never a value, a text, an error message or an address (``answer_shape``).
  A key is named only where the tool's ``outputSchema`` declares it; every
  other key is counted. A line stops at 2,000 characters.

What the library's ``call_tool`` did and this path does not: it validated
``structuredContent`` against the tool's output schema (after a ``tools/list``
of its own on every fresh session) and passed a progress callback, which the
product never set. Durable tasks' calls come here too (``TaskCall``).
Local servers are called through ``session_pool``.

The memory of which form each address took last is here too. The requests
themselves are made in ``remote_calls`` and ``stateless_http``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import cache
from importlib.metadata import PackageNotFoundError, version
from threading import Lock
from typing import Any
from urllib.parse import urlsplit

from mcp import ClientSession, types
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamablehttp_client
from mcp.shared import exceptions as library_errors
from mcp.shared._httpx_utils import create_mcp_http_client

from deerflow.mcp.answer_shape import answer_shape
from deerflow.mcp.call_outcome import CallOutcomeUnknown, Requests
from deerflow.mcp.headers import apply_header_overrides
from deerflow.mcp.service_questions import ConnectionChangedError, ServiceAsksFirst, ServiceQuestionExpired, catalogue_account, read_form, read_request_state
from deerflow.mcp.tool_call import McpError, answer_json_position, own_error, texts_of, whole_answer_json

REMOTE_TRANSPORTS = frozenset({"http", "sse"})
STATELESS_VERSION = "2026-07-28"
CLEAR_SECONDS = 3600.0
UNCLEAR_SECONDS = 600.0
# To connect and send, and the longest silence while an answer is awaited.
HTTP_SECONDS = 30.0
SSE_SECONDS = 5.0
SILENT_SECONDS = 300.0
_MAX_PAGES = 1000
# JSON-RPC "invalid params": how a service is assumed to refuse a stored question it no longer takes.
_STATE_REFUSED = -32602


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


@asynccontextmanager
async def open_remote_session(connection: dict[str, Any], identity: types.Implementation) -> AsyncIterator[ClientSession]:
    """A connection of its own to a remote server, for the handshake form; not yet initialized."""
    options = {"headers": connection.get("headers"), "auth": connection.get("auth"), "httpx_client_factory": connection.get("httpx_client_factory") or create_mcp_http_client}
    if connection["transport"] == "sse":
        opened = sse_client(connection["url"], timeout=SSE_SECONDS, sse_read_timeout=SILENT_SECONDS, **options)
    else:
        opened = streamablehttp_client(connection["url"], timeout=HTTP_SECONDS, sse_read_timeout=SILENT_SECONDS, **options)
    async with opened as (read, write, *_), ClientSession(read, write, client_info=identity) as session:
        yield session


async def list_remote_tools(connection: dict[str, Any], *, server: str, limit: float | None = None) -> list[types.Tool]:
    """Every page of ``tools/list``. ``limit`` is the time the caller gives all of it.

    A server that says it takes the stateless form but does not list its tools
    that way gets the handshake in the same attempt. Reading a list twice does
    no harm; a call is never repeated like this.
    """
    from deerflow.mcp import remote_calls, stateless_http

    started = time.monotonic()
    limit = min((value for value in (limit, listing_ceiling.get()) if value is not None), default=None)
    identity = await asyncio.to_thread(client_identity)
    try:
        tools, stateless, failure = await _list_tools(connection, identity, server, limit)
    except Exception as exc:  # A handshake's transport can raise a refused listing on its way out.
        if remote_calls._refused(exc):
            forms.forget(connection)
        raise
    if stateless and failure is not None and stateless_http.worth_a_handshake(failure):
        opened: list[bool] = []
        try:
            # Ends before the caller's limit does, so that the first error still reaches the caller.
            async with asyncio.timeout(None if limit is None else started + limit * 0.95 - time.monotonic()):
                tools, _, again = await _list_tools(connection, identity, server, limit, stateless=False, opened=opened)
        except Exception as exc:
            again = exc
        if again is None:
            seconds = CLEAR_SECONDS if stateless_http.refuses_form(failure) else UNCLEAR_SECONDS
            forms.remember(connection, False, seconds)
            failure = None
        else:
            forms.forget(connection)
            from deerflow.mcp.service_connections import http_status_of

            # Only to the listing itself: some services answer ``initialize`` with 401 whatever the sign-in.
            if opened and http_status_of(again) == 401:
                failure = again  # The sign-in has to be renewed.
    elif failure is not None and not stateless and remote_calls._refused(failure):
        forms.forget(connection)
    if failure is not None:
        raise failure
    return tools


async def _list_tools(connection: dict[str, Any], identity: types.Implementation, server: str, limit: float | None, *, stateless: bool | None = None, opened: list[bool] | None = None) -> tuple[list[types.Tool], bool, BaseException | None]:
    from deerflow.mcp import remote_calls

    tools: list[types.Tool] = []
    failure: BaseException | None = None
    async with remote_calls._session(connection, identity, None, server=server, tool="tools/list", stateless=stateless, ask_limit=limit) as sender:
        if opened is not None and not sender.stateless:
            opened.append(True)  # ``initialize`` has worked.
        try:
            tools = await _all_pages(sender)
        except Exception as exc:  # Handled outside the session, where the library can no longer change it.
            failure = exc
    answer_shape(server=server, tool="tools/list", protocol=sender.protocol, failure=failure, tools=None if failure else len(tools))
    return tools, sender.stateless, failure


def _not_read(replay: Replay | None, failure: BaseException | None, requests: Requests) -> None:
    """A service that refuses the sign-in has not read the answer that came with it, and one that was not reached did not get it."""
    from deerflow.mcp.service_connections import http_status_of

    if replay is not None and failure is not None and (requests.left_nothing(failure) or http_status_of(failure) == 401):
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


async def _all_pages(sender: Any) -> list[types.Tool]:
    tools: list[types.Tool] = []
    cursor = None
    for _ in range(_MAX_PAGES):
        page = await sender.list(cursor)
        tools.extend(page.tools)
        cursor = page.nextCursor
        if not cursor:
            return tools
    raise RuntimeError(f"Reached max of {_MAX_PAGES} iterations while listing tools.")


async def _task_input_schema(sender: Any, task: TaskCall, name: str) -> Any:
    if not sender.stateless:
        return None
    if name not in task.schemas:
        task.schemas.update({name: None, **{tool.name: tool.inputSchema for tool in await _all_pages(sender)}})
    return task.schemas[name]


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
) -> types.CallToolResult:
    """One ``tools/call`` with the product's ``_meta``, read whole.

    A question raises ``ServiceAsksFirst``; while ``replaying`` names this
    tool, the call carries the stored state and the person's answer. A call
    whose end nobody knows raises ``CallOutcomeUnknown``.
    """
    from deerflow.mcp import remote_calls

    identity = await asyncio.to_thread(client_identity)
    answer: types.Result | None = None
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
    requests = Requests()
    connection = requests.watched(connection)
    bring_up = asyncio.timeout(init_timeout if task else None)
    try:
        async with (
            bring_up,
            remote_calls._session(connection, identity, init_timeout, server=server, tool=name, stateless=form, replay_round=replay_round, questions=task is None) as sender,
        ):
            extra = {"requestState": replay.state, "inputResponses": replay.responses} if replay is not None else {}
            if replay is not None:
                replay.sent.append(True)
            try:
                if task:
                    input_schema = await _task_input_schema(sender, task, name)
                bring_up.reschedule(None)
                handed_over = True
                async with asyncio.timeout(task.call_timeout if task else None):
                    answer = await sender.call(name, arguments, extra, input_schema)
            except Exception as exc:  # Re-raised outside the session, where the library can no longer change it.
                failure = exc
    except Exception as exc:
        if bring_up.expired():
            raise TimeoutError(f"MCP task session initialization for server {server_name!r} timed out after {init_timeout}s") from None
        _not_read(replay, exc, requests)
        if handed_over and (outcome := requests.outcome(exc)) is not None:
            raise outcome from None
        if (own := own_error(exc)) is not exc:
            raise own from None
        raise
    _not_read(replay, failure, requests)
    answer_shape(server=server, tool=name, protocol=sender.protocol, answer=answer, failure=failure, omitted=omitted, output_schema=output_schema, replay_round=replay_round)
    if failure is not None:
        if task is not None and isinstance(failure, library_errors.McpError):
            task.schemas.clear()  # The service may have changed its tools.
        if handed_over and (outcome := requests.outcome(failure)) is not None:
            raise outcome from None
        failure = own_error(failure)
        if replay is not None and isinstance(failure, McpError) and failure.code == _STATE_REFUSED:
            raise ServiceQuestionExpired() from None
        raise failure
    try:
        extras = answer.model_extra or {}
        if extras.get("resultType") == "input_required":
            raise ServiceAsksFirst(read_form(extras), read_request_state(extras), tool=name, server=server_name or server, scope=scope, connection_binding=bindings[sender.stateless])
        content = list(answer.content)
        if (extra := whole_answer_json(texts_of(content), answer.structuredContent)) is not None:
            content.insert(answer_json_position(answer.content, len(content)), types.TextContent(type="text", text=extra))
        return types.CallToolResult(content=content, structuredContent=answer.structuredContent, isError=answer.isError)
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

    async def send(request: Any, handler: Any, *, output_schema: Any = None, input_schema: Any = None) -> types.CallToolResult:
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
        )

    return send
