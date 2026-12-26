"""Credential-safe categories for reporting a single MCP discovery attempt."""

from typing import Literal

import httpx
import httpx2

DiscoveryReason = Literal["changed", "busy", "refused", "unreachable", "not-mcp", "timeout", "bad-token-format", "address-not-public", "interceptor-unavailable"]


class InvalidCredentialHeader(ValueError):
    """A configured or fetched credential cannot form an HTTP header."""


class EndpointAddressRefused(ValueError):
    """The HTTP transport rejected the address under its endpoint policy."""


class NotAnMcpMessage(ValueError):
    """An answer of another kind, such as a page, with the status of a good one."""


def discovery_failure(error: Exception) -> DiscoveryReason:
    from deerflow.mcp.interceptors import McpInterceptorUnavailable
    from deerflow.mcp.oauth import McpOAuthReauthorizationRequired
    from deerflow.mcp.tasks.runtime import McpTaskConfigurationError

    # AnyIO's session transport reports the initial connection exception inside
    # a task group. Select a specific category without inspecting remote text.
    if isinstance(error, ExceptionGroup):
        reasons = {discovery_failure(child) for child in error.exceptions}
        for reason in ("address-not-public", "bad-token-format", "refused", "timeout", "unreachable", "changed"):
            if reason in reasons:
                return reason
        return "not-mcp"
    if isinstance(error, McpInterceptorUnavailable):
        return "interceptor-unavailable"
    if isinstance(error, EndpointAddressRefused):
        return "address-not-public"
    if isinstance(error, InvalidCredentialHeader):
        return "bad-token-format"
    if isinstance(error, McpOAuthReauthorizationRequired) or isinstance(error, httpx.HTTPStatusError | httpx2.HTTPStatusError) and error.response.status_code in (401, 403):
        return "refused"
    if isinstance(error, (TimeoutError, httpx.TimeoutException, httpx2.TimeoutException)):
        return "timeout"
    if isinstance(error, (OSError, httpx.NetworkError, httpx2.NetworkError)):
        return "unreachable"
    if isinstance(error, McpTaskConfigurationError):
        return "changed"
    return "not-mcp"
