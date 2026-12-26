"""The only place that starts a local (``stdio``) MCP server.

The first message is always ``initialize``, which the caller sends: some
servers end on any other.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client

from deerflow.community.endpoint_policy import tenant_written

logger = logging.getLogger(__name__)

_REFERENCE = re.compile(r"\$\{([^}]+)\}")
_MAX_PAGES = 1000


def with_environment(connection: dict[str, Any], *, domain: Literal["deployment", "personal"]) -> dict[str, Any]:
    """The connection with ``${NAME}`` in the values of ``env`` filled in from the Gateway's environment.

    Only for a connection that the operator wrote. In a person's own, and in
    every one where tenants write connections, the text stays as it is: filled
    in, it would hand the writer the Gateway's secrets. ``$NAME`` is always
    literal here, and so is a name that is not set.
    """
    env = connection.get("env")
    if not env or domain == "personal" or tenant_written():
        return connection
    filled = {}
    for key, value in env.items():
        filled[key] = _REFERENCE.sub(lambda found: os.environ.get(found[1], found[0]), value)
        if missing := [name for name in _REFERENCE.findall(value) if name not in os.environ]:
            logger.warning("env %r of a local MCP server names variables that are not set: %s", key, ", ".join(missing))
    return {**connection, "env": filled}


@asynccontextmanager
async def open_local_session(connection: dict[str, Any]) -> AsyncIterator[ClientSession]:
    """A session with a server started for it, not yet initialized; the server ends with the session."""
    server = StdioServerParameters(command=connection["command"], args=connection["args"], env=connection.get("env"), cwd=connection.get("cwd"))
    async with stdio_client(server) as (read, write), ClientSession(read, write) as session:
        yield session


async def list_local_tools(connection: dict[str, Any]) -> list[types.Tool]:
    """Every page of ``tools/list``, from a server started for this listing alone."""
    tools: list[types.Tool] = []
    async with open_local_session(connection) as session:
        await session.initialize()
        cursor = None
        for _ in range(_MAX_PAGES):
            page = await session.list_tools(cursor=cursor)
            tools.extend(page.tools)
            cursor = page.nextCursor
            if not cursor:
                return tools
    raise RuntimeError(f"Reached max of {_MAX_PAGES} iterations while listing tools.")
