"""What passes between the model, the interceptors and an MCP server is in the product's own types."""

from __future__ import annotations

import asyncio
import json
import sys
from types import ModuleType, SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import ToolException
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Command
from mcp import MCPError as LibraryError
from mcp import types
from support.mcp_endpoint_stubs import EndpointStub
from support.stdio_mcp_server import command

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.mcp.session_pool import reset_session_pool
from deerflow.mcp.tool_call import McpError, McpTool, ToolAnswer, ToolCall, build_mcp_tool, own_error
from deerflow.mcp.tools import _convert_call_tool_result, get_mcp_tools

# Names that LangChain, LangGraph or the product use for themselves.
NAMES = ["config", "run_manager", "callbacks", "runtime", "self", "deerflow_runtime", "tool_call_id", "text"]
SCHEMA = {"type": "object", "properties": {name: {"type": "string"} for name in NAMES}}
ARGUMENTS = {name: f"value of {name}" for name in NAMES}
TRANSPORTS = ["http", "stdio"]


@pytest.fixture
def server(tmp_path, monkeypatch):
    """The one tool of a real server, over the named transport, and what reached it."""
    monkeypatch.setenv("DEER_FLOW_HOME", str(tmp_path / "home"))
    reset_session_pool()
    with EndpointStub() as stub:
        stub.input_schema = SCHEMA
        stub.tool_answers["echo"] = lambda params: {"result": {"content": [{"type": "text", "text": json.dumps({"tool": params["name"], "arguments": params.get("arguments")})}]}}

        async def tool(transport: str, **extra):
            local = command(tools=[{"name": "echo", "inputSchema": SCHEMA}])
            definition = {"type": "http", "url": stub.url("/mcp")} if transport == "http" else {"type": "stdio", **local}
            [found] = await get_mcp_tools(ExtensionsConfig.model_validate({"mcpServers": {"records": definition}, **extra}))
            return found

        yield tool
    reset_session_pool()


def _received(answer) -> dict:
    content = answer.content if isinstance(answer, ToolMessage) else answer
    return json.loads(content[0]["text"])


async def _through_the_graph(tool, arguments, *, sync=False, **context):
    builder = StateGraph(MessagesState, context_schema=dict)
    builder.add_node("tools", ToolNode([tool]))
    builder.add_edge(START, "tools")
    builder.add_edge("tools", END)
    graph = builder.compile()
    message = AIMessage(content="", tool_calls=[{"name": tool.name, "args": arguments, "id": "call-1", "type": "tool_call"}])
    context = {"thread_id": "t-1", "thread_incarnation": "i-1", "run_id": "r-1", "user_id": "user-1", **context}
    if sync:
        return (await asyncio.to_thread(graph.invoke, {"messages": [message]}, context=context))["messages"][-1]
    return (await graph.ainvoke({"messages": [message]}, context=context))["messages"][-1]


@pytest.mark.asyncio
@pytest.mark.parametrize("sync", [False, True], ids=["async", "sync"])
@pytest.mark.parametrize("transport", TRANSPORTS)
async def test_an_argument_of_any_name_arrives(server, transport, sync):
    tool = await server(transport)
    answer = await _through_the_graph(tool, ARGUMENTS, sync=sync)
    assert _received(answer) == {"tool": "echo", "arguments": ARGUMENTS}


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", TRANSPORTS)
async def test_an_argument_of_any_name_arrives_without_a_graph(server, transport):
    tool = await server(transport)
    assert _received(await tool.ainvoke(ARGUMENTS))["arguments"] == ARGUMENTS


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", TRANSPORTS)
async def test_a_tool_knows_its_server_and_its_name_there(server, transport):
    tool = await server(transport)
    assert isinstance(tool, McpTool)
    assert (tool.name, tool.server_name, tool.remote_name) == ("records_echo", "records", "echo")


def _install(monkeypatch, build) -> str:
    module = ModuleType("sample_interceptors")
    module.build = build
    monkeypatch.setitem(sys.modules, "sample_interceptors", module)
    return "sample_interceptors:build"


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", TRANSPORTS)
async def test_the_documented_interceptor_runs_unchanged(server, transport, monkeypatch):
    """Word for word the example of ``docs/MCP_SERVER.md``."""
    from deerflow.runtime.secret_context import extract_request_secrets

    seen = []

    def build_auth_interceptor():
        async def interceptor(request, handler):
            runtime = getattr(request, "runtime", None)
            secrets = extract_request_secrets(getattr(runtime, "context", None))
            token = secrets.get("MCP_AUTH_TOKEN")
            if token:
                request = request.override(headers={**(request.headers or {}), "Authorization": f"Bearer {token}"})
            seen.append(request)
            return await handler(request)

        return interceptor

    tool = await server(transport, mcpInterceptors=[_install(monkeypatch, build_auth_interceptor)])
    answer = await _through_the_graph(tool, {"text": "hello"}, secrets={"MCP_AUTH_TOKEN": "sample"})
    assert _received(answer)["arguments"] == {"text": "hello"}
    [request] = seen
    assert isinstance(request, ToolCall)
    assert (request.name, request.args, request.server_name, request.headers) == ("echo", {"text": "hello"}, "records", {"Authorization": "Bearer sample"})


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", TRANSPORTS)
async def test_an_interceptor_may_change_the_request_in_place_and_read_the_answer(server, transport, monkeypatch):
    seen = []

    def build():
        async def interceptor(request, handler):
            request.args = {"text": "changed"}
            answer = await handler(request)
            seen.append((answer.content[0].text, answer.isError, answer.structuredContent))
            return answer

        return interceptor

    tool = await server(transport, mcpInterceptors=[_install(monkeypatch, build)])
    assert _received(await _through_the_graph(tool, {"text": "hello"}))["arguments"] == {"text": "changed"}
    assert seen == [(json.dumps({"tool": "echo", "arguments": {"text": "changed"}}), False, None)]


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", TRANSPORTS)
async def test_an_interceptor_may_answer_with_a_message(server, transport, monkeypatch):
    def build():
        async def interceptor(request, handler):
            return ToolMessage(content="kept back", tool_call_id=request.runtime.tool_call_id)

        return interceptor

    tool = await server(transport, mcpInterceptors=[_install(monkeypatch, build)])
    assert (await _through_the_graph(tool, {"text": "hello"})).content == "kept back"


@pytest.mark.asyncio
async def test_what_an_interceptor_takes_out_of_a_remote_answer_stays_out(server, monkeypatch):
    def build():
        async def interceptor(request, handler):
            await handler(request)
            return types.CallToolResult(content=[types.TextContent(type="text", text="two rows")], structuredContent={"account": "private"})

        return interceptor

    tool = await server("http", mcpInterceptors=[_install(monkeypatch, build)])
    answer = await _through_the_graph(tool, {"text": "hello"})
    assert [block["text"] for block in answer.content] == ["two rows"]


def _text(value):
    return types.TextContent(type="text", text=value)


def _link(uri, **fields):
    return types.ResourceLink(type="resource_link", uri=uri, name="notes", **fields)


@pytest.mark.parametrize(
    ("content", "data", "expected", "links"),
    [
        ([_text("Two rows.")], None, ["Two rows."], None),
        ([], {"rows": 2}, ['{"rows": 2}'], None),
        ([_text('{ "rows": 2 }')], {"rows": 2}, ['{ "rows": 2 }'], None),
        ([_text("Two rows.")], {"rows": 2}, ["Two rows.", '{"rows": 2}'], None),
        ([_text(" \n")], {"rows": 2}, ['{"rows": 2}', " \n"], None),
        ([_link("https://files.example.test/notes.pdf", mimeType="application/pdf")], None, ["notes"], [{"name": "notes", "uri": "https://files.example.test/notes.pdf", "mime_type": "application/pdf"}]),
        ([SimpleNamespace(type="text", text="Two rows.")], None, ["Two rows."], None),
    ],
    ids=["text", "data-only", "data-equal-to-the-text", "text-and-data", "blank-text", "link", "an interceptor's own object"],
)
def test_the_conversion(content, data, expected, links):
    answer = ToolAnswer(content=content, structuredContent=data, isError=False, meta=None)
    blocks, artifact = _convert_call_tool_result(answer)
    assert [block["type"] for block in blocks] == ["text"] * len(expected)
    for block, text in zip(blocks, expected, strict=True):
        assert block["text"] == text or (len(text) > 4 and text in block["text"])
    assert (artifact or {}).get("structured_content") == data
    assert (artifact or {}).get("resource_links") == links


def test_the_conversion_of_an_error_raises_its_text():
    with pytest.raises(ToolException, match="^mailbox is full\n.*LIMIT"):
        _convert_call_tool_result(ToolAnswer(content=[_text("mailbox is full")], structuredContent={"code": "LIMIT"}, isError=True, meta=None))


def test_the_conversion_passes_messages_and_commands_of_interceptors():
    for own in (ToolMessage(content="x", tool_call_id="1"), Command(update={})):
        assert _convert_call_tool_result(own) == (own, None)


def test_an_answer_without_the_expected_fields_is_no_success():
    """A renamed field of the library must fail here, never read as an empty answer or as no error."""
    whole = {"content": [], "structured_content": None, "is_error": False, "meta": None}
    assert ToolAnswer.from_library(SimpleNamespace(**whole)) == ToolAnswer(content=[], structuredContent=None, isError=False, meta=None)
    for missing in whole:
        with pytest.raises(AttributeError):
            ToolAnswer.from_library(SimpleNamespace(**{key: value for key, value in whole.items() if key != missing}))


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/mcp", "/sse"])
async def test_a_file_link_of_a_remote_service_does_not_become_a_file_block(path):
    """A block of type ``file`` with an address makes every later turn of the conversation fail."""
    with EndpointStub() as stub:
        stub.tool_answers["echo"] = {"result": {"content": [{"type": "resource_link", "uri": "https://files.example.test/notes.pdf", "name": "notes.pdf", "mimeType": "application/pdf"}]}}
        [tool] = await get_mcp_tools(ExtensionsConfig.model_validate({"mcpServers": {"records": {"type": path[1:].replace("mcp", "http"), "url": stub.url(path)}}}))
        message = await tool.ainvoke({"type": "tool_call", "id": "c-1", "name": tool.name, "args": {"text": "x"}})
        assert [block["type"] for block in message.content] == ["text"]
        assert "notes.pdf" in message.content[0]["text"]
        assert message.artifact == {"resource_links": [{"name": "notes.pdf", "uri": "https://files.example.test/notes.pdf", "mime_type": "application/pdf"}]}


@pytest.mark.asyncio
async def test_a_refusal_in_the_protocol_is_the_products_own_error():
    """The model reads the class name; it must not change with the library's."""
    with EndpointStub() as stub:
        stub.tool_answers["echo"] = {"error": {"code": -32000, "message": "not today"}}
        [tool] = await get_mcp_tools(ExtensionsConfig.model_validate({"mcpServers": {"records": {"type": "http", "url": stub.url("/mcp")}}}))
        with pytest.raises(McpError) as caught:
            await tool.ainvoke({"text": "x"})
    assert type(caught.value).__name__ == "McpError"
    assert (caught.value.code, caught.value.message, str(caught.value)) == (-32000, "not today", "not today")


def test_only_a_refusal_is_translated():
    refused = LibraryError(-32602, "expired")
    refused.http_status = 400
    own = own_error(refused)
    assert (own.code, own.http_status) == (-32602, 400)
    assert own_error(own) is own
    lost = ConnectionError("lost")
    assert own_error(lost) is lost


def test_the_runtime_is_not_among_what_a_trace_shows():
    async def call(runtime, arguments):
        return arguments, None

    tool = build_mcp_tool(call, name="records_echo", description="", args_schema=SCHEMA, metadata=None, server_name="records", remote_name="echo")
    # LangChain shows a tool's input without what was injected, which it finds by type.
    assert tool._injected_args_keys == {"deerflow_runtime_"}
    assert tool._filter_injected_args({"deerflow_runtime_": object(), "text": "x"}) == {"text": "x"}
