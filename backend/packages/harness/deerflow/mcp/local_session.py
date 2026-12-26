"""The only place that starts a local (``stdio``) MCP server for the session pool."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from typing import Any

from mcp import ClientSession


def open_local_session(connection: dict[str, Any]) -> AbstractAsyncContextManager[ClientSession]:
    """A session with a server started for it, not yet initialized; the server ends with the session."""
    # Looked up at each call: tests put their own function in its place.
    from langchain_mcp_adapters.sessions import create_session

    return create_session(connection)
