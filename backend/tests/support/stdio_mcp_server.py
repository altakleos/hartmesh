"""A small local MCP server without any MCP library, so it runs beside every version of one.

It answers a call with the arguments it received, as text that is JSON, or
with the ``answer`` it was given. Its first message must be ``initialize``; it
ends on any other, as strict servers do. Start it with ``command()``.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

TOOL = {"name": "echo", "description": "Return the arguments.", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}}


def command(
    *, tools: list[dict[str, Any]] | None = None, answer: dict[str, Any] | None = None, writes: str | None = None, calls: str | None = None, delay: float = 0, environment: str | None = None, processes: str | None = None
) -> dict[str, Any]:
    """``command`` and ``args`` of a server definition that starts this program.

    ``answer`` is the result of every call. Each call writes a file at
    ``writes``, adds a line with its name and arguments to ``calls`` and waits
    ``delay`` seconds; a call that was given up adds ``cancelled``.
    ``environment`` names a variable whose value is the
    answer instead. The program adds its process id to ``processes``.
    """
    script = {"tools": tools or [TOOL], "answer": answer, "writes": writes, "calls": calls, "delay": delay, "environment": environment, "processes": processes}
    return {"command": sys.executable, "args": ["-I", os.path.abspath(__file__), json.dumps(script)]}


def _call(params: dict[str, Any], script: dict[str, Any]) -> dict[str, Any]:
    if script["writes"]:
        Path(script["writes"]).parent.mkdir(parents=True, exist_ok=True)
        Path(script["writes"]).write_bytes(b"report")
    if script["calls"]:
        with open(script["calls"], "a", encoding="utf-8") as log:
            log.write(json.dumps([params["name"], params.get("arguments")]) + "\n")
    time.sleep(script["delay"])
    if script["environment"]:
        return {"content": [{"type": "text", "text": os.environ.get(script["environment"], "")}]}
    return script["answer"] or {"content": [{"type": "text", "text": json.dumps({"tool": params["name"], "arguments": params.get("arguments")})}]}


def _answer(message: dict[str, Any], script: dict[str, Any]) -> dict[str, Any]:
    method, params = message["method"], message.get("params") or {}
    if method == "initialize":
        return {"result": {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}}, "serverInfo": {"name": "stdio-stub", "version": "1"}}}
    if method == "tools/list":
        return {"result": {"tools": script["tools"]}}
    if method == "tools/call":
        return {"result": _call(params, script)}
    return {"error": {"code": -32601, "message": "Method not found"}}


def main() -> None:
    script = json.loads(sys.argv[1])
    if script["processes"]:
        with open(script["processes"], "a", encoding="utf-8") as log:
            log.write(f"{os.getpid()}\n")
    greeted = False
    for line in sys.stdin:
        message = json.loads(line)
        if not greeted and message.get("method") != "initialize":
            sys.exit(3)
        greeted = True
        if message.get("method") == "notifications/cancelled" and script["calls"]:
            with open(script["calls"], "a", encoding="utf-8") as log:
                log.write("cancelled\n")
        if message.get("id") is not None and "method" in message:
            print(json.dumps({"jsonrpc": "2.0", "id": message["id"], **_answer(message, script)}), flush=True)


if __name__ == "__main__":
    main()
