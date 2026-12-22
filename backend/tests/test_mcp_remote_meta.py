"""Remote MCP listings and calls carry the product's ``_meta``; stdio keeps its wire.

Listings and calls sent to ``http`` and ``sse`` servers state, in
``params._meta``, the product's own client name and release version, and the
questions it can pass on. ``initialize`` names the same client. The version
agreed there is never repeated in ``_meta``; the form that does carry one is
covered by ``test_mcp_protocol_forms``. A stdio server sees exactly what it saw
before.
"""

from __future__ import annotations

import json
import sys
import textwrap
from importlib.metadata import version
from types import SimpleNamespace

import pytest
from support.mcp_endpoint_stubs import EndpointStub
from support.service_installation import service_installation  # noqa: F401 - fixture

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.config.ui_config import UiConfig
from deerflow.mcp import service_connections as runtime
from deerflow.mcp.tools import get_mcp_tools_by_server

CLIENT_KEY = "io.modelcontextprotocol/clientInfo"
CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
QUESTIONS = {"elicitation": {"form": {}}}
NEGOTIATED = "2025-06-18"


@pytest.fixture(autouse=True)
def product(monkeypatch):
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(ui=UiConfig(product_name="Example Desk")))
    return {"name": "Example Desk", "version": version("deerflow-harness")}


def _metas(stub, method):
    return [(message.get("params") or {}).get("_meta") for message in stub.requests_of(method)]


def _assert_every_listing_and_call_carries(stub, product):
    expected = {CLIENT_KEY: product, CAPABILITIES_KEY: QUESTIONS}
    lists, calls = _metas(stub, "tools/list"), _metas(stub, "tools/call")
    assert lists and calls
    assert all(meta == expected for meta in lists + calls), (lists, calls)
    assert [message["params"]["clientInfo"] for message in stub.requests_of("initialize")] == [product] * len(stub.requests_of("initialize"))


async def _tools(name, definition):
    grouped = await get_mcp_tools_by_server(ExtensionsConfig(mcpServers={name: definition}), server_names={name}, raise_on_error=True)
    return list(grouped[name].tools)


@pytest.mark.asyncio
@pytest.mark.parametrize(("transport", "path"), [("http", "/mcp"), ("sse", "/sse")])
async def test_connection_added_by_address_sends_meta_on_listing_and_call(product, transport, path):
    with EndpointStub() as stub:
        stub.protocol_version = NEGOTIATED
        tools = await _tools("records", {"type": transport, "url": stub.url(path)})
        assert [tool.name for tool in tools] == ["records_echo"]
        content = await tools[0].ainvoke({"text": "hello"})
        assert [block["text"] for block in content] == ["echo:hello"]
        _assert_every_listing_and_call_carries(stub, product)


@pytest.mark.asyncio
async def test_call_arguments_reach_the_service_unchanged(product):
    arguments = {"text": "naïve café ☕", "nested": {"keep": None, "list": [1, None, {"deep": "x"}]}, "nothing": None}
    with EndpointStub() as stub:
        stub.protocol_version = NEGOTIATED
        tools = await _tools("records", {"type": "http", "url": stub.url("/mcp")})
        tools[0].args_schema = {"type": "object", "properties": {}, "additionalProperties": True}
        await tools[0].ainvoke(arguments)
        [call] = stub.requests_of("tools/call")
        assert call["params"]["arguments"] == arguments
        assert json.dumps(call["params"]["arguments"], ensure_ascii=False) == json.dumps(arguments, ensure_ascii=False)
        assert set(call["params"]) == {"name", "arguments", "_meta"}


@pytest.mark.asyncio
@pytest.mark.parametrize("profile", ["sample-reach", "sample-mail"], ids=["typed-key", "sign-in"])
async def test_catalogue_listing_call_and_check_carry_meta_but_no_credential(product, service_installation, profile):  # noqa: F811
    env = service_installation(profile)
    env.stub.protocol_version = NEGOTIATED
    definition = runtime.stored_definitions()[profile]
    found = await runtime.discover_service_connection(profile, expected_definition=definition)
    assert found.reason is None and found.tools
    await found.tools[0].ainvoke({})
    checked = await runtime.probe_connection(env.id)
    assert checked["problem"] is None
    _assert_every_listing_and_call_carries(env.stub, product)
    for meta in _metas(env.stub, "tools/list") + _metas(env.stub, "tools/call"):
        written = json.dumps(meta)
        assert env.stub.key not in written and "access-" not in written and "Bearer" not in written


@pytest.mark.asyncio
async def test_key_probe_carries_meta(product, service_installation):  # noqa: F811
    env = service_installation("sample-reach")
    env.stub.protocol_version = NEGOTIATED
    values = {field.name: (env.stub.key if field.secret else env.stub.location) for field in env.entry.key_fields}
    assert await runtime.probe_service_key("sample-reach", values)
    lists = _metas(env.stub, "tools/list")
    assert lists and all(meta == {CLIENT_KEY: product, CAPABILITIES_KEY: QUESTIONS} for meta in lists)


@pytest.mark.asyncio
async def test_redirects_off_the_configured_host_stay_refused(product, service_installation):  # noqa: F811
    env = service_installation("sample-reach")
    definition = runtime.stored_definitions()["sample-reach"]
    found = await runtime.discover_service_connection("sample-reach", expected_definition=definition)
    with EndpointStub() as elsewhere:
        env.stub.redirect_to = elsewhere.url("/mcp")
        with pytest.raises(Exception):  # noqa: B017 - the refusal's type is the transport's
            await found.tools[0].ainvoke({})
        assert elsewhere.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"resultType": "complete", "structuredContent": {"rows": 2}}, [{"type": "text", "text": '{"rows": 2}'}]),
        ({"content": [{"type": "text", "text": "done"}], "resultType": "complete", "extra": {"x": 1}}, [{"type": "text", "text": "done"}]),
    ],
    ids=["content-less", "extra-fields"],
)
async def test_complete_results_the_library_would_refuse_convert(product, answer, expected):
    with EndpointStub() as stub:
        stub.tool_answers["echo"] = {"result": answer}
        tools = await _tools("records", {"type": "http", "url": stub.url("/mcp")})
        content = await tools[0].ainvoke({"text": "x"})
        assert [{key: block[key] for key in ("type", "text")} for block in content] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "expected"),
    [(None, '{"code": "LIMIT"}'), ("Try later", 'Try later\n{"code": "LIMIT"}'), ('{"code":"LIMIT"}', '{"code":"LIMIT"}')],
)
async def test_remote_error_includes_structured_detail_once(product, text, expected):
    from langchain_core.tools import ToolException

    with EndpointStub() as stub:
        result = {"isError": True, "structuredContent": {"code": "LIMIT"}}
        if text is not None:
            result["content"] = [{"type": "text", "text": text}]
        stub.tool_answers["echo"] = {"result": result}
        tools = await _tools("records", {"type": "http", "url": stub.url("/mcp")})
        with pytest.raises(ToolException) as caught:
            await tools[0].ainvoke({"text": "x"})
        assert str(caught.value) == expected


_RECORDING_STDIO_SERVER = textwrap.dedent(
    """
    import json, sys
    log = open(sys.argv[1], "a", encoding="utf-8")
    for line in sys.stdin:
        message = json.loads(line)
        log.write(line if line.endswith("\\n") else line + "\\n")
        log.flush()
        if "id" not in message:
            continue
        method = message["method"]
        if method == "initialize":
            result = {"protocolVersion": message["params"]["protocolVersion"], "capabilities": {"tools": {}}, "serverInfo": {"name": "rec", "version": "1"}}
        elif method == "tools/list":
            result = {"tools": [{"name": "echo", "description": "echo", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}}]}
        elif method == "tools/call":
            result = {"content": [{"type": "text", "text": "echo"}], "isError": False}
        else:
            result = {}
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}) + "\\n")
        sys.stdout.flush()
    """
)


@pytest.mark.asyncio
async def test_stdio_server_sees_no_meta_and_the_library_client(product, tmp_path):
    from deerflow.mcp.session_pool import MCPSessionPool

    script = tmp_path / "recording_server.py"
    script.write_text(_RECORDING_STDIO_SERVER, encoding="utf-8")
    log = tmp_path / "received.jsonl"
    config = ExtensionsConfig(mcpServers={"local": {"type": "stdio", "command": sys.executable, "args": [str(script), str(log)]}})
    pool = MCPSessionPool()
    try:
        grouped = await get_mcp_tools_by_server(config, server_names={"local"}, raise_on_error=True, session_pool=pool)
        await grouped["local"].tools[0].ainvoke({"text": "x"})
    finally:
        await pool.close_all()
    received = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert {message["method"] for message in received} >= {"initialize", "tools/list", "tools/call"}
    assert all("_meta" not in (message.get("params") or {}) for message in received)
    assert all(message["params"]["clientInfo"]["name"] == "mcp" for message in received if message["method"] == "initialize")
