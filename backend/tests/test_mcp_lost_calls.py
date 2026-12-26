"""A call that may have reached the service is never told as one that did not.

The service takes the call and resets the connection. Whoever reads the outcome
could otherwise repeat an action that was done. Only a call for which no
connection came about counts as not sent.
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import traceback
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import anyio
import httpx
import httpx2
import pytest
from langgraph.prebuilt.tool_node import ToolCallRequest
from support.mcp_resetting_service import Resetting, ResettingService, reset
from support.service_endpoint_stub import ServiceEndpointStub
from test_agent_execution_runtime import execution
from test_mcp_task_wire import QUESTION, SCOPE, _closed, _config, _service, _stored_task  # noqa: F401 - a fixture among them
from test_service_connection_runtime import installation as installation

from deerflow.agent_instances import connection_tools, connections
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, ConnectionOrigin
from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware
from deerflow.capabilities.business import BusinessClient
from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.mcp import remote_http, wire
from deerflow.mcp.call_outcome import CallOutcomeUnknown, CallTimedOut, unknown_outcome
from deerflow.mcp.discovery_errors import EndpointAddressRefused
from deerflow.mcp.service_questions import ServiceAsksFirst
from deerflow.mcp.task_tool_caller import McpTaskToolCaller
from deerflow.mcp.tool_call import McpError
from deerflow.mcp.tools import get_mcp_tools_by_server
from deerflow.runtime.journal import RunJournal

KINDS = ["handshake", "stateless", "sse"]
CUTS = ["at once", "midway", "stream", 502]
CHECK = "before repeating it"
NOT_REACHED = "could not be reached"
AMPLE = 60  # Seconds. Nothing waits for them; the outcome comes from the connection.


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
    tool = await synth.tool("records_echo", {"records": {**service.definition, "tool_call_timeout": AMPLE}})
    refused = await _refused(tool, text="x")
    assert refused.reason == ("failed")
    _assert_unknown(_shown(tool, refused))
    assert synth.events == [("sending", None), ("failed", refused.reason)]
    assert len(service.stub.requests_of("tools/call")) == 1


@pytest.mark.asyncio
async def test_a_chat_is_told_to_check(service):
    grouped = await get_mcp_tools_by_server(ExtensionsConfig(mcpServers={"records": service.definition}), server_names={"records"}, raise_on_error=True)
    [tool] = grouped["records"].tools
    with pytest.raises(Exception) as failed:  # noqa: B017 - its text is what counts
        await tool.ainvoke({"text": "x"})
    _assert_unknown(_shown(tool, failed.value))
    assert service.stub.url("") not in _shown(tool, failed.value)
    assert len(service.stub.requests_of("tools/call")) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", ["handshake", "stateless"])
@pytest.mark.parametrize("goes", ["reset", "ended"])
async def test_a_service_that_is_gone_when_its_answer_is_resumed_had_the_call(serves, goes, synth):
    """The attempt to resume finds no connection. That says nothing about the call before it."""
    with ResettingService() as stub:
        stub.serves, stub.cut, stub.streams, stub.goes = serves, "midway", True, goes
        tool = await synth.tool("records_echo", {"records": {"type": "http", "url": stub.url("/mcp")}})
        refused = await _refused(tool, text="x")
        _assert_unknown(_shown(tool, refused))
        assert synth.events[-1] == ("failed", "failed")
        assert len(stub.requests_of("tools/call")) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("answer", ["too large", "accepted only"])
async def test_an_answer_that_is_not_taken_does_not_look_like_a_refusal(kind, answer, synth, monkeypatch):
    """The library then ends the request in the service's name."""
    if (kind, answer) == ("sse", "accepted only"):
        pytest.skip("There it is the usual receipt.")
    monkeypatch.setattr(wire, "ANSWER_BYTES", 20_000)
    monkeypatch.setattr(remote_http, "ANSWER_BYTES", 20_000)
    with ResettingService() as stub:
        stub.serves, stub.stateless_media = "handshake" if kind == "sse" else kind, "sse"
        stub.cut = 202 if answer == "accepted only" else None
        stub.tool_answers["echo"] = {"result": {"content": [{"type": "text", "text": "x" * 30_000}]}}
        definition = {"type": "sse", "url": stub.url("/sse")} if kind == "sse" else {"type": "http", "url": stub.url("/mcp")}
        tool = await synth.tool("records_echo", {"records": definition})
        refused = await _refused(tool, text="x")
        _assert_unknown(_shown(tool, refused))
        assert synth.events[-1] == ("failed", "failed")
        assert len(stub.requests_of("tools/call")) == 1


class ResettingCatalogueService(Resetting, ServiceEndpointStub):
    cut = None


@pytest.fixture
def listed_service(installation, monkeypatch, cut):  # noqa: F811
    monkeypatch.setattr("test_service_connection_runtime.ServiceEndpointStub", ResettingCatalogueService)
    env = installation("sample-mail")
    yield env.stub, lambda: _cut(env.stub, cut)


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", ["handshake", "stateless"])
async def test_a_synth_is_told_to_check_at_a_service_of_the_list(listed_service, serves, synth):
    stub, lose = listed_service
    stub.serves = serves
    tool = await synth.tool("sample-mail_write_draft", {})
    lose()
    refused = await _refused(tool)
    _assert_unknown(_shown(tool, refused))
    assert synth.events == [("sending", None), ("failed", "failed")], "not refused, which would say that nothing was sent"
    assert len(stub.requests_of("tools/call")) == 1


@pytest.mark.asyncio
@pytest.mark.no_auto_user
@pytest.mark.parametrize("tool", ["submit_report", "status_report", "cancel_report"])
async def test_a_call_of_a_stored_task_is_told_as_unknown(service, tool):
    caller = McpTaskToolCaller(_config(service.definition, {"tool_call_timeout": AMPLE}))
    with pytest.raises(Exception) as failed:  # noqa: B017 - its text is what counts
        await caller.call_tool(server_name="reports", tool_name=tool, arguments={"task_id": "remote-1"}, **SCOPE)
    _assert_unknown(_shown(SimpleNamespace(name=tool), failed.value))
    assert len(service.stub.requests_of("tools/call")) == 1


@pytest.mark.asyncio
@pytest.mark.no_auto_user
async def test_a_stored_task_is_kept_and_asked_about_again(tmp_path, service):
    repo = await _stored_task(tmp_path)
    await _service(repo, _config(service.definition, {"tool_call_timeout": AMPLE})).run_once(now=datetime.now(UTC))
    task = await repo.get("local-1", **SCOPE, thread_incarnation="incarnation-1")
    assert task["status"] == "submitted" and CHECK in task["last_poll_error"]
    assert len(service.stub.requests_of("tools/call")) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("cut", "reason"), [("silent", "timed-out"), (408, "failed"), (404, "failed")])
async def test_a_silent_service_of_the_list_and_a_lost_session(installation, synth, monkeypatch, cut, reason):  # noqa: F811
    """404 to a call within a session says that the session is gone, and nothing about the call."""
    monkeypatch.setattr("test_service_connection_runtime.ServiceEndpointStub", ResettingCatalogueService)
    stub = installation("sample-mail").stub
    stub.serves, stub.session = ("handshake", "s-1") if cut == 404 else ("stateless", "")
    tool = await synth.tool("sample-mail_write_draft", {})
    if cut == "silent":
        monkeypatch.setattr(wire, "SILENT_SECONDS", 2.0)  # How long the service may be silent.
    stub.cut = cut
    refused = await _refused(tool)
    _assert_unknown(_shown(tool, refused))
    assert synth.events == [("sending", None), ("failed", reason)]
    assert len(stub.requests_of("tools/call")) == 1


# Shown as text of the product's own, such a part would pass a filter that looks for the library's classes.
UNREADABLE = [
    {"type": "text", "text": 5, "note": "account 4711"},
    {"type": "note", "text": "account 4711"},
    {"type": "text", "txt": "account 4711"},
    {"text": "account 4711"},
    {"type": "text", "text": "account 4711", "annotations": 5},
    {"type": "image", "data": "account 4711"},
    {"type": "audio", "data": "account 4711"},
    {"type": "resource_link", "uri": "file:///4711"},
    {"type": "resource", "resource": {"text": "account 4711"}},
    {"type": "resource", "resource": {"uri": "file:///a", "note": "account 4711"}},
    "account 4711",
]


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", ["handshake", "stateless"])
@pytest.mark.parametrize("answer", ["redirect", "nobody listed it"])
async def test_any_other_failure_after_the_call_is_unknown_too(serves, answer, monkeypatch):
    with ResettingService() as stub:
        stub.serves, stub.cut = serves, 303 if answer == "redirect" else None
        grouped = await get_mcp_tools_by_server(ExtensionsConfig(mcpServers={"records": {"type": "http", "url": stub.url("/mcp")}}), server_names={"records"}, raise_on_error=True)
        [tool] = grouped["records"].tools
        if answer == "nobody listed it":
            stub.tool_answers["echo"] = {"result": {"content": []}}
            monkeypatch.setattr(wire, "whole_answer_json", lambda *_: (_ for _ in ()).throw(NobodyListedThis("account 4711")))
        with pytest.raises(CallOutcomeUnknown) as failed:
            await tool.ainvoke({"text": "x"})
        assert len(stub.requests_of("tools/call")) == 1
    _assert_unknown(_shown(tool, failed.value))
    assert "4711" not in _shown(tool, failed.value) + "".join(traceback.format_exception(failed.value))


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", ["handshake", "stateless"])
@pytest.mark.parametrize("part", UNREADABLE, ids=str)
async def test_an_answer_with_a_part_that_cannot_be_read_is_unknown(serves, part):
    """With an interceptor or without. The readable part beside it is not shown either."""
    with ResettingService() as stub:
        stub.serves, stub.cut = serves, None
        stub.tool_answers["echo"] = {"result": {"content": [{"type": "text", "text": "done"}, part]}}
        grouped = await get_mcp_tools_by_server(ExtensionsConfig(mcpServers={"records": {"type": "http", "url": stub.url("/mcp")}}), server_names={"records"}, raise_on_error=True)
        [tool] = grouped["records"].tools
        with pytest.raises(CallOutcomeUnknown) as failed:
            await tool.ainvoke({"text": "x"})
        assert len(stub.requests_of("tools/call")) == 1
    _assert_unknown(_shown(tool, failed.value))
    assert "4711" not in "".join(traceback.format_exception(failed.value))


class NobodyListedThis(Exception):
    pass


REQUEST = httpx2.Request("POST", "https://records.example.test/mcp")


def _status(status, headers=None):
    request = httpx2.Request("POST", REQUEST.url, headers=headers)
    return httpx2.HTTPStatusError("", request=request, response=httpx2.Response(status, request=request))


def _refusal(code, message):
    return McpError(code, message)


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        *((kind(""), CallOutcomeUnknown) for kind in (httpx2.ReadError, httpx2.WriteError, httpx2.CloseError, httpx2.RemoteProtocolError, httpx2.DecodingError, OSError)),
        *((kind(), CallOutcomeUnknown) for kind in (anyio.ClosedResourceError, anyio.BrokenResourceError, anyio.EndOfStream)),
        *((kind(""), CallTimedOut) for kind in (httpx2.ReadTimeout, httpx2.WriteTimeout, TimeoutError)),
        *((kind(""), None) for kind in (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout, httpx2.ProxyError, httpx2.UnsupportedProtocol, httpx2.LocalProtocolError)),
        *((_status(status), CallOutcomeUnknown) for status in (408, 500, 503)),
        *((_status(status), None) for status in (400, 401, 403, 404, 429)),
        (_status(404, {"Mcp-Session-Id": "s-1"}), CallOutcomeUnknown),
        (_refusal(-32000, "Mailbox is full"), None),
        (wire.NotAnAnswer("no answer"), CallOutcomeUnknown),
        *((kind(""), CallOutcomeUnknown) for kind in (NobodyListedThis, RuntimeError, KeyError)),
        *((_status(status), CallOutcomeUnknown) for status in (302, 303, 307)),
        (EndpointAddressRefused("not public"), None),
        (wire.HeaderAnnotationError("too long"), None),
        (ExceptionGroup("", [ExceptionGroup("", [httpx2.ConnectError("")])]), None),
        (ExceptionGroup("", [httpx2.ConnectError(""), httpx2.ReadError("")]), CallOutcomeUnknown),
    ],
    ids=repr,
)
def test_what_a_failure_says_about_the_call(failure, expected):
    assert type(unknown_outcome(failure)) is (expected or type(None))


# --- nothing was sent ---------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", ["handshake", "stateless"])
async def test_a_call_that_cannot_be_written_down_was_not_sent(serves):
    """The library fails before the HTTP client has anything, with an error of its own."""
    with ResettingService() as stub:
        stub.serves = serves
        grouped = await get_mcp_tools_by_server(ExtensionsConfig(mcpServers={"records": {"type": "http", "url": stub.url("/mcp")}}), server_names={"records"}, raise_on_error=True)
        with pytest.raises(httpx2.ConnectError):
            await grouped["records"].tools[0].ainvoke({"text": "half a character: \ud800"})
        assert stub.requests_of("tools/call") == []


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["http", "sse"])
async def test_a_call_without_a_connection_was_not_sent(kind, synth):
    with ResettingService() as stub:
        tool = await synth.tool("records_echo", {"records": {"type": kind, "url": stub.url("/sse" if kind == "sse" else "/mcp")}})
    refused = await _refused(tool, text="x")
    assert refused.reason == "unreachable" and NOT_REACHED in _shown(tool, refused)
    assert synth.events == [("sending", None), ("failed", "unreachable")]


@pytest.mark.asyncio
async def test_a_service_that_leaves_between_the_handshake_and_the_call_got_none(synth):
    with ResettingService() as stub:
        tool = await synth.tool("records_echo", {"records": {"type": "http", "url": stub.url("/mcp")}})
        stub.requests.clear()
        stub.leaves = b'"initialize"'
        refused = await _refused(tool, text="x")
        assert len(stub.requests_of("initialize")) == 1 and stub.requests_of("tools/call") == []
    assert refused.reason == "unreachable"
    assert synth.events == [("sending", None), ("failed", "unreachable")]


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", ["handshake", "stateless"])
@pytest.mark.parametrize("status", [307, 308])
async def test_a_service_behind_a_redirect_is_listed_and_called(serves, status):
    """Many services answer ``/mcp`` with a redirect to ``/mcp/``. The client cannot read a request again that it sends on."""
    with ResettingService() as stub:
        stub.serves, stub.cut, stub.redirect_status, stub.redirects["/old"] = serves, None, status, "/mcp"
        grouped = await get_mcp_tools_by_server(ExtensionsConfig(mcpServers={"records": {"type": "http", "url": stub.url("/old")}}), server_names={"records"}, raise_on_error=True)
        assert "echo:x" in str(await grouped["records"].tools[0].ainvoke({"text": "x"}))
        assert [request.path for request in stub.requests if b'"tools/call"' in request.body] == ["/old", "/mcp"]


@pytest.fixture
def gone_after_the_first(monkeypatch):
    """Nobody can be reached any more once a service has the call."""
    send = httpx2.AsyncHTTPTransport.handle_async_request

    def watch(stub):
        async def handle(self, request):
            if stub.requests_of("tools/call"):
                raise httpx2.ConnectError("nobody there")
            return await send(self, request)

        monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", handle)

    return watch


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", ["handshake", "stateless"])
async def test_a_service_that_redirected_the_call_had_it(serves, synth, gone_after_the_first):
    with ResettingService() as stub:
        stub.serves, stub.cut, stub.redirects["/old"] = serves, None, "/mcp"
        tool = await synth.tool("records_echo", {"records": {"type": "http", "url": stub.url("/old")}})
        gone_after_the_first(stub)
        refused = await _refused(tool, text="x")
        assert len(stub.requests_of("tools/call")) == 1
    _assert_unknown(_shown(tool, refused))
    assert synth.events == [("sending", None), ("failed", "failed")]


def trying_again():
    async def intercept(request, handler):
        try:
            answer = await handler(request)
        except Exception:
            return await handler(request)
        return await handler(request) if answer.isError else answer

    return intercept


def giving_up_and_trying_again():
    async def intercept(request, handler):
        first = asyncio.create_task(handler(request))
        while not ARRIVED():
            await asyncio.sleep(0.01)
        first.cancel()
        with suppress(asyncio.CancelledError):
            await first
        return await handler(request)

    return intercept


ARRIVED = None  # Set by the test: whether the service has the first try.


def asking_elsewhere():
    async def intercept(request, handler):
        await handler(request)
        raise httpx.ConnectError("the interceptor's own service")

    return intercept


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", ["handshake", "stateless"])
@pytest.mark.parametrize(("interceptor", "first"), [("trying_again", "lost"), ("trying_again", "an error"), ("asking_elsewhere", "answered")])
async def test_a_second_try_does_not_say_that_the_first_was_not_sent(serves, interceptor, first, gone_after_the_first):
    config = {"mcpInterceptors": [f"{__name__}:{interceptor}"]}
    with ResettingService() as stub:
        stub.serves, stub.cut = serves, "at once" if first == "lost" else None
        stub.tool_answers["echo"] = {"result": {"content": [{"type": "text", "text": "busy"}], "isError": first == "an error"}}
        grouped = await get_mcp_tools_by_server(ExtensionsConfig.model_validate({"mcpServers": {"records": {"type": "http", "url": stub.url("/mcp")}}, **config}), server_names={"records"}, raise_on_error=True)
        gone_after_the_first(stub)
        with pytest.raises(CallOutcomeUnknown):
            await grouped["records"].tools[0].ainvoke({"text": "x"})
        assert len(stub.requests_of("tools/call")) == 1


@pytest.mark.asyncio
@pytest.mark.no_auto_user
async def test_a_second_try_of_a_task_does_not_say_that_the_first_was_not_sent(gone_after_the_first):
    with ResettingService() as stub:
        stub.serves = "stateless"
        config = _config({"type": "http", "url": stub.url("/mcp")}, {})
        config.__pydantic_extra__["mcpInterceptors"] = [f"{__name__}:trying_again"]
        gone_after_the_first(stub)
        with pytest.raises(CallOutcomeUnknown):
            await McpTaskToolCaller(config).call_tool(server_name="reports", tool_name="status_report", arguments={"task_id": "remote-1"}, **SCOPE)
        assert len(stub.requests_of("tools/call")) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("then", [403, None], ids=["403", "an error in the protocol"])
async def test_a_refused_second_try_says_nothing_about_a_lost_first(then):
    with ResettingService() as stub:
        stub.serves, stub.then = "stateless", then
        stub.tool_answers["echo"] = {"error": {"code": -32000, "message": "Not allowed"}}
        grouped = await get_mcp_tools_by_server(
            ExtensionsConfig.model_validate({"mcpServers": {"records": {"type": "http", "url": stub.url("/mcp")}}, "mcpInterceptors": [f"{__name__}:trying_again"]}), server_names={"records"}, raise_on_error=True
        )
        with pytest.raises(CallOutcomeUnknown):
            await grouped["records"].tools[0].ainvoke({"text": "x"})
        assert len(stub.requests_of("tools/call")) == 2, "the interceptor sent it twice"


async def _tool_with(interceptor, stub):
    config = {"mcpServers": {"records": {"type": "http", "url": stub.url("/mcp")}}, "mcpInterceptors": [f"{__name__}:{interceptor}"]}
    grouped = await get_mcp_tools_by_server(ExtensionsConfig.model_validate(config), server_names={"records"}, raise_on_error=True)
    return grouped["records"].tools[0]


@pytest.mark.asyncio
async def test_a_first_try_that_was_given_up_may_have_acted(monkeypatch, gone_after_the_first):
    with ResettingService() as stub:
        stub.serves, stub.cut = "stateless", "silent"
        tool = await _tool_with("giving_up_and_trying_again", stub)
        monkeypatch.setitem(globals(), "ARRIVED", lambda: stub.requests_of("tools/call"))
        gone_after_the_first(stub)
        with pytest.raises(CallOutcomeUnknown):
            await tool.ainvoke({"text": "x"})


@pytest.mark.asyncio
async def test_a_question_after_a_lost_first_try_is_still_asked():
    with ResettingService() as stub:
        stub.serves, stub.then = "stateless", None
        stub.tool_answers["echo"] = {"result": QUESTION}
        tool = await _tool_with("trying_again", stub)
        with pytest.raises(ServiceAsksFirst):
            await tool.ainvoke({"text": "x"})
        assert len(stub.requests_of("tools/call")) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("gone", [True, False], ids=["then no connection", "then the same again"])
async def test_an_error_in_the_protocol_can_follow_a_half_done_action(gone, gone_after_the_first):
    with ResettingService() as stub:
        stub.serves, stub.cut = "stateless", None
        stub.tool_answers["echo"] = {"error": {"code": -32603, "message": "Internal error"}}
        tool = await _tool_with("trying_again", stub)
        if gone:
            gone_after_the_first(stub)
        with pytest.raises(CallOutcomeUnknown if gone else McpError):
            await tool.ainvoke({"text": "x"})


@pytest.mark.asyncio
@pytest.mark.parametrize("first", [401, 403, 429])
async def test_a_refused_first_try_did_nothing(first, monkeypatch, gone_after_the_first):
    """Then a second one that finds no connection leaves nothing open."""
    with ResettingService() as stub:
        stub.serves, stub.cut = "stateless", first
        grouped = await get_mcp_tools_by_server(
            ExtensionsConfig.model_validate({"mcpServers": {"records": {"type": "http", "url": stub.url("/mcp")}}, "mcpInterceptors": [f"{__name__}:trying_again"]}), server_names={"records"}, raise_on_error=True
        )
        gone_after_the_first(stub)
        with pytest.raises(httpx2.ConnectError):
            await grouped["records"].tools[0].ainvoke({"text": "x"})


@pytest.mark.asyncio
@pytest.mark.no_auto_user
async def test_a_task_whose_listing_before_the_call_is_lost_was_not_sent():
    with ResettingService() as stub:
        stub.serves, stub.loses = "stateless", b'"tools/list"'
        with pytest.raises(Exception) as failed:  # noqa: B017 - its text is what counts
            await McpTaskToolCaller(_config({"type": "http", "url": stub.url("/mcp")}, {})).call_tool(server_name="reports", tool_name="status_report", arguments={"task_id": "remote-1"}, **SCOPE)
        assert len(stub.requests_of("tools/list")) == 1 and stub.requests_of("tools/call") == []
    assert CHECK not in str(failed.value)


@pytest.mark.asyncio
async def test_a_listed_service_without_a_connection_was_not_sent_anything(installation, synth, monkeypatch):  # noqa: F811
    env = installation("sample-mail")
    tool = await synth.tool("sample-mail_write_draft", {})

    async def nobody_there(*_):
        raise httpx2.ConnectError("nobody there")

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", nobody_there)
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
