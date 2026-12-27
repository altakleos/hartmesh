"""Nothing an MCP tool returns is withheld from the model: text first, structure after.

The structure is not repeated where a text block already decodes to an equal
JSON value (key order and spacing do not matter; ``1``, ``1.0`` and ``true``
differ), nor where it is a lone ``result`` whose value the text says in full.
Answers carrying text alone, or structure alone, read as before. stdio and HTTP follow the same rule,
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
from deerflow.mcp.tool_call import ToolAnswer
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


def _wrapped(value, *texts):
    return {"content": [{"type": "text", "text": text} for text in texts], "structuredContent": {"result": value}}


WRAPPED_ONCE = {
    "text": _wrapped("Two rows found.", "Two rows found."),
    "number": _wrapped(5, "5"),
    "yes-or-no": _wrapped(True, "true"),
    "digits": _wrapped("5", "5"),
    "encoded-text": _wrapped('{"a": 1}', '{"a": 1}'),
    "other-letters-and-line-ends": _wrapped("杭州 ☕\r\nzweite Zeile\n", "杭州 ☕\r\nzweite Zeile\n"),
    "object": _wrapped({"b": 1, "a": None}, '{\n  "a": null,\n  "b": 1\n}'),
    "rows": _wrapped(STRUCTURE["rows"], *(json.dumps(row, indent=2) for row in STRUCTURE["rows"])),
    "rows-in-one-text": _wrapped(STRUCTURE["rows"], json.dumps(STRUCTURE["rows"])),
    "beside-another-text": _wrapped("Two rows found.", "Note:", "Two rows found."),
}
WRAPPED_AND_MORE = {
    "other-text": _wrapped("Two rows found.", "Done."),
    "part-of-it": _wrapped("Two rows found.", "Two rows"),
    "spaces-differ": _wrapped("Two rows found.\n", "Two rows found."),
    "number-is-another-type": _wrapped(1, "true"),
    "texts-of-a-list": _wrapped(["10", "5"], "10", "5"),
    "flattened-lists": _wrapped([[1, 2], [3]], "1", "2", "3"),
    "row-missing": _wrapped(STRUCTURE["rows"], json.dumps(STRUCTURE["rows"][0])),
    "rows-in-another-order": _wrapped(STRUCTURE["rows"], *(json.dumps(row) for row in reversed(STRUCTURE["rows"]))),
    "nothing": _wrapped(None),
    "no-rows": _wrapped([]),
    "empty": _wrapped("", ""),
    "blank": _wrapped(" ", " "),
    "another-key": {"content": [{"type": "text", "text": "Found."}], "structuredContent": {"result": "Found.", "total": 2}},
    "another-name": {"content": [{"type": "text", "text": "open"}], "structuredContent": {"state": "open"}},
}


@pytest.mark.asyncio
@pytest.mark.parametrize("remote", [False, True], ids=["stdio", "http"])
@pytest.mark.parametrize(
    ("answer", "repeated"),
    [(answer, False) for answer in WRAPPED_ONCE.values()] + [(answer, True) for answer in WRAPPED_AND_MORE.values()],
    ids=[*WRAPPED_ONCE, *WRAPPED_AND_MORE],
)
async def test_a_plain_value_the_server_wrapped_is_read_once(answer, repeated, remote):
    """Python servers send a tool's plain value as text and again under a lone ``result``."""
    if remote:
        with EndpointStub() as stub:
            stub.tool_answers["echo"] = {"result": answer}
            message = await _http_message(stub)
        texts, artifact = _texts(message.content), message.artifact
    else:
        converted, artifact = _convert_call_tool_result(CallToolResult.model_validate(answer))
        texts = _texts(converted)
    said = [block["text"] for block in answer["content"]]
    extra = [json.dumps(answer["structuredContent"], ensure_ascii=False)] if repeated else []
    assert sorted(texts) == sorted(said + extra)
    assert artifact == {"structured_content": answer["structuredContent"]}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("declared", "value", "repeated"),
    [
        (str, "Two rows found.", False),
        (float, 1.0, False),
        (bool, False, False),
        (str | None, "Found.", False),
        (dict[str, int] | None, {"a": 1}, False),
        (dict[str, int], {"a": 1}, False),
        (list[dict[str, str]], STRUCTURE["rows"], False),
        (list[str], ["First.", "Second."], True),
        (str | None, None, True),
        (list[str], [], False),
    ],
    ids=str,
)
async def test_answers_the_python_library_really_sends(declared, value, repeated):
    from mcp.server.mcpserver import MCPServer

    def read():
        return value

    read.__annotations__["return"] = declared
    server = MCPServer("rows")
    server.add_tool(read)
    answer = await server.call_tool("read", {})
    converted, _ = _convert_call_tool_result(ToolAnswer.from_library(answer))
    structured = answer.structured_content
    assert _texts(converted) == [block.text for block in answer.content] + ([json.dumps(structured)] if repeated else [])


@pytest.mark.asyncio
@pytest.mark.parametrize("remote", [False, True], ids=["stdio", "http"])
@pytest.mark.parametrize(("structured", "expected"), [({"result": "No such row."}, "No such row."), ({"result": "LIMIT"}, 'No such row.\n{"result": "LIMIT"}')], ids=["same", "more"])
async def test_an_error_is_said_once_and_keeps_its_details(structured, expected, remote):
    from langchain_core.tools import ToolException

    answer = {"isError": True, "content": [{"type": "text", "text": "No such row."}], "structuredContent": structured}
    with pytest.raises(ToolException) as raised:
        if remote:
            with EndpointStub() as stub:
                stub.tool_answers["echo"] = {"result": answer}
                await _http_message(stub)
        else:
            _convert_call_tool_result(CallToolResult.model_validate(answer))
    assert str(raised.value) == expected


def test_a_picture_stays_beside_a_text_said_once():
    picture = {"type": "image", "data": "eA==", "mimeType": "image/png"}
    answer = {**_wrapped("A chart.", "A chart."), "content": [picture, {"type": "text", "text": "A chart."}]}
    converted, _ = _convert_call_tool_result(CallToolResult.model_validate(answer))
    assert [block["type"] for block in converted] == ["image", "text"] and _texts(converted) == ["A chart."]


@pytest.mark.asyncio
async def test_a_text_within_the_size_limit_reaches_the_model_whole():
    from deerflow.agents.middlewares.tool_output_budget_middleware import _tool_message_over_budget
    from deerflow.config.tool_output_config import ToolOutputConfig

    config = ToolOutputConfig()
    text = "x" * (config.externalize_min_chars * 2 // 3)
    with EndpointStub() as stub:
        stub.tool_answers["echo"] = {"result": _wrapped(text, text)}
        message = await _http_message(stub)
    assert not _tool_message_over_budget(message, config, externalize_only=True)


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
