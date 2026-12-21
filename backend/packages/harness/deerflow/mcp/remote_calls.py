"""The product's own send path to remote (``http`` and ``sse``) MCP servers.

Listings and calls of every remote server, catalogue connections and those
added by address alike, go through here instead of the library's
``ClientSession.list_tools`` and ``call_tool``, because mcp 1.30.0 cannot do
what the product needs:

- **``_meta`` on each request.** Listings and calls alike send
  ``io.modelcontextprotocol/protocolVersion`` (agreed at ``initialize``) and
  ``io.modelcontextprotocol/clientInfo`` (configured product name plus
  release). A server that keeps no session never sees ``initialize`` beside the
  call, so saying it there is not enough. ``initialize`` names the same
  client. ``io.modelcontextprotocol/clientCapabilities`` declares form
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
  except where a text block already decodes to the same value
  (``whole_answer_json``; stdio conversion uses the same rule).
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
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import cache
from importlib.metadata import PackageNotFoundError, version
from typing import Any
from urllib.parse import urlsplit

from mcp import types
from mcp.shared.exceptions import McpError
from pydantic import ConfigDict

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


replaying: ContextVar[Replay | None] = ContextVar("deerflow_mcp_replaying", default=None)

shape_logger = logging.getLogger("deerflow.mcp.answer_shape")


def _binding(connection: dict, server: str, scope: str) -> str:
    """Compare destinations without storing an address or any credential."""
    if server.startswith("catalogue:"):
        account = catalogue_account.get()
        if account is None:
            raise ConnectionChangedError
        parts = (server, *account)
    else:
        url = urlsplit(connection["url"])
        parts = (server, scope, url.scheme, url.hostname, url.port, url.path)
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


def client_meta(identity: types.Implementation, protocol_version: str | None) -> types.RequestParams.Meta:
    meta: dict[str, Any] = {CLIENT_INFO_KEY: {"name": identity.name, "version": identity.version}}
    if _declares_questions:
        meta[CLIENT_CAPABILITIES_KEY] = CAPABILITIES
    if protocol_version:
        meta = {PROTOCOL_VERSION_KEY: protocol_version, **meta}
    return types.RequestParams.Meta(**meta)


def whole_answer_json(texts: list[str], structured: Any) -> str | None:
    """Structured content serialised for the model, or ``None`` when absent or repeated by a text block."""
    if structured is None:
        return None
    try:
        # Canonical JSON keeps types apart: ``1``, ``1.0`` and ``true`` differ.
        wanted = json.dumps(structured, sort_keys=True)
    except (TypeError, ValueError, RecursionError):
        wanted = None
    for text in texts:
        try:
            if wanted is not None and json.dumps(json.loads(text), sort_keys=True) == wanted:
                return None
        except (TypeError, ValueError, RecursionError):
            continue
    return json.dumps(structured, ensure_ascii=False)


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


@asynccontextmanager
async def _session(connection: dict[str, Any], identity: types.Implementation, init_timeout: float | None, *, server: str, tool: str, replay_round: int = 0):
    from langchain_mcp_adapters import sessions

    connection = {**connection, "session_kwargs": {**(connection.get("session_kwargs") or {}), "client_info": identity}}
    protocol = None
    try:
        async with sessions.create_session(connection) as session:
            async with asyncio.timeout(init_timeout):
                initialized = await session.initialize()
            protocol = getattr(initialized, "protocolVersion", None)
            yield session, protocol
    except Exception as exc:
        # Transport errors can surface on exit, even after a reply. The
        # caller handles RPC failures separately, outside this context.
        answer_shape(server=server, tool=tool, protocol=protocol, failure=exc, replay_round=replay_round)
        raise


async def list_remote_tools(connection: dict[str, Any], *, server: str, init_timeout: float | None = None) -> list[types.Tool]:
    """Every page of ``tools/list``, each request carrying the product's ``_meta``."""
    identity = await asyncio.to_thread(client_identity)
    tools: list[types.Tool] = []
    failure: BaseException | None = None
    async with _session(connection, identity, init_timeout, server=server, tool="tools/list") as (session, protocol):
        meta = client_meta(identity, protocol)
        try:
            cursor = None
            for _ in range(_MAX_PAGES):
                page = await session.list_tools(params=types.PaginatedRequestParams(cursor=cursor, _meta=meta))
                tools.extend(page.tools)
                cursor = page.nextCursor
                if not cursor:
                    break
            else:
                raise RuntimeError(f"Reached max of {_MAX_PAGES} iterations while listing tools.")
        except Exception as exc:  # Re-raised outside the session, as the adapter does.
            failure = exc
    answer_shape(server=server, tool="tools/list", protocol=protocol, failure=failure, tools=None if failure else len(tools))
    if failure is not None:
        raise failure
    return tools


async def call_remote_tool(
    connection: dict[str, Any], name: str, arguments: dict[str, Any] | None, *, server: str, init_timeout: float | None = None, omitted=None, output_schema: Any = None, server_name: str | None = None, connection_scope: str | None = None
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
    binding = _binding(connection, server, scope)
    replay = replay if replay is not None and replay.tool == name else None
    if replay is not None and replay.binding != binding:
        raise ConnectionChangedError
    replay_round = replay.round if replay else 0
    async with _session(connection, identity, init_timeout, server=server, tool=name, replay_round=replay_round) as (session, protocol):
        extra = {"requestState": replay.state, "inputResponses": replay.responses} if replay is not None else {}
        params = types.CallToolRequestParams(name=name, arguments=arguments, _meta=client_meta(identity, protocol), **extra)
        try:
            answer = await session.send_request(types.ClientRequest(types.CallToolRequest(params=params)), _AnyCallResult)
        except Exception as exc:  # Re-raised outside the session, as the adapter does.
            failure = exc
    answer_shape(server=server, tool=name, protocol=protocol, answer=answer, failure=failure, omitted=omitted, output_schema=output_schema, replay_round=replay_round)
    if failure is not None:
        if replay is not None and isinstance(failure, McpError) and failure.error.code == _STATE_REFUSED:
            raise ServiceQuestionExpired() from None
        raise failure
    extras = answer.model_extra or {}
    if extras.get("resultType") == "input_required":
        raise ServiceAsksFirst(read_form(extras), read_request_state(extras), tool=name, server=server_name or server, scope=scope, connection_binding=binding)
    content = list(answer.content)
    texts = [block.text for block in content if isinstance(block, types.TextContent)]
    if (extra := whole_answer_json(texts, answer.structuredContent)) is not None:
        content.append(types.TextContent(type="text", text=extra))
    return types.CallToolResult(content=content, structuredContent=answer.structuredContent, isError=answer.isError)


def remote_call_interceptor(connection: dict[str, Any], *, server: str, init_timeout: float | None, omitted=lambda: None, server_name: str | None = None, connection_scope: str | None = None):
    """The innermost interceptor of a remote server: it sends the call itself.

    Headers the outer interceptors added replace the connection's own,
    case-insensitively. The handler (the adapter's sender) is never called.
    Discovery binds each tool's ``outputSchema`` for the shape log.
    """

    async def send(request: Any, handler: Any, *, output_schema: Any = None) -> types.CallToolResult:
        effective = connection
        if request.headers:
            effective = {**connection, "headers": apply_header_overrides(connection.get("headers") or {}, request.headers)}
        return await call_remote_tool(effective, request.name, request.args, server=server, init_timeout=init_timeout, omitted=omitted(), output_schema=output_schema, server_name=server_name, connection_scope=connection_scope)

    return send
