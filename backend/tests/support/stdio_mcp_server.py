"""A small local MCP server without any MCP library, so it runs beside every version of one.

``ECHO`` answers a call with the arguments it received, as text that is JSON.
Its first message must be ``initialize``; it ends on any other, as strict
servers do. Start it with ``command()``.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

TOOL = {"name": "echo", "description": "Return the arguments.", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}}


def command(*, tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """``command`` and ``args`` of a server definition that starts this program."""
    return {"command": sys.executable, "args": ["-I", os.path.abspath(__file__), json.dumps(tools or [TOOL])]}


def _answer(message: dict[str, Any], tools: list[dict[str, Any]]) -> dict[str, Any]:
    method, params = message["method"], message.get("params") or {}
    if method == "initialize":
        return {"result": {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}}, "serverInfo": {"name": "stdio-stub", "version": "1"}}}
    if method == "tools/list":
        return {"result": {"tools": tools}}
    if method == "tools/call":
        return {"result": {"content": [{"type": "text", "text": json.dumps({"tool": params["name"], "arguments": params.get("arguments")})}]}}
    return {"error": {"code": -32601, "message": "Method not found"}}


def main() -> None:
    tools = json.loads(sys.argv[1])
    greeted = False
    for line in sys.stdin:
        message = json.loads(line)
        if not greeted and message.get("method") != "initialize":
            sys.exit(3)
        greeted = True
        if message.get("id") is not None and "method" in message:
            print(json.dumps({"jsonrpc": "2.0", "id": message["id"], **_answer(message, tools)}), flush=True)


if __name__ == "__main__":
    main()
