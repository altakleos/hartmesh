"""One operator log line per remote answer says its shape and never its contents.

The line is on ``deerflow.mcp.answer_shape`` at INFO: which kind of server
(``address`` or ``catalogue:<service id>``), the tool, the negotiated
protocol, the result type, how many blocks of each type, the structured
part's key names where the tool's ``outputSchema`` declares them and list
lengths, the left-out counts by known reason, and for a failure its JSON-RPC
code or exception type and HTTP status. Texts, values, error messages,
addresses and keys the schema does not declare never appear.
"""

from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx2
import pytest
from support.mcp_endpoint_stubs import EndpointStub
from support.service_installation import service_installation  # noqa: F401 - fixture

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.mcp import service_connections as runtime
from deerflow.mcp.call_outcome import CallOutcomeUnknown
from deerflow.mcp.remote_http import RemoteFailure
from deerflow.mcp.tools import get_mcp_tools_by_server
from deerflow.mcp.wire import call_remote_tool, list_remote_tools

SECRETS = ("pat@example.com", "Draft of the quarterly numbers", "x7-amber-lantern", "dee@example.org", "1234567890", "stub-host")


def _lines(caplog, kind="answer"):
    return [line for record in caplog.records if record.name == "deerflow.mcp.answer_shape" and (line := record.getMessage()).startswith(f"mcp {kind} ")]


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["tools/list", "echo"])
@pytest.mark.parametrize("phase", ["initialize", "shutdown"])
async def test_remote_session_failure_has_one_shape_and_no_body(caplog, monkeypatch, phase, tool):
    caplog.set_level(logging.INFO, logger="deerflow.mcp.answer_shape")
    url = "https://stub-host.invalid/mcp"
    request = httpx2.Request("POST", url)
    response = httpx2.Response(503, request=request, text=SECRETS[0])
    failure = httpx2.HTTPStatusError(SECRETS[1], request=request, response=response)
    group = ExceptionGroup("transport", [RemoteFailure(failure)])

    @asynccontextmanager
    async def connected(connection, identity, exchange):
        client = AsyncMock(protocol_version="2025-06-18")
        (client.initialize if phase == "initialize" else client.list_tools if tool == "tools/list" else client.call_tool).side_effect = group
        yield client, SimpleNamespace(calls_sent=1)

    monkeypatch.setattr("deerflow.mcp.wire._connected", connected)
    lost = phase == "shutdown" and tool == "echo"  # The call was sent.
    with pytest.raises(CallOutcomeUnknown if lost else httpx2.HTTPStatusError) as caught:
        if tool == "tools/list":
            await list_remote_tools({"url": url}, server="address")
        else:
            await call_remote_tool({"url": url}, tool, {}, server="address")
    assert lost or (str(caught.value), caught.value.response) == ("The service answered HTTP 503", response)
    protocol = "-" if phase == "initialize" else "2025-06-18"
    sent = " sent=1" if tool != "tools/list" and phase != "initialize" else ""
    assert _lines(caplog) == [f"mcp answer server=address tool={tool} protocol={protocol}{sent} failure=HTTPStatusError http_status=503"]


async def _address_call(stub, answer):
    stub.tool_answers["echo"] = answer
    grouped = await get_mcp_tools_by_server(ExtensionsConfig(mcpServers={"records": {"type": "http", "url": stub.url("/mcp")}}), server_names={"records"}, raise_on_error=True)
    tool = grouped["records"].tools[0]
    try:
        await tool.ainvoke({"text": "x"})
    except Exception:  # noqa: BLE001 - only the log is examined
        pass


@pytest.mark.asyncio
async def test_a_structured_answer_logs_its_shape_and_none_of_its_values(caplog):
    caplog.set_level(logging.INFO, logger="deerflow.mcp.answer_shape")
    structured = {
        "messages": [{"from": "pat@example.com", "subject": "Draft of the quarterly numbers"}, {"from": "dee@example.org", "subject": "x7-amber-lantern"}],
        "byAddress": {"pat@example.com": 3, "dee@example.org": 1, "count": 2},
        "id1234567890": True,
    }
    with EndpointStub() as stub:
        stub.protocol_version = "2025-06-18"
        await _address_call(stub, {"result": {"resultType": "complete", "content": [{"type": "text", "text": "Draft of the quarterly numbers"}, {"type": "text", "text": "x"}], "structuredContent": structured}})
    listing, answer = _lines(caplog)
    [asked] = _lines(caplog, "form")
    assert re.fullmatch(r"mcp form server=address form=handshake reason=rpc:-32601 ms=\d+", asked)
    assert listing == "mcp answer server=address tool=tools/list protocol=2025-06-18 tools=1"
    assert answer == ("mcp answer server=address tool=echo protocol=2025-06-18 sent=1 result_type=complete is_error=false content=text:2 structured={3 keys}")
    written = "\n".join(_lines(caplog))
    assert not any(secret in written for secret in SECRETS)


DECLARED = {
    "type": "object",
    "properties": {
        "messages": {"type": "array", "items": {"type": "object", "properties": {"subject": {"type": "string"}}}},
        "total": {"type": "integer"},
        "skipped": {"type": "object"},
    },
}


@pytest.mark.asyncio
async def test_only_keys_the_output_schema_declares_are_named(caplog):
    caplog.set_level(logging.INFO, logger="deerflow.mcp.answer_shape")
    structured = {
        "messages": [{"subject": "Draft of the quarterly numbers", "Sample_Person": 1}],
        "total": 1,
        "skipped": {"Sample_Shop": 2, "jsmith": 1},
        "Merger_with_Sample_Co": {"x": 1},
    }
    with EndpointStub() as stub:
        stub.output_schema = DECLARED
        await _address_call(stub, {"result": {"content": [], "structuredContent": structured}})
    (answer,) = [line for line in _lines(caplog) if "tool=echo" in line]
    assert answer.endswith("structured={messages:[1 {subject:str,<1 other key>}],total:int,skipped:{2 keys},<1 other key>}")
    assert not any(name in answer for name in ("Sample_Person", "Sample_Shop", "jsmith", "Merger_with_Sample_Co"))


@pytest.mark.asyncio
async def test_without_an_output_schema_no_key_is_named(caplog):
    caplog.set_level(logging.INFO, logger="deerflow.mcp.answer_shape")
    with EndpointStub() as stub:
        await _address_call(stub, {"result": {"content": [], "structuredContent": {"bySender": {"jsmith": 3, "Sample_Person": 1}, "Merger_with_Sample_Co": {"x": 1}}}})
        await _address_call(stub, {"result": {"content": [], "structuredContent": {f"field_{index}": index for index in range(5000)}}})
    first, wide = [line for line in _lines(caplog) if "tool=echo" in line]
    assert first.endswith("structured={2 keys}") and wide.endswith("structured={5000 keys}")


def test_the_line_is_cut_at_two_thousand_characters(caplog):
    from deerflow.mcp.answer_shape import answer_shape

    caplog.set_level(logging.INFO, logger="deerflow.mcp.answer_shape")
    answer_shape(server="catalogue:" + "s" * 2500, tool="echo", protocol=None)
    (line,) = _lines(caplog)
    assert len(line) == 2000 and line.endswith("...")


@pytest.mark.asyncio
async def test_an_error_logs_its_code_never_its_message(caplog):
    caplog.set_level(logging.INFO, logger="deerflow.mcp.answer_shape")
    with EndpointStub() as stub:
        await _address_call(stub, {"error": {"code": -32010, "message": "No mailbox for pat@example.com at stub-host"}})
        await _address_call(stub, {"result": {"content": [{"type": "text", "text": "dee@example.org cannot be reached"}], "isError": True}})
    answers = [line for line in _lines(caplog) if "tools/list" not in line]
    assert answers[0].endswith("tool=echo protocol=2025-11-25 sent=1 rpc_error=-32010")
    assert answers[1].endswith("is_error=true content=text:1 structured=none")
    written = "\n".join(_lines(caplog))
    assert not any(secret in written for secret in SECRETS)


@pytest.mark.asyncio
async def test_a_catalogue_answer_logs_left_out_counts_by_known_reason(caplog, service_installation, monkeypatch):  # noqa: F811
    caplog.set_level(logging.INFO, logger="deerflow.mcp.answer_shape")
    monkeypatch.setattr("deerflow.runtime.user_context.get_effective_user_id", lambda: "member")
    env = service_installation("sample-mail")
    reasons = [{"reason": "POLICY", "count": 2}, {"reason": "pat@example.com", "count": 4}, {"reason": "FLAGGED", "count": 1}, {"reason": "POLICY", "count": 1}]
    env.stub.tool_answers["search_messages"] = {"result": {"content": [], "structuredContent": {"skipped": {"reasonCounts": reasons}}}}
    definition = runtime.stored_definitions()["sample-mail"]
    found = await runtime.discover_service_connection("sample-mail", expected_definition=definition)
    (tool,) = [item for item in found.tools if item.name.endswith("search_messages")]
    await tool.ainvoke({})
    (answer,) = [line for line in _lines(caplog) if "tool=search_messages" in line]
    assert answer.startswith("mcp answer server=catalogue:sample-mail tool=search_messages ")
    assert answer.endswith("structured={1 key} omitted=POLICY:3,other:4,FLAGGED:1")
    written = "\n".join(_lines(caplog))
    assert not any(secret in written for secret in SECRETS) and env.stub.host not in written
