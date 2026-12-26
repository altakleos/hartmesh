"""A call that may have reached the service is never told as one that did not.

The service takes the call and resets the connection. Whoever reads the outcome
could otherwise repeat an action that was done. Only a call for which no
connection came about counts as not sent.
"""

from __future__ import annotations

import json
import socket
import threading
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from langgraph.prebuilt.tool_node import ToolCallRequest
from support.mcp_resetting_service import Resetting, ResettingService, reset
from support.service_endpoint_stub import ServiceEndpointStub
from test_agent_execution_runtime import execution
from test_mcp_task_wire import SCOPE, _closed, _config, _service, _stored_task  # noqa: F401 - a fixture among them
from test_service_connection_runtime import installation as installation

from deerflow.agent_instances import connection_tools, connections
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, ConnectionOrigin
from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware
from deerflow.capabilities.business import BusinessClient
from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.mcp.task_tool_caller import McpTaskToolCaller
from deerflow.mcp.tools import get_mcp_tools_by_server
from deerflow.runtime.journal import RunJournal

KINDS = ["handshake", "stateless", "sse"]
CUTS = ["at once", "midway", "stream", 502]
CHECK = "before repeating it"
NOT_REACHED = "could not be reached"


@pytest.fixture(params=CUTS, ids=str)
def cut(request):
    return request.param


@pytest.fixture(params=KINDS)
def service(request, cut):
    if request.param == "sse" and cut in ("stream", 502):
        pytest.skip("The answer always comes on the stream, and a refused message ends nothing there.")
    with ResettingService() as stub:
        stub.serves = "handshake" if request.param == "sse" else request.param
        _cut(stub, cut)
        yield SimpleNamespace(stub=stub, definition={"type": "sse", "url": stub.url("/sse")} if request.param == "sse" else {"type": "http", "url": stub.url("/mcp")})


# Version 1 of the protocol library waits on when an answer breaks off in the handshake form. Then the time limit of the call decides.
def _waits(service):
    return service.stub.serves == "handshake" and service.definition["type"] == "http" and service.stub.cut == "midway"


def _cut(stub, cut):
    stub.cut, stub.streams = ("midway", True) if cut == "stream" else (cut, False)


def _shown(tool, error):
    """What the model reads."""
    return ToolErrorHandlingMiddleware.build_error_message(ToolCallRequest(tool_call={"name": tool.name, "args": {}, "id": "call-1"}, tool=tool, state={}, runtime=None), error).content


def _assert_unknown(text):
    assert CHECK in text and NOT_REACHED not in text
    assert "alternative tool" not in text


@pytest.fixture
def synth(tmp_path, monkeypatch):
    """A synth that may use company connections; ``events`` is what its history keeps of the calls."""
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(tmp_path / "extensions.json"))
    monkeypatch.delenv("DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", raising=False)
    monkeypatch.setattr(connection_tools, "connections_enabled", lambda: True)
    bound = replace(execution(), connection_origin=ConnectionOrigin("message"))
    monkeypatch.setattr(type(bound), "validate", AsyncMock())
    events = []

    class Journal(RunJournal):
        async def record_connection_call(self, changes):
            events.append((changes["outcome"], changes["reason"]))

    monkeypatch.setattr(connection_tools, "get_runtime", lambda: SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: bound, "__run_journal": object.__new__(Journal)}))

    async def tool(name, servers):
        (tmp_path / "extensions.json").write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
        [row] = connections.list_connections(bound.instance.id, manager=True)
        connections.change_grant(bound.instance.id, row["id"], "owner", give=True)
        tools, _ = await connection_tools.issue_connection_tools(bound)
        return next(tool for tool in tools if tool.name == name)

    return SimpleNamespace(tool=tool, events=events)


async def _refused(tool, **arguments):
    with pytest.raises(connection_tools.ConnectionRefused) as refused:
        await tool.ainvoke({"type": "tool_call", "name": tool.name, "id": "call-1", "args": arguments}, {})
    return refused.value


@pytest.mark.asyncio
async def test_a_synth_is_told_to_check(service, synth):
    tool = await synth.tool("records_echo", {"records": {**service.definition, "tool_call_timeout": 2}})
    refused = await _refused(tool, text="x")
    assert refused.reason == ("timed-out" if _waits(service) else "failed")
    _assert_unknown(_shown(tool, refused))
    assert synth.events == [("sending", None), ("failed", refused.reason)]
    assert len(service.stub.requests_of("tools/call")) == 1


@pytest.mark.asyncio
async def test_a_chat_is_told_to_check(service):
    if _waits(service):
        pytest.skip("Nothing ends this call.")
    grouped = await get_mcp_tools_by_server(ExtensionsConfig(mcpServers={"records": service.definition}), server_names={"records"}, raise_on_error=True)
    [tool] = grouped["records"].tools
    with pytest.raises(Exception) as failed:  # noqa: B017 - its text is what counts
        await tool.ainvoke({"text": "x"})
    _assert_unknown(_shown(tool, failed.value))
    assert service.stub.url("") not in _shown(tool, failed.value)
    assert len(service.stub.requests_of("tools/call")) == 1


class ResettingCatalogueService(Resetting, ServiceEndpointStub):
    cut = None


@pytest.fixture
def listed_service(installation, monkeypatch, cut):  # noqa: F811
    monkeypatch.setattr("test_service_connection_runtime.ServiceEndpointStub", ResettingCatalogueService)
    env = installation("sample-mail")
    yield env.stub, lambda: _cut(env.stub, cut)


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", ["handshake", "stateless"])
async def test_a_synth_is_told_to_check_at_a_service_of_the_list(listed_service, serves, synth, monkeypatch):
    stub, lose = listed_service
    dispatch = connection_tools._dispatch
    monkeypatch.setattr(connection_tools, "_dispatch", lambda tool, request, config, _timeout, binding: dispatch(tool, request, config, 3, binding))
    stub.serves = serves
    tool = await synth.tool("sample-mail_write_draft", {})
    lose()
    refused = await _refused(tool)
    _assert_unknown(_shown(tool, refused))
    waited = serves == "handshake" and stub.cut == "midway"
    assert synth.events == [("sending", None), ("failed", "timed-out" if waited else "failed")], "not refused, which would say that nothing was sent"
    assert len(stub.requests_of("tools/call")) == 1


@pytest.mark.asyncio
@pytest.mark.no_auto_user
@pytest.mark.parametrize("tool", ["submit_report", "status_report", "cancel_report"])
async def test_a_call_of_a_stored_task_is_told_as_unknown(service, tool):
    caller = McpTaskToolCaller(_config(service.definition, {"tool_call_timeout": 2}))
    with pytest.raises(Exception) as failed:  # noqa: B017 - its text is what counts
        await caller.call_tool(server_name="reports", tool_name=tool, arguments={"task_id": "remote-1"}, **SCOPE)
    _assert_unknown(_shown(SimpleNamespace(name=tool), failed.value))
    assert len(service.stub.requests_of("tools/call")) == 1


@pytest.mark.asyncio
@pytest.mark.no_auto_user
async def test_a_stored_task_is_kept_and_asked_about_again(tmp_path, service):
    repo = await _stored_task(tmp_path)
    await _service(repo, _config(service.definition, {"tool_call_timeout": 2})).run_once(now=datetime.now(UTC))
    task = await repo.get("local-1", **SCOPE, thread_incarnation="incarnation-1")
    assert task["status"] == "submitted" and CHECK in task["last_poll_error"]
    assert len(service.stub.requests_of("tools/call")) == 1


# --- nothing was sent ---------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["http", "sse"])
async def test_a_call_without_a_connection_was_not_sent(kind, synth):
    with ResettingService() as stub:
        tool = await synth.tool("records_echo", {"records": {"type": kind, "url": stub.url("/sse" if kind == "sse" else "/mcp")}})
    refused = await _refused(tool, text="x")
    assert refused.reason == "unreachable" and NOT_REACHED in _shown(tool, refused)
    assert synth.events == [("sending", None), ("failed", "unreachable")]


@pytest.mark.asyncio
async def test_a_listed_service_without_a_connection_was_not_sent_anything(installation, synth, monkeypatch):  # noqa: F811
    from deerflow.mcp import personal_network

    env = installation("sample-mail")
    tool = await synth.tool("sample-mail_write_draft", {})

    async def nobody_there(*_):
        raise httpx.ConnectError("nobody there")

    monkeypatch.setattr(personal_network.httpx.AsyncHTTPTransport, "handle_async_request", nobody_there)
    assert (await _refused(tool)).reason == "unreachable"
    assert synth.events[-1] == ("refused", "unreachable")
    assert env.stub.requests_of("tools/call") == []


# --- bundled business tools ----------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("begun", [False, True])
async def test_a_bundled_business_tool_says_that_the_delivery_is_unknown(begun):
    listener = socket.create_server(("127.0.0.1", 0))
    received = []

    def serve():
        connection, _ = listener.accept()
        connection.settimeout(5)
        data = b""
        while b"ada@example.test" not in data:
            data += connection.recv(65536)
        received.append(data)
        if begun:
            connection.sendall(b'HTTP/1.1 201 Created\r\nContent-Type: application/json\r\nContent-Length: 500\r\n\r\n{"id": ')
        reset(connection)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()

    class Here(httpx.AsyncHTTPTransport):
        async def handle_async_request(self, request):
            request.url = request.url.copy_with(scheme="http", host="127.0.0.1", port=listener.getsockname()[1])
            return await super().handle_async_request(request)

    async with httpx.AsyncClient(transport=Here()) as client:
        with pytest.raises(ValueError, match="^hubspot: network request failed; delivery may be unknown, check before retrying$"):
            await BusinessClient("hubspot", {"access_token": "sample-token"}, client).create_contact("ada@example.test")
    thread.join(5)
    listener.close()
    assert len(received) == 1
