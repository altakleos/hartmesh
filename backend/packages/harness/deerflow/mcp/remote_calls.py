"""The product's own send path to remote (``http`` and ``sse``) MCP servers.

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
of its own on every fresh session) and passed the adapter's progress callback,
which the product never set. stdio servers and durable task toolsets keep the
library's path and see no change.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import cache
from importlib.metadata import PackageNotFoundError, version
from typing import Any
from urllib.parse import urlsplit

from mcp import types
from mcp.shared.exceptions import McpError
from pydantic import ConfigDict

from deerflow.mcp import stateless_http
from deerflow.mcp.headers import apply_header_overrides
from deerflow.mcp.service_questions import ConnectionChangedError, ServiceAsksFirst, ServiceQuestionExpired, catalogue_account, read_form, read_request_state

REMOTE_TRANSPORTS = frozenset({"http", "sse"})
PROTOCOL_VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
CLIENT_INFO_KEY = "io.modelcontextprotocol/clientInfo"
CLIENT_CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
CAPABILITIES = {"elicitation": {"form": {}}}
_MAX_PAGES = 1000
# JSON-RPC "invalid params": how a service is assumed to refuse a stored question it no longer takes.
_STATE_REFUSED = -32602
_declares_questions = True  # Tests switch it off to see a service that requires the declaration.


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

shape_logger = logging.getLogger("deerflow.mcp.answer_shape")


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
        parts = (*parts, stateless_http.STATELESS_VERSION)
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


def client_meta(identity: types.Implementation, *, stateless: bool) -> types.RequestParams.Meta:
    """``_meta`` of a listing or call. Only the stateless form names a version, and only its own."""
    meta: dict[str, Any] = {CLIENT_INFO_KEY: {"name": identity.name, "version": identity.version}}
    if _declares_questions:
        meta[CLIENT_CAPABILITIES_KEY] = CAPABILITIES
    if stateless:
        # The capabilities are required here, also when there are none.
        meta = {PROTOCOL_VERSION_KEY: stateless_http.STATELESS_VERSION, CLIENT_CAPABILITIES_KEY: {}, **meta}
    return types.RequestParams.Meta(**meta)


def whole_answer_json(texts: list[str], structured: Any) -> str | None:
    """Structured content serialised for the model, or ``None`` when absent or already said by the text.

    Python servers wrap a tool's plain value as ``{"result": value}`` beside
    its text; that wrapper alone is looked into. A list sent one text per item
    counts as said only when its items are objects: the ends of other items
    are lost once a model's client joins the texts.
    """
    if structured is None:
        return None
    said = {_canonical(text, encoded=True) for text in texts} - {None}
    if _canonical(structured) in said:
        return None
    if isinstance(structured, dict) and structured.keys() == {"result"}:
        value = structured["result"]
        if _canonical(value) in said or (isinstance(value, str) and value.strip() and value in texts):
            return None
        if value and isinstance(value, list) and all(isinstance(item, dict) for item in value):
            items = [_canonical(item) for item in value]
            if None not in items and items == [_canonical(text, encoded=True) for text in texts]:
                return None
    return json.dumps(structured, ensure_ascii=False)


def _canonical(value: Any, *, encoded: bool = False) -> str | None:
    """JSON that keeps types apart (``1``, ``1.0`` and ``true`` differ), or ``None`` if there is none."""
    try:
        return json.dumps(json.loads(value) if encoded else value, sort_keys=True)
    except (TypeError, ValueError, RecursionError):
        return None


def answer_json_position(content: list, end: int) -> int:
    """Where the JSON goes among the blocks made from *content*, ``end`` being after the last.

    Ahead of them when the server sent text and none of it says anything, so
    that whitespace cannot crowd the data out of a budgeted preview.
    """
    texts = [item.text for item in content if isinstance(item, types.TextContent)]
    texts += [item.resource.text for item in content if isinstance(item, types.EmbeddedResource) and isinstance(item.resource, types.TextResourceContents)]
    return 0 if texts and not any(text.strip() for text in texts) else end


class _AnyCallResult(types.Result):
    """A ``tools/call`` result as the server sent it, ``content`` optional, extra fields kept."""

    model_config = ConfigDict(extra="allow")
    content: list[types.ContentBlock] = []
    structuredContent: dict[str, Any] | None = None
    isError: bool = False


# --- the shape log ---------------------------------------------------------

_SAFE_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_LONG_NUMBER = re.compile(r"[0-9]{6}")
_TOKEN = re.compile(r"[A-Za-z0-9_./-]{1,64}")


def _safe_key(key: Any) -> bool:
    return isinstance(key, str) and _SAFE_KEY.fullmatch(key) is not None and _LONG_NUMBER.search(key) is None


_LINE_LIMIT = 2000
_SCHEMA_DEPTH = 4


def _keys(count: int) -> str:
    return f"{count} key" if count == 1 else f"{count} keys"


def _shape(value: Any, schema: Any = None, depth: int = 0) -> str:
    """The value's shape. A key is named only where the tool's ``outputSchema`` declares it.

    Keys an answer chooses (people, shops, subjects) are data: they are counted,
    never named. Without a schema no key is named at all.
    """
    schema = schema if isinstance(schema, dict) and depth < _SCHEMA_DEPTH else {}
    if isinstance(value, dict):
        declared = schema.get("properties")
        declared = declared if isinstance(declared, dict) else {}
        named = [key for key in value if key in declared and _safe_key(key)]
        if not named:
            return "{" + _keys(len(value)) + "}"
        parts = [f"{key}:{_shape(value[key], declared[key], depth + 1)}" for key in named]
        if len(named) < len(value):
            parts.append(f"<{'1 other key' if len(value) - len(named) == 1 else f'{len(value) - len(named)} other keys'}>")
        return "{" + ",".join(parts) + "}"
    if isinstance(value, list):
        items = schema.get("items")
        if value and isinstance(items, dict) and isinstance(value[0], dict) and isinstance(items.get("properties"), dict):
            return f"[{len(value)} {_shape(value[0], items, depth + 1)}]"
        return f"[{len(value)}]"
    if value is None:
        return "null"
    return type(value).__name__


def answer_shape(*, server: str, tool: str, protocol: str | None, answer: _AnyCallResult | None = None, failure: BaseException | None = None, omitted=None, tools: int | None = None, output_schema: Any = None, replay_round: int = 0) -> None:
    """Log what an answer looked like, never what it said."""
    from deerflow.mcp.service_answers import left_out_counts

    fields = {"server": server, "tool": tool if _TOKEN.fullmatch(tool or "") else "<other>", "protocol": protocol if protocol and _TOKEN.fullmatch(protocol) else "-"}
    if replay_round:
        fields["replay"] = "true"
        fields["round"] = str(replay_round)
    if tools is not None:
        fields["tools"] = str(tools)
    if answer is not None:
        result_type = (answer.model_extra or {}).get("resultType")
        fields["result_type"] = result_type if isinstance(result_type, str) and _SAFE_KEY.fullmatch(result_type) else "-"
        if result_type == "input_required":
            fields["round"] = str(replay_round + 1)
            form = read_form(answer.model_extra or {})
            fields["question"] = f"choices:{len(form.choices)}" if form is not None else "other"
        fields["is_error"] = str(answer.isError).lower()
        kinds: dict[str, int] = {}
        for block in answer.content:
            kinds[block.type] = kinds.get(block.type, 0) + 1
        fields["content"] = ",".join(f"{kind}:{count}" for kind, count in kinds.items()) or "none"
        fields["structured"] = _shape(answer.structuredContent, output_schema) if answer.structuredContent is not None else "none"
        if omitted is not None:
            first = next((block.text for block in answer.content if isinstance(block, types.TextContent)), None)
            counted: dict[str, int] = {}
            for reason, count in left_out_counts(omitted, answer.structuredContent, first):
                name = reason if reason in omitted.reasons else "other"
                counted[name] = counted.get(name, 0) + count
            fields["omitted"] = ",".join(f"{name}:{count}" for name, count in counted.items()) or "none"
    if isinstance(failure, McpError):
        fields["rpc_error"] = str(failure.error.code)
    elif failure is not None:
        from deerflow.mcp.service_connections import http_status_of

        fields["failure"] = type(failure).__name__
        if (status := http_status_of(failure)) is not None:
            fields["http_status"] = str(status)
    line = "mcp answer " + " ".join(f"{key}={value}" for key, value in fields.items())
    shape_logger.info("%s", line if len(line) <= _LINE_LIMIT else line[: _LINE_LIMIT - 3] + "...")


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
        stateless_http.forms.remember(self._connection, True, stateless_http.CLEAR_SECONDS)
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
                stateless_http.forms.remember(self._connection, False, stateless_http.UNCLEAR_SECONDS)
            raise
        if result.get("resultType", "complete") not in ("complete", "input_required"):
            raise stateless_http.NotAnAnswer("The service sent a kind of result that is not known")
        return _AnyCallResult.model_validate(result)


@asynccontextmanager
async def _handshake(connection: dict[str, Any], identity: types.Implementation, init_timeout: float | None):
    from langchain_mcp_adapters import sessions

    connection = {**connection, "session_kwargs": {**(connection.get("session_kwargs") or {}), "client_info": identity}}
    async with sessions.create_session(connection) as session:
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
        stateless_http.forms.remember(connection, found.stateless, stateless_http.CLEAR_SECONDS)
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
    form = bool(stateless) if fixed else stateless_http.forms.known(connection)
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
                stateless_http.forms.forget(connection)
                raise refused
            try:
                async with _handshake(connection, identity, init_timeout) as sender:
                    protocol, opened = sender.protocol, True
                    if found is not None and not found.clear:
                        stateless_http.forms.remember(connection, False, stateless_http.UNCLEAR_SECONDS)
                    yield sender
                return
            except Exception as exc:
                if opened or fixed or not _refused(exc):
                    raise
                stateless_http.forms.forget(connection)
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


async def list_remote_tools(connection: dict[str, Any], *, server: str, limit: float | None = None) -> list[types.Tool]:
    """Every page of ``tools/list``. ``limit`` is the time the caller gives all of it.

    A server that says it takes the stateless form but does not list its tools
    that way gets the handshake in the same attempt. Reading a list twice does
    no harm; a call is never repeated like this.
    """
    started = time.monotonic()
    limit = min((value for value in (limit, listing_ceiling.get()) if value is not None), default=None)
    identity = await asyncio.to_thread(client_identity)
    try:
        tools, stateless, failure = await _list_tools(connection, identity, server, limit)
    except Exception as exc:  # A handshake's transport can raise a refused listing on its way out.
        if _refused(exc):
            stateless_http.forms.forget(connection)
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
            seconds = stateless_http.CLEAR_SECONDS if stateless_http.refuses_form(failure) else stateless_http.UNCLEAR_SECONDS
            stateless_http.forms.remember(connection, False, seconds)
            failure = None
        else:
            stateless_http.forms.forget(connection)
            from deerflow.mcp.service_connections import http_status_of

            # Only to the listing itself: some services answer ``initialize`` with 401 whatever the sign-in.
            if opened and http_status_of(again) == 401:
                failure = again  # The sign-in has to be renewed.
    elif failure is not None and not stateless and _refused(failure):
        stateless_http.forms.forget(connection)
    if failure is not None:
        raise failure
    return tools


async def _list_tools(connection: dict[str, Any], identity: types.Implementation, server: str, limit: float | None, *, stateless: bool | None = None, opened: list[bool] | None = None) -> tuple[list[types.Tool], bool, BaseException | None]:
    tools: list[types.Tool] = []
    failure: BaseException | None = None
    async with _session(connection, identity, None, server=server, tool="tools/list", stateless=stateless, ask_limit=limit) as sender:
        if opened is not None and not sender.stateless:
            opened.append(True)  # ``initialize`` has worked.
        try:
            cursor = None
            for _ in range(_MAX_PAGES):
                page = await sender.list(cursor)
                tools.extend(page.tools)
                cursor = page.nextCursor
                if not cursor:
                    break
            else:
                raise RuntimeError(f"Reached max of {_MAX_PAGES} iterations while listing tools.")
        except Exception as exc:  # Handled outside the session, as the adapter does.
            failure = exc
    answer_shape(server=server, tool="tools/list", protocol=sender.protocol, failure=failure, tools=None if failure else len(tools))
    return tools, sender.stateless, failure


def _not_read(replay: Replay | None, failure: BaseException | None) -> None:
    """A service that refuses the sign-in has not read the answer that came with it."""
    from deerflow.mcp.service_connections import http_status_of

    if replay is not None and failure is not None and http_status_of(failure) == 401:
        replay.sent.clear()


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
) -> types.CallToolResult:
    """One ``tools/call`` with the product's ``_meta``, read whole.

    A question raises ``ServiceAsksFirst``; while ``replaying`` names this
    tool, the call carries the stored state and the person's answer.
    """
    identity = await asyncio.to_thread(client_identity)
    answer: _AnyCallResult | None = None
    failure: BaseException | None = None
    replay = replaying.get()
    scope = "personal" if connection_scope == "personal" else "company"
    bindings = {stateless: _binding(connection, server, scope, stateless=stateless) for stateless in (True, False)}
    replay = replay if replay is not None and replay.tool == name else None
    form = None
    if replay is not None:
        # The answer goes back in the form the question came in, whatever is remembered now.
        form = next((stateless for stateless, binding in bindings.items() if binding == replay.binding), None)
        if form is None:
            raise ConnectionChangedError
    replay_round = replay.round if replay else 0
    try:
        async with _session(connection, identity, init_timeout, server=server, tool=name, stateless=form, replay_round=replay_round) as sender:
            extra = {"requestState": replay.state, "inputResponses": replay.responses} if replay is not None else {}
            if replay is not None:
                replay.sent.append(True)
            try:
                answer = await sender.call(name, arguments, extra, input_schema)
            except Exception as exc:  # Re-raised outside the session, as the adapter does.
                failure = exc
    except Exception as exc:
        _not_read(replay, exc)
        raise
    _not_read(replay, failure)
    answer_shape(server=server, tool=name, protocol=sender.protocol, answer=answer, failure=failure, omitted=omitted, output_schema=output_schema, replay_round=replay_round)
    if failure is not None:
        if replay is not None and isinstance(failure, McpError) and failure.error.code == _STATE_REFUSED:
            raise ServiceQuestionExpired() from None
        raise failure
    extras = answer.model_extra or {}
    if extras.get("resultType") == "input_required":
        raise ServiceAsksFirst(read_form(extras), read_request_state(extras), tool=name, server=server_name or server, scope=scope, connection_binding=bindings[sender.stateless])
    content = list(answer.content)
    texts = [block.text for block in content if isinstance(block, types.TextContent)]
    if (extra := whole_answer_json(texts, answer.structuredContent)) is not None:
        content.insert(answer_json_position(answer.content, len(content)), types.TextContent(type="text", text=extra))
    return types.CallToolResult(content=content, structuredContent=answer.structuredContent, isError=answer.isError)


def remote_call_interceptor(connection: dict[str, Any], *, server: str, init_timeout: float | None, omitted=lambda: None, server_name: str | None = None, connection_scope: str | None = None):
    """The innermost interceptor of a remote server: it sends the call itself.

    Headers the outer interceptors added replace the connection's own,
    case-insensitively. The handler (the adapter's sender) is never called.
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
