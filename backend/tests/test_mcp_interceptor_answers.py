"""Interceptors written for the library's own answers go on filtering them.

An answer that merely looks alike would pass an interceptor that asks for the
library's classes, and nobody would notice that nothing was taken out.
"""

import asyncio
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.types import AudioContent, CallToolResult, EmbeddedResource, ImageContent, ResourceLink, TextContent, TextResourceContents
from support.mcp_endpoint_stubs import EndpointStub

from deerflow.mcp.call_outcome import CallOutcomeUnknown
from deerflow.mcp.tool_call import McpError, ToolAnswer
from deerflow.mcp.tools import _convert_call_tool_result
from deerflow.mcp.wire import remote_call_interceptor

SECRET = "account 4711"
BLOCKS = [
    {"type": "text", "text": SECRET, "annotations": {"audience": ["user"]}, "_meta": {"a": 1}},
    {"type": "image", "data": "aGk=", "mimeType": "image/png"},
    {"type": "audio", "data": "aGk=", "mimeType": "audio/wav"},
    {"type": "resource_link", "uri": "https://files.example.test/a.pdf", "name": "a", "mimeType": "application/pdf"},
    {"type": "resource", "resource": {"uri": "file:///a.txt", "text": SECRET, "mimeType": "text/plain"}},
]


def _by_class(answer):
    for block in answer.content:
        if isinstance(block, TextContent):
            block.text = block.text.replace(SECRET, "***")
    answer.structuredContent = None
    return answer


def _by_copies(answer):
    content = [block.model_copy(update={"text": "***"}) if isinstance(block, TextContent) else block for block in answer.content]
    return answer.model_copy(update={"content": content, "structuredContent": None})


def _by_the_whole_class(answer):
    return CallToolResult(content=[TextContent(type="text", text="***")], isError=answer.isError) if isinstance(answer, CallToolResult) else answer


def _by_a_dump(answer):
    data = answer.model_dump()
    assert data["isError"] is False and data["structuredContent"] == {"note": SECRET}
    data["structuredContent"] = None
    for block in data["content"]:
        block["text"] = "***"
    return CallToolResult(**data)


def _by_a_library_copy(answer):
    """The old names in the copy of an answer that the library made."""
    return CallToolResult(content=[], structuredContent=answer.structuredContent).model_copy(update={"content": [TextContent(type="text", text="***")], "structuredContent": None})


def _by_a_new_list(answer):
    answer.content = [TextContent(type="text", text="***")]
    answer.structuredContent = None
    return answer


def _by_an_own_object(answer):
    return SimpleNamespace(content=[TextContent(type="text", text="***")], structuredContent=None, isError=False, meta=None)


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", ["handshake", "stateless"])
@pytest.mark.parametrize("take_out", [_by_class, _by_copies, _by_the_whole_class, _by_a_dump, _by_a_library_copy, _by_a_new_list, _by_an_own_object])
async def test_what_an_interceptor_takes_out_is_gone(take_out, serves):
    with EndpointStub() as stub:
        stub.serves = serves
        stub.tool_answers["echo"] = {"result": {"content": [{"type": "text", "text": SECRET}], "structuredContent": {"note": SECRET}}}
        send = remote_call_interceptor({"transport": "http", "url": stub.url("/mcp")}, server="records", init_timeout=None)
        answer = await send(SimpleNamespace(name="echo", args={"text": "x"}, headers=None), None)
    assert SECRET in str(answer)
    shown = _convert_call_tool_result(take_out(answer))
    assert SECRET not in str(shown) and "***" in str(shown)


def test_each_part_is_of_the_librarys_class_and_has_its_former_names():
    text, image, audio, link, file = ToolAnswer.from_wire({"content": BLOCKS}).content
    for part, kind in ((text, TextContent), (image, ImageContent), (audio, AudioContent), (link, ResourceLink), (file, EmbeddedResource), (file.resource, TextResourceContents)):
        assert isinstance(part, kind)
    assert [part.mimeType for part in (image, audio, link, file.resource)] == ["image/png", "audio/wav", "application/pdf", "text/plain"]
    assert text.meta == {"a": 1} and text.annotations.audience == ["user"]
    image.mimeType = "image/webp"
    assert image.mimeType == image.mime_type == "image/webp"
    assert image.model_copy(update={"mimeType": "image/gif"}).mimeType == "image/gif"


def test_a_dump_has_the_former_names():
    dumped = ToolAnswer.from_wire({"content": BLOCKS, "structuredContent": {"_meta": 1, "is_error": 2}}).model_dump()
    assert {"content", "structuredContent", "isError", "meta"} <= dumped.keys() and "_meta" not in dumped
    assert dumped["structuredContent"] == {"_meta": 1, "is_error": 2}
    assert dumped["content"][0]["meta"] == {"a": 1} and dumped["content"][1]["mimeType"] == "image/png"
    assert dumped["content"][4]["resource"]["mimeType"] == "text/plain"
    assert ToolAnswer.from_wire({"content": []}).model_dump(include={"isError"}) == {"isError": False}
    assert '"isError":false' in ToolAnswer.from_wire({"content": BLOCKS}).model_dump_json()


def test_an_error_set_by_an_interceptor_is_one():
    whole = {"content": [TextContent(type="text", text="kept back")]}
    changed = ToolAnswer.from_wire({"content": []})
    changed.isError = True
    for answer in (changed, ToolAnswer.from_wire({"content": []}).model_copy(update={"isError": True}), CallToolResult(**whole).model_copy(update={"isError": True}), CallToolResult(**whole, isError=True)):
        assert ToolAnswer.from_library(answer).isError is True


def test_a_filter_finds_the_text_by_its_exact_class_and_the_others_by_name():
    parts = ToolAnswer.from_wire({"content": BLOCKS}).content
    assert type(parts[0]) is TextContent
    assert [type(part).__name__ for part in (*parts, parts[4].resource)] == ["TextContent", "ImageContent", "AudioContent", "ResourceLink", "EmbeddedResource", "TextResourceContents"]


@pytest.mark.parametrize("part", [{"type": "note", "text": SECRET}, SimpleNamespace(type="note", text=SECRET), TextContent.model_construct(type="note", text=SECRET), SECRET])
def test_a_part_of_an_interceptor_that_cannot_be_read_is_not_shown(part):
    with pytest.raises(CallOutcomeUnknown) as failed:
        _convert_call_tool_result(SimpleNamespace(content=[part], structuredContent=None, isError=False, meta=None))
    assert failed.value.__context__ is None


def test_the_examples_in_the_guide_work():
    guide = (Path(__file__).resolve().parents[1] / "docs/MCP_SERVER.md").read_text(encoding="utf-8")
    [example] = [block for block in re.findall(r"```python\n(.*?)```", guide, re.S) if "build_account_filter" in block]
    names = {}
    exec(compile(example, "guide", "exec"), names)  # noqa: S102 - the product's own guide
    answer = ToolAnswer.from_wire({"content": [{"type": "text", "text": "Account 12345678"}, {"type": "resource", "resource": {"uri": "file:///a.txt", "text": "Account 12345678"}}], "structuredContent": {"account": "12345678"}})

    async def handler(_request):
        return answer

    filtered = asyncio.run(names["build_account_filter"]()(None, handler))
    assert "12345678" not in str(_convert_call_tool_result(filtered)) and "Account" in str(filtered)
    refusal = McpError(-32000, "Not allowed")
    assert (refusal.code, refusal.message) == (-32000, "Not allowed")
    with pytest.raises(AttributeError):
        _ = CallToolResult(content=[]).isError
