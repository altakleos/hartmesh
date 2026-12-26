"""Stand-ins for what the product asks of an MCP server, for tests that do not speak the protocol.

``listing_of`` replaces the discovery of one server
(``deerflow.mcp.tools._list_server_tools``) by a fake that names the tools.
Tests of the wire use ``support.mcp_endpoint_stubs``, tests of a local server
``support.stdio_mcp_server``. ``remote_service`` answers calls of real remote
tools at the last place before the network, with the connection that would be
opened.
"""

from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import patch

from mcp.types import CallToolResult, TextContent, Tool


def listing_of(client):
    """Discovery through ``client(connections, tool_interceptors=…).get_tools(server_name=…)``.

    ``client`` is made for each server with that server's connection alone.
    """

    async def list_server_tools(prepared):
        made = client({prepared.server_name: prepared.connection}, tool_interceptors=prepared.tool_interceptors, tool_name_prefix=prepared.tool_name_prefix)
        return await made.get_tools(server_name=prepared.server_name)

    return list_server_tools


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
