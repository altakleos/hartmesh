"""One real server with one tool and one answer, local or remote, for tests of what becomes of an answer."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from support.mcp_endpoint_stubs import EndpointStub
from support.stdio_mcp_server import command

NO_ARGUMENTS = {"type": "object", "properties": {}}


@contextmanager
def answering_server(transport: str, folder: Path, *, tool: str, answer: dict[str, Any], writes: Path | None = None) -> Iterator[SimpleNamespace]:
    """A ``stdio`` or ``http`` server: its ``definition``, and ``calls()``, the names and arguments it was called with."""
    if transport == "stdio":
        log = folder / "mcp-calls.jsonl"
        local = command(tools=[{"name": tool, "inputSchema": NO_ARGUMENTS}], answer=answer, writes=str(writes) if writes else None, calls=str(log))
        yield SimpleNamespace(definition={"type": "stdio", **local}, calls=lambda: [tuple(json.loads(line)) for line in log.read_text(encoding="utf-8").splitlines()])
        return
    with EndpointStub() as stub:
        stub.tool_name, stub.input_schema = tool, NO_ARGUMENTS
        stub.tool_answers[tool] = {"result": answer}
        yield SimpleNamespace(definition={"type": "http", "url": stub.url("/mcp")}, calls=lambda: [(request["params"]["name"], request["params"]["arguments"]) for request in stub.requests_of("tools/call")])
