"""Shared construction of MCP tool-call interceptors."""

from __future__ import annotations

import logging
from typing import Any, Literal

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.mcp.agent_auth import build_agent_auth_interceptor
from deerflow.mcp.config_normalization import normalize_mcp_interceptor_paths
from deerflow.mcp.context_headers import build_context_headers_interceptor
from deerflow.mcp.oauth import build_oauth_tool_interceptor
from deerflow.mcp.user_scoped_auth import build_user_scoped_auth_interceptor
from deerflow.reflection import resolve_variable

logger = logging.getLogger(__name__)


# The example configuration used to hold this line, so installations made from it still do.
_EXAMPLE_LINE = "my_package.mcp.auth:build_auth_interceptor"
_REMOVED_PACKAGE = "langchain_mcp_adapters"


class McpInterceptorUnavailable(RuntimeError):
    """A configured interceptor does not load. What it checks or adds is not known, so nothing is sent without it."""


def _missing_package(error: BaseException | None) -> str | None:
    while error is not None:
        if isinstance(error, ModuleNotFoundError) and error.name:
            return error.name.partition(".")[0]
        error = error.__cause__
    return None


def load_configured_interceptors(extensions_config: ExtensionsConfig, *, resolver: Any = resolve_variable, target_logger: logging.Logger = logger) -> list[Any]:
    """The operator's own ``mcpInterceptors``; raises ``McpInterceptorUnavailable`` when one does not load."""
    interceptors: list[Any] = []
    for path in normalize_mcp_interceptor_paths((extensions_config.model_extra or {}).get("mcpInterceptors")):
        if not isinstance(path, str) or not path.strip():
            # Its type alone: a misplaced value can be a credential.
            found = "an empty text" if isinstance(path, str) else type(path).__name__
            raise McpInterceptorUnavailable(f'mcpInterceptors must be a list of "module:builder" texts, and holds {found}. Repair it, or take it out if it is not needed.')
        try:
            interceptor = resolver(path)()
        except Exception as exc:
            missing = _missing_package(exc)
            if path == _EXAMPLE_LINE and missing == "my_package":
                target_logger.warning("Skipping %s in mcpInterceptors: it is the line of the example file. Remove it.", path)
                continue
            if missing == _REMOVED_PACKAGE:
                fault = f"It imports {_REMOVED_PACKAGE}, which is not part of this version any more. Import ToolCall (for MCPToolCallRequest) and ToolAnswer from deerflow.mcp.tool_call instead."
            else:
                fault = f"Loading it failed ({type(exc).__name__}). Repair it, or take it out of mcpInterceptors if it is not needed."
            raise McpInterceptorUnavailable(f"{path} in mcpInterceptors does not load. {fault}") from exc
        if callable(interceptor):
            interceptors.append(interceptor)
            target_logger.info("Loaded MCP interceptor: %s", path)
        elif interceptor is not None:
            raise McpInterceptorUnavailable(f"{path} in mcpInterceptors returned {type(interceptor).__name__} instead of a function.")
    return interceptors


def build_mcp_tool_interceptors(
    extensions_config: ExtensionsConfig,
    *,
    oauth_builder: Any = build_oauth_tool_interceptor,
    user_auth_builder: Any = build_user_scoped_auth_interceptor,
    context_headers_builder: Any = build_context_headers_interceptor,
    connection_scope: Literal["deployment", "personal"] = "deployment",
    resolver: Any = resolve_variable,
    target_logger: logging.Logger = logger,
) -> list[Any]:
    """Build OAuth, agent/user auth, context headers, then custom interceptors.

    Raises ``McpInterceptorUnavailable`` when a custom one does not load.
    """
    from deerflow.mcp.service_connections import StoredConnectionDefinition, service_connection_interceptor

    stored = [server for server in extensions_config.mcp_servers.values() if isinstance(server, StoredConnectionDefinition)]
    if stored:
        if len(extensions_config.mcp_servers) != 1 or (extensions_config.model_extra or {}).get("mcpInterceptors"):
            raise ValueError("A stored service connection requires its own discovery client.")
        return [service_connection_interceptor(stored[0])]

    interceptors: list[Any] = []
    oauth_interceptor = oauth_builder(extensions_config)
    if oauth_interceptor is not None:
        interceptors.append(oauth_interceptor)

    agent_auth_interceptor = None if connection_scope == "personal" else build_agent_auth_interceptor(extensions_config)
    if agent_auth_interceptor is not None:
        interceptors.append(agent_auth_interceptor)

    # After OAuth so a server declaring both gets the per-user credential:
    # interceptors wrap outermost-first, so the later-registered user-scoped
    # override runs closer to the transport and wins the final header value.
    user_auth_interceptor = user_auth_builder(extensions_config)
    if user_auth_interceptor is not None:
        interceptors.append(user_auth_interceptor)

    # Last of the built-ins, by the same rule: a credential the caller chose for
    # this one request is more specific than a configured per-user or per-server
    # credential, so it must win the final header value for a server declaring
    # more than one source.
    context_headers_interceptor = context_headers_builder(extensions_config)
    if context_headers_interceptor is not None:
        interceptors.append(context_headers_interceptor)

    interceptors.extend(load_configured_interceptors(extensions_config, resolver=resolver, target_logger=target_logger))
    return interceptors


def compose_tool_interceptors(interceptors: list[Any], base_handler: Any) -> Any:
    """Compose interceptors onion-style around ``base_handler``: first = outermost.

    The later-registered interceptor runs closer to the transport, so its
    header writes win over earlier ones — the property user-scoped auth relies
    on to override an OAuth-injected credential. This is the single wrap
    convention; the session-pool tool path composes through here so tests that
    pin the override property exercise the production composition.
    """
    handler = base_handler
    for interceptor in reversed(interceptors):
        outer = handler

        async def wrapped(req: Any, _i: Any = interceptor, _h: Any = outer) -> Any:
            return await _i(req, _h)

        handler = wrapped
    return handler
