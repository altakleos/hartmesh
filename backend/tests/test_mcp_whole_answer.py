"""Nothing an MCP tool returns is withheld from the model: text first, structure after.

The structure is not repeated where a text block already decodes to an equal
JSON value (key order and spacing do not matter; ``1``, ``1.0`` and ``true``
differ). Answers carrying text alone, or
structure alone, read as before. stdio and HTTP follow the same rule,
``structured_content`` stays in the artifact, and the combined content is cut
to the tool output budget.
"""

from __future__ import annotations

import json

import pytest
from langchain_core.messages import ToolMessage
from mcp.types import CallToolResult, TextContent
from support.mcp_endpoint_stubs import EndpointStub

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.mcp.tools import _convert_call_tool_result, get_mcp_tools_by_server

STRUCTURE = {"total": 2, "rows": [{"id": "a", "state": "open"}, {"id": "b", "state": "closed"}]}


def _texts(content):
    return [block["text"] for block in content if block.get("type") == "text"]


@pytest.mark.parametrize(
    ("content", "structured", "expected"),
    [
        ([TextContent(type="text", text="Two rows found.")], STRUCTURE, ["Two rows found.", json.dumps(STRUCTURE, ensure_ascii=False)]),
        ([TextContent(type="text", text=json.dumps(STRUCTURE))], STRUCTURE, [json.dumps(STRUCTURE)]),
        ([TextContent(type="text", text='{"rows":[{"state":"open","id":"a"},{"state":"closed","id":"b"}],\n "total": 2}')], STRUCTURE, ['{"rows":[{"state":"open","id":"a"},{"state":"closed","id":"b"}],\n "total": 2}']),
        ([TextContent(type="text", text="Two rows found.")], None, ["Two rows found."]),
        ([], STRUCTURE, [json.dumps(STRUCTURE, ensure_ascii=False)]),
        ([TextContent(type="text", text='{"sent": 1, "rate": 2}')], {"sent": True, "rate": 2.0}, ['{"sent": 1, "rate": 2}', '{"sent": true, "rate": 2.0}']),
    ],
    ids=["differ", "same", "same-other-order-and-spacing", "text-only", "structure-only", "equal-in-python-only"],
)
def test_stdio_conversion_gives_the_whole_answer_once(content, structured, expected):
    converted, artifact = _convert_call_tool_result(CallToolResult(content=content, structuredContent=structured))
    assert _texts(converted) == expected
    assert artifact == ({"structured_content": structured} if structured is not None else None)


async def _http_message(stub, args=None):
    grouped = await get_mcp_tools_by_server(ExtensionsConfig(mcpServers={"rows": {"type": "http", "url": stub.url("/mcp")}}), server_names={"rows"}, raise_on_error=True)
    tool = grouped["rows"].tools[0]
    return await tool.ainvoke({"type": "tool_call", "id": "call-1", "name": tool.name, "args": args or {"text": "x"}})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"content": [{"type": "text", "text": "Two rows found."}], "structuredContent": STRUCTURE}, ["Two rows found.", json.dumps(STRUCTURE, ensure_ascii=False)]),
        ({"content": [{"type": "text", "text": json.dumps(STRUCTURE, indent=2, sort_keys=True)}], "structuredContent": STRUCTURE}, [json.dumps(STRUCTURE, indent=2, sort_keys=True)]),
        ({"content": [{"type": "text", "text": "Two rows found."}]}, ["Two rows found."]),
        ({"content": [], "structuredContent": STRUCTURE}, [json.dumps(STRUCTURE, ensure_ascii=False)]),
    ],
    ids=["differ", "same", "text-only", "structure-only"],
)
async def test_remote_answers_follow_the_same_rule(answer, expected):
    with EndpointStub() as stub:
        stub.tool_answers["echo"] = {"result": answer}
        message = await _http_message(stub)
    assert isinstance(message, ToolMessage)
    assert _texts(message.content) == expected
    assert (message.artifact or {}).get("structured_content") == answer.get("structuredContent")


@pytest.mark.asyncio
async def test_a_large_combined_answer_is_cut_to_the_budget(tmp_path):
    from _agent_e2e_helpers import build_single_tool_call_model
    from langchain.agents import create_agent

    from deerflow.agents.middlewares.tool_output_budget_middleware import ToolOutputBudgetMiddleware
    from deerflow.agents.thread_state import ThreadState
    from deerflow.config.tool_output_config import ToolOutputConfig
    from deerflow.mcp.tools import get_mcp_tools

    structured = {"rows": [{"id": index, "city": "杭州", "status": "approved"} for index in range(80)]}
    with EndpointStub() as stub:
        stub.tool_answers["echo"] = {"result": {"content": [{"type": "text", "text": "Eighty rows."}], "structuredContent": structured}}
        tools = await get_mcp_tools(ExtensionsConfig(mcpServers={"rows": {"type": "http", "url": stub.url("/mcp")}}))
        graph = create_agent(
            model=build_single_tool_call_model(tool_name="rows_echo", tool_args={"text": "x"}, tool_call_id="rows-1"),
            tools=tools,
            middleware=[ToolOutputBudgetMiddleware(ToolOutputConfig(externalize_min_chars=0, fallback_max_chars=300))],
            state_schema=ThreadState,
            context_schema=dict,
        )
        state = await graph.ainvoke({"messages": [("user", "Rows, please")]}, context={"thread_id": "rows-thread", "user_id": "rows-owner", "thread_incarnation": "x"})
    (message,) = [m for m in state["messages"] if isinstance(m, ToolMessage)]
    text = message.content if isinstance(message.content, str) else "".join(_texts(message.content))
    assert len(json.dumps(structured, ensure_ascii=False)) > 1000
    assert 0 < len(text) <= 300
    assert message.artifact == {"structured_content": structured}
