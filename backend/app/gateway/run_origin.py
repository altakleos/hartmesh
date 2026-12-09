"""Resolve the server-owned ``deerflow_origin`` of a run request.

Only two sources are trusted:

1. a server-side launcher that sets ``request.state.run_origin`` on the
   request object it builds (the scheduler, MCP notifications, extension
   handles). HTTP input can never reach ``request.state``;
2. an internal HTTP caller (the IM channel manager, authenticated with the
   internal token) that declares it in ``body.metadata``.

Every other caller gets ``None``, and run admission drops any client copy of
the key (``services.start_run``).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED, AUTH_SOURCE_INTERNAL, AUTH_SOURCE_SESSION
from deerflow.runtime.run_origin import DEERFLOW_ORIGIN_KEY, admit_origin


def resolve_request_origin(request: Any, body_metadata: Mapping | None) -> dict[str, str] | None:
    """The origin to stamp on this run, or ``None`` for interactive callers."""
    state = getattr(request, "state", None)
    host = getattr(state, "run_origin", None)
    if host is not None:
        return admit_origin(host)
    if getattr(state, "auth_source", None) == AUTH_SOURCE_INTERNAL and isinstance(body_metadata, Mapping):
        return admit_origin(body_metadata.get(DEERFLOW_ORIGIN_KEY))
    return None


REPLY_DESTINATION = "reply_destination"
INTERFACE_REQUEST = "reply_in_interface"


def stamp_reply_destination(
    config: dict[str, Any],
    request: Any,
    request_context: Mapping[str, Any] | None,
    origin: Mapping[str, str] | None,
) -> None:
    """Set a run-only prompt choice from its current authenticated request."""
    # Neither a supplied runnable configuration nor a previously read
    # checkpoint can establish where the current reply is read.
    for section in ("context", "configurable", "metadata"):
        values = config.get(section)
        if isinstance(values, dict):
            values.pop(REPLY_DESTINATION, None)
            values.pop(INTERFACE_REQUEST, None)

    if origin is not None:
        if origin.get("kind") == "im_channel":
            config.setdefault("context", {})[REPLY_DESTINATION] = "chat"
        return
    auth_source = getattr(getattr(request, "state", None), "auth_source", None)
    if auth_source not in (AUTH_SOURCE_SESSION, AUTH_SOURCE_AUTH_DISABLED):
        return
    if isinstance(request_context, Mapping) and request_context.get(INTERFACE_REQUEST) is True:
        config.setdefault("context", {})[REPLY_DESTINATION] = "interface"


__all__ = ["resolve_request_origin", "stamp_reply_destination"]
