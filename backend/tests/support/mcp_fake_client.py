"""Stand-ins for what the product asks of an MCP server, for tests that do not speak the protocol.

``listing_of`` replaces the discovery of one server
(``deerflow.mcp.tools._list_server_tools``) by a fake that names the tools.
Tests of the wire use ``support.mcp_endpoint_stubs``, tests of a local server
``support.stdio_mcp_server``. ``remote_service`` answers calls of real remote
tools at the last place before the network, with the connection that would be
opened.
"""

from __future__ import annotations

from contextlib import asynccontextmanager, contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from langchain_core.tools import StructuredTool
from mcp.types import CallToolResult, TextContent, Tool

from deerflow.mcp.stateless_http import Finding
from deerflow.mcp.tool_call import McpTool


def listing_of(client):
    """Discovery through ``client(connections, tool_interceptors=…).get_tools(server_name=…)``.

    ``client`` is made for each server with that server's connection alone.
    """

    async def list_server_tools(prepared):
        made = client({prepared.server_name: prepared.connection}, tool_interceptors=prepared.tool_interceptors, tool_name_prefix=prepared.tool_name_prefix)
        return [named_at(tool, prepared.server_name, prefixed=prepared.tool_name_prefix) for tool in await made.get_tools(server_name=prepared.server_name)]

    return list_server_tools


def named_at(tool, server_name, *, prefixed=True):
    """A fake tool that knows its name at *server_name*, as every tool that discovery builds does."""
    if not isinstance(tool, StructuredTool) or isinstance(tool, McpTool):
        return tool
    fields = {name: getattr(tool, name) for name in StructuredTool.model_fields}
    return McpTool(**fields, server_name=server_name, remote_name=tool.name.removeprefix(f"{server_name}_") if prefixed else tool.name)


@contextmanager
def remote_service(opened, *, tool="act"):
    """Every remote server has one *tool*, which answers ``done``; ``opened(connection)`` sees each call's connection."""

    async def listed(connection, **_kwargs):
        return [Tool(name=tool, inputSchema={"type": "object", "properties": {}})]

    async def called(connection, name, arguments, **_kwargs):
        opened(connection)
        return CallToolResult(content=[TextContent(type="text", text="done")])

    with patch("deerflow.mcp.tools.list_remote_tools", listed), patch("deerflow.mcp.wire.call_remote_tool", called):
        yield


@contextmanager
def remote_sessions(open_session):
    """``open_remote_session`` through ``open_session(connection)``, whose session has ``initialize`` and ``call_tool(name, arguments)``.

    Every service then speaks the handshake form. A fake answer is a library
    result, or a text for tests that do not look at it.
    """

    class Session:
        def __init__(self, session):
            self._session = session

        async def initialize(self):
            await self._session.initialize()
            return SimpleNamespace(protocolVersion="2025-11-25")

        async def send_request(self, request, _result_type):
            params = request.root.params
            result = await self._session.call_tool(params.name, params.arguments)
            return CallToolResult(content=[TextContent(type="text", text=result)]) if isinstance(result, str) else result

    @asynccontextmanager
    async def opened(connection, _identity):
        async with open_session(connection) as session:
            yield Session(session)

    async def handshake(*_args, **_kwargs):
        return Finding(False, "not-listed", True)

    with patch("deerflow.mcp.wire.open_remote_session", opened), patch("deerflow.mcp.stateless_http.ask", handshake):
        yield open_session
