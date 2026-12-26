"""Shared normalization of MCP configuration values.

The MCP tools cache, the custom-interceptor builder and the durable-task
configuration snapshot must all agree on when two configs are equivalent.
Keeping the rules here stops those three call sites from drifting apart.
"""

from __future__ import annotations

from typing import Any

# Server fields that only affect how tools are presented or routed to the
# model, never how a durable-task server is contacted or driven.
TASK_PRESENTATION_FIELDS = ("description", "routing", "tools", "tool_name_prefix")


def normalize_mcp_interceptor_paths(raw: Any) -> list[Any]:
    """Return the entries a raw ``mcpInterceptors`` value holds, faulty ones included.

    A list is used verbatim (order and duplicates preserved). Only a missing
    key, ``None`` and an empty list mean no interceptors. Anything else is one
    entry: a bare string is a path, and a value of the wrong shape is an entry
    that does not load. Read as "none", it would leave cached tools in use
    without the check that the operator meant to add.
    """
    if raw is None:
        return []
    return list(raw) if isinstance(raw, list) else [raw]


def normalize_mcp_server_config(server: Any, *, task_runtime: bool = False) -> dict[str, Any]:
    """Return a parsed server config with alias-only fields normalized away.

    ``transport`` is an MCP-spec alias for ``type``: the model validator copies
    it onto ``type`` but keeps the raw extra key (``extra="allow"``), so dropping
    it makes equivalent ``type``/``transport`` spellings compare equal. With
    ``task_runtime=True`` the presentation-only fields are dropped too, matching
    what the durable-task runtime actually depends on.
    """
    dumped = server.model_dump(mode="json")
    dumped.pop("transport", None)
    if task_runtime:
        for field in TASK_PRESENTATION_FIELDS:
            dumped.pop(field, None)
    return dumped
