"""Any configured search is held to the rule by tool assembly, not by its own code.

A search the product has never seen -- here one the test adds, which raises
with a secret and the question in its text -- reaches the AI as the fixed
sentence once ``get_available_tools`` has built it, and leaves one log line
that names it and carries neither.
"""

from __future__ import annotations

import logging

import pytest
from support.raising_search import SECRET

from deerflow.community.search_guard import FETCH_UNAVAILABLE_MESSAGE, SEARCH_UNAVAILABLE_MESSAGE
from deerflow.config.app_config import AppConfig
from deerflow.tools.tools import get_available_tools

pytestmark = pytest.mark.anyio

QUESTION = "standin question about the supplier 31a"


def _tools() -> dict:
    config = AppConfig.model_validate(
        {
            "sandbox": {"use": "test"},
            "tools": [
                {"name": "web_search", "group": "web", "use": "support.raising_search:web_search_tool"},
                {"name": "web_fetch", "group": "web", "use": "support.raising_search:web_fetch_tool"},
            ],
        }
    )
    built = get_available_tools(groups=["web"], include_mcp=False, include_upload_tool=False, app_config=config)
    return {tool.name: tool for tool in built}


@pytest.mark.parametrize(("name", "args", "sentence"), [("web_search", {"query": QUESTION}, SEARCH_UNAVAILABLE_MESSAGE), ("web_fetch", {"url": f"https://example.org/{QUESTION.replace(' ', '-')}"}, FETCH_UNAVAILABLE_MESSAGE)])
async def test_an_unknown_search_that_raises_reads_the_sentence(caplog, name, args, sentence):
    caplog.set_level(logging.DEBUG)
    tool = _tools()[name]

    assert await tool.ainvoke(args) == sentence
    assert tool.invoke(args) == sentence, "the sync path is held to the same rule"

    logged = "\n".join(record.getMessage() + (record.exc_text or "") for record in caplog.records)
    assert SECRET not in logged and "supplier" not in logged
    lines = [record for record in caplog.records if record.levelno >= logging.WARNING]
    # The class names the fault for the operator; its text, which carried the secret, stays out.
    kind = "RuntimeError" if name == "web_search" else "ValueError"
    assert [record.getMessage() for record in lines] == [f"{name} (raising_search) failed: error {kind}"] * 2


async def test_a_fetch_that_keeps_an_artifact_keeps_it_and_fails_the_same():
    config = AppConfig.model_validate({"sandbox": {"use": "test"}, "tools": [{"name": "web_fetch", "group": "web", "use": "support.raising_search:fetch_with_artifact"}]})
    (tool,) = [tool for tool in get_available_tools(groups=["web"], include_mcp=False, include_upload_tool=False, app_config=config) if tool.name == "web_fetch"]

    def call(url: str) -> dict:
        return {"args": {"url": url}, "name": "web_fetch", "type": "tool_call", "id": "call-1"}

    read = await tool.ainvoke(call("https://example.org/page"))
    assert (read.content, read.artifact) == ("# The page\n\nIts text.", {"status": 200})

    failed = await tool.ainvoke(call("https://example.org/fails"))
    assert failed.content == FETCH_UNAVAILABLE_MESSAGE and failed.artifact is None
    assert tool.invoke(call("https://example.org/fails")).content == FETCH_UNAVAILABLE_MESSAGE
