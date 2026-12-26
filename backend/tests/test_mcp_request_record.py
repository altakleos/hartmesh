"""The requests that leave for a remote MCP server, compared with a stored record.

``fixtures/mcp_requests.json`` holds every request of a listing, of calls and
of a durable task's call, for each kind of server. A changed library or
client shows here as a difference to be read, above all one ``tools/call``
more. To store a new record: ``python tests/test_mcp_request_record.py``.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from support.mcp_endpoint_stubs import EndpointStub

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.mcp import wire
from deerflow.mcp.task_tool_caller import McpTaskToolCaller
from deerflow.mcp.tool_call import ToolCall

RECORD = Path(__file__).parent / "fixtures" / "mcp_requests.json"
KINDS = ["stateless", "handshake", "sse"]
# Differ from run to run or from release to release, or belong to the HTTP library.
LEFT_OUT = {"accept-encoding", "connection", "content-length", "host", "user-agent"}
REFUSALS = {"tool error": {"content": [{"type": "text", "text": "No"}], "isError": True}, "protocol error": {"code": -32602, "message": "Unknown field"}, "server error": {"code": -32603, "message": "Internal error"}}


def _line(request) -> dict:
    headers = {name: value for name, value in sorted(request.headers.items()) if name not in LEFT_OUT}
    line = {"request": f"{request.method} {request.path.split('?')[0]}", "headers": headers}
    if request.body:
        body = json.loads(request.body)
        body.pop("jsonrpc")
        if "id" in body:
            body["id"] = "id"
        for client in (body.get("params", {}).get("clientInfo"), body.get("params", {}).get("_meta", {}).get("io.modelcontextprotocol/clientInfo")):
            if client:
                client.update(name="product", version="release")
        line["body"] = body
    return line


async def _record(kind: str) -> dict[str, list[dict]]:
    wire.forms.clear()
    with EndpointStub() as stub:
        stub.serves = "handshake" if kind == "sse" else kind
        stub.input_schema = {"type": "object", "properties": {"text": {"type": "string", "x-mcp-header": "Text"}}}
        connection = {"transport": "sse", "url": stub.url("/sse")} if kind == "sse" else {"transport": "http", "url": stub.url("/mcp")}
        connection["headers"] = {"Authorization": "Bearer sample"}
        send = wire.remote_call_interceptor(connection, server="address", init_timeout=10, server_name="records")
        steps: dict[str, list[dict]] = {}

        async def step(name, work):
            before = len(stub.requests)
            try:
                await work
            except wire.McpError:
                pass
            steps[name] = [_line(request) for request in stub.requests[before:]]

        await step("first listing", wire.list_remote_tools(connection, server="address"))
        await step("next listing", wire.list_remote_tools(connection, server="address"))

        def call(**changes):
            return send(ToolCall(name="echo", args={"text": "one"}, server_name="records", **changes), None, input_schema=stub.input_schema)

        await step("call", call())
        await step("call with a person's header", call(headers={"authorization": "Bearer person"}))
        for name, answer in REFUSALS.items():
            stub.tool_answers["echo"] = {"error": answer} if "code" in answer else {"result": answer}
            await step(f"call, {name}", call())
        stub.tool_answers.clear()

        config = ExtensionsConfig.model_validate({"mcpServers": {"records": {"type": connection["transport"], "url": connection["url"], "headers": connection["headers"]}}})
        caller = McpTaskToolCaller(config)
        for name in ("task, first call after a start", "task, next call"):
            await step(name, caller.call_tool(server_name="records", tool_name="echo", arguments={"text": "one"}, user_id="user-1", thread_id="thread-1"))
        return steps


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
async def test_the_requests_are_the_recorded_ones(kind, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    recorded = json.loads(RECORD.read_text(encoding="utf-8"))[kind]
    sent = await _record(kind)
    assert list(sent) == list(recorded)
    for step, requests in sent.items():
        assert requests == recorded[step], step
        assert sum(request.get("body", {}).get("method") == "tools/call" for request in requests) == ("listing" not in step)


if __name__ == "__main__":
    with patch.dict("os.environ", {"NO_PROXY": "127.0.0.1,localhost"}):
        RECORD.parent.mkdir(exist_ok=True)
        RECORD.write_text(json.dumps({kind: asyncio.run(_record(kind)) for kind in KINDS}, indent=1) + "\n", encoding="utf-8")
