"""How ``wire`` reaches a remote MCP server: the two senders, and the choice between them.

``_session`` opens a connection for one listing or one call and yields its
sender, for the handshake or for the stateless form (``stateless_http``).
"""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from typing import Any

from mcp import types
from mcp.shared.exceptions import McpError
from pydantic import ConfigDict

from deerflow.mcp import stateless_http, wire
from deerflow.mcp.answer_shape import answer_shape, shape_logger
from deerflow.mcp.tool_call import answer_json_position

# The names that tests still look for here.
from deerflow.mcp.wire import Replay, _binding, call_remote_tool, client_identity, forms, list_remote_tools, replaying

__all__ = ["Replay", "_binding", "answer_json_position", "answer_shape", "call_remote_tool", "client_identity", "list_remote_tools", "replaying"]

PROTOCOL_VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
CLIENT_INFO_KEY = "io.modelcontextprotocol/clientInfo"
CLIENT_CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
CAPABILITIES = {"elicitation": {"form": {}}}
_declares_questions = True  # Tests switch it off to see a service that requires the declaration.


def client_meta(identity: types.Implementation, *, stateless: bool) -> types.RequestParams.Meta:
    """``_meta`` of a listing or call. Only the stateless form names a version, and only its own."""
    meta: dict[str, Any] = {CLIENT_INFO_KEY: {"name": identity.name, "version": identity.version}}
    if _declares_questions:
        meta[CLIENT_CAPABILITIES_KEY] = CAPABILITIES
    if stateless:
        # The capabilities are required here, also when there are none.
        meta = {PROTOCOL_VERSION_KEY: stateless_http.STATELESS_VERSION, CLIENT_CAPABILITIES_KEY: {}, **meta}
    return types.RequestParams.Meta(**meta)


class _AnyCallResult(types.Result):
    """A ``tools/call`` result as the server sent it, ``content`` optional, extra fields kept."""

    model_config = ConfigDict(extra="allow")
    content: list[types.ContentBlock] = []
    structuredContent: dict[str, Any] | None = None
    isError: bool = False


# --- sending ---------------------------------------------------------------


class _HandshakeSender:
    """Listings and calls inside a session that ``initialize`` opened."""

    stateless = False

    def __init__(self, session: Any, meta: types.RequestParams.Meta, protocol: str | None) -> None:
        self.protocol = protocol
        self._session = session
        self._meta = meta

    async def list(self, cursor: str | None) -> types.ListToolsResult:
        return await self._session.list_tools(params=types.PaginatedRequestParams(cursor=cursor, _meta=self._meta))

    async def call(self, name: str, arguments: dict[str, Any] | None, extra: dict[str, Any], input_schema: Any) -> _AnyCallResult:
        params = types.CallToolRequestParams(name=name, arguments=arguments, _meta=self._meta, **extra)
        return await self._session.send_request(types.ClientRequest(types.CallToolRequest(params=params)), _AnyCallResult)


class _StatelessSender:
    """The same without a session: each request stands alone."""

    stateless = True
    protocol = stateless_http.STATELESS_VERSION

    def __init__(self, client: Any, connection: dict[str, Any], meta: types.RequestParams.Meta) -> None:
        self._client = client
        self._connection = connection
        self._meta = meta

    async def _send(self, method: str, params: types.RequestParams, **headers: Any) -> dict[str, Any]:
        body = params.model_dump(by_alias=True, mode="json", exclude_none=True)
        result = await stateless_http.stateless_request(self._client, self._connection["url"], method, body, **headers)
        forms.remember(self._connection, True, stateless_http.CLEAR_SECONDS)
        return result

    async def list(self, cursor: str | None) -> types.ListToolsResult:
        page = types.ListToolsResult.model_validate(await self._send("tools/list", types.PaginatedRequestParams(cursor=cursor, _meta=self._meta)))
        return page.model_copy(update={"tools": stateless_http.usable_tools(page.tools)})

    async def call(self, name: str, arguments: dict[str, Any] | None, extra: dict[str, Any], input_schema: Any) -> _AnyCallResult:
        params = types.CallToolRequestParams(name=name, arguments=arguments, _meta=self._meta, **extra)
        copied = stateless_http.parameter_headers(input_schema, arguments)
        try:
            result = await self._send("tools/call", params, name=name, param_headers=copied)
        except Exception as exc:
            if stateless_http.refuses_form(exc):
                forms.remember(self._connection, False, stateless_http.UNCLEAR_SECONDS)
            raise
        if result.get("resultType", "complete") not in ("complete", "input_required"):
            raise stateless_http.NotAnAnswer("The service sent a kind of result that is not known")
        return _AnyCallResult.model_validate(result)


@asynccontextmanager
async def _handshake(connection: dict[str, Any], identity: types.Implementation, init_timeout: float | None):
    connection = {**connection, "session_kwargs": {**(connection.get("session_kwargs") or {}), "client_info": identity}}
    async with wire.open_remote_session(connection) as session:
        async with asyncio.timeout(init_timeout):
            initialized = await session.initialize()
        yield _HandshakeSender(session, client_meta(identity, stateless=False), getattr(initialized, "protocolVersion", None))


def _refused(failure: BaseException) -> bool:
    """Whether the server answered and refused, rather than being slow, absent, busy or out of order."""
    from deerflow.mcp.service_connections import http_status_of

    if isinstance(failure, BaseExceptionGroup):
        return any(_refused(child) for child in failure.exceptions)
    status = http_status_of(failure)
    return isinstance(failure, McpError) or (status is not None and (400 <= status < 500 or status == 501) and status not in (403, 408, 429))


async def _ask(client: Any, connection: dict[str, Any], meta: types.RequestParams.Meta, limit: float | None, server: str) -> stateless_http.Finding:
    started = time.monotonic()
    found = await stateless_http.ask(client, connection, meta.model_dump(mode="json", exclude_none=True), limit=limit)
    if found.clear:
        forms.remember(connection, found.stateless, stateless_http.CLEAR_SECONDS)
    shape_logger.info("mcp form server=%s form=%s reason=%.40s ms=%d", server, "stateless" if found.stateless else "handshake", found.reason, (time.monotonic() - started) * 1000)
    return found


@asynccontextmanager
async def _session(connection: dict[str, Any], identity: types.Implementation, init_timeout: float | None, *, server: str, tool: str, stateless: bool | None = None, ask_limit: float | None = None, replay_round: int = 0):
    """The sender for this server. ``stateless`` fixes the form; otherwise it is remembered or asked.

    Nothing but the question and the handshake is sent here, so a refused
    handshake can be followed by asking again without doing any work twice.
    """
    from deerflow.mcp.service_connections import http_status_of

    protocol = None
    opened = False
    fixed = stateless is not None or connection.get("transport") != "http"
    form = bool(stateless) if fixed else forms.known(connection)
    found: stateless_http.Finding | None = None
    refused: Exception | None = None  # A refused handshake that had only been remembered.
    try:
        while True:
            if form is not False:
                meta = client_meta(identity, stateless=True)
                async with stateless_http.stateless_client(connection) as client:
                    if form is None:
                        found = await _ask(client, connection, meta, ask_limit or init_timeout, server)
                        form = found.stateless
                    if form:
                        protocol, opened = stateless_http.STATELESS_VERSION, True
                        yield _StatelessSender(client, connection, meta)
                        return
            if refused is not None:
                forms.forget(connection)
                raise refused
            try:
                async with _handshake(connection, identity, init_timeout) as sender:
                    protocol, opened = sender.protocol, True
                    if found is not None and not found.clear:
                        forms.remember(connection, False, stateless_http.UNCLEAR_SECONDS)
                    yield sender
                return
            except Exception as exc:
                if opened or fixed or not _refused(exc):
                    raise
                forms.forget(connection)
                if found is None:
                    refused, form = exc, None
                elif found.refused_sign_in is not None and http_status_of(exc) in (400, 405):
                    # It wants the other form, with a sign-in that holds. Any other
                    # failure is its own: a 401 here would end a good sign-in.
                    raise found.refused_sign_in from None
                else:
                    raise
    except Exception as exc:
        # Transport errors can surface on exit, even after a reply. The
        # caller handles RPC failures separately, outside this context.
        answer_shape(server=server, tool=tool, protocol=protocol, failure=exc, replay_round=replay_round)
        raise
