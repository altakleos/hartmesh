"""Any configured search is held to the rule by tool assembly, not by its own code.

A search the product has never seen -- here one the test adds, which raises
with a secret and the question in its text -- reaches the AI as the fixed
sentence once ``get_available_tools`` has built it, and leaves one log line
that names it and carries neither.
"""

from __future__ import annotations

import json
import logging

import pytest
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from support.raising_search import SECRET

from deerflow.community.search_guard import FETCH_UNAVAILABLE_MESSAGE, IMAGE_SEARCH_UNAVAILABLE_MESSAGE, SEARCH_UNAVAILABLE_MESSAGE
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
                {"name": "image_search", "group": "web", "use": "support.raising_search:image_search_tool"},
                {"name": "web_fetch", "group": "web", "use": "support.raising_search:web_fetch_tool"},
            ],
        }
    )
    built = get_available_tools(groups=["web"], include_mcp=False, include_upload_tool=False, app_config=config)
    return {tool.name: tool for tool in built}


@pytest.mark.parametrize(
    ("name", "args", "sentence"),
    [
        ("web_search", {"query": QUESTION}, SEARCH_UNAVAILABLE_MESSAGE),
        ("image_search", {"query": QUESTION}, IMAGE_SEARCH_UNAVAILABLE_MESSAGE),
        ("web_fetch", {"url": f"https://example.org/{QUESTION.replace(' ', '-')}"}, FETCH_UNAVAILABLE_MESSAGE),
    ],
)
async def test_an_unknown_search_that_raises_reads_the_sentence(caplog, name, args, sentence):
    caplog.set_level(logging.DEBUG)
    tool = _tools()[name]

    assert await tool.ainvoke(args) == sentence
    assert tool.invoke(args) == sentence, "the sync path is held to the same rule"

    logged = "\n".join(record.getMessage() + (record.exc_text or "") for record in caplog.records)
    assert SECRET not in logged and "supplier" not in logged
    lines = [record for record in caplog.records if record.levelno >= logging.WARNING]
    # The class names the fault for the operator; its text, which carried the secret, stays out.
    kind = "ValueError" if name == "web_fetch" else "RuntimeError"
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


def test_a_synth_keeps_the_assembled_searches():
    """A synth keeps a tool by the module of its function; the guard must not hide that module."""
    from deerflow.agent_instances.runtime import instance_tools

    uses = {
        "web_search": "deerflow.community.searxng.tools:web_search_tool",
        "image_search": "deerflow.community.searxng.tools:image_search_tool",
        "web_fetch": "deerflow.community.direct_fetch.tools:web_fetch_tool",
    }
    config = AppConfig.model_validate({"sandbox": {"use": "test"}, "tools": [{"name": name, "group": "web", "use": use} for name, use in uses.items()]})
    built = get_available_tools(groups=["web"], include_mcp=False, include_upload_tool=False, app_config=config)

    assert sorted(tool.name for tool in instance_tools(built) if tool.name in uses) == sorted(uses)


async def test_an_unknown_search_that_finds_nothing_is_not_a_failure(caplog):
    caplog.set_level(logging.DEBUG)
    config = AppConfig.model_validate({"sandbox": {"use": "test"}, "tools": [{"name": "web_search", "group": "web", "use": "support.raising_search:finds_nothing"}]})
    (tool,) = [tool for tool in get_available_tools(groups=["web"], include_mcp=False, include_upload_tool=False, app_config=config) if tool.name == "web_search"]
    assert await tool.ainvoke({"query": QUESTION}) == "[]"
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]


async def test_a_guarded_search_still_receives_the_run_config():
    """LangChain passes ``config`` only to a function that names it; the guard must still name it."""
    from deerflow.community.search_guard import guard_search_tool

    @tool("web_search", parse_docstring=True)
    async def needs_config(query: str, config: RunnableConfig) -> str:
        """Search with the run's settings.

        Args:
            query: What to look for.
        """
        return json.dumps([{"title": config["configurable"]["seen"], "url": "https://example.org/c", "content": query}])

    guarded = guard_search_tool(needs_config, "tests.inline:needs_config", {})
    reply = await guarded.ainvoke({"query": "q"}, config={"configurable": {"seen": "the run's own"}})
    assert json.loads(reply)[0]["title"] == "the run's own"


async def test_a_search_written_as_a_class_still_builds_and_answers():
    """A class tool has no function to wrap: it is left as it is, and the agent still builds."""
    from langgraph.prebuilt import ToolNode

    config = AppConfig.model_validate({"sandbox": {"use": "test"}, "tools": [{"name": "web_search", "group": "web", "use": "support.raising_search:class_search_tool"}]})
    (tool,) = [tool for tool in get_available_tools(groups=["web"], include_mcp=False, include_upload_tool=False, app_config=config) if tool.name == "web_search"]
    ToolNode([tool])  # reads the tool's injected arguments, as building an agent does
    assert await tool.ainvoke({"query": "q"}) == "[]"


async def test_a_hook_after_the_limit_fired_changes_nothing(caplog):
    caplog.set_level(logging.ERROR, logger="deerflow.community.search_guard")
    from support.raising_search import keeps_going_after_its_limit

    from deerflow.community.search_guard import guard_search_tool

    guarded = guard_search_tool(keeps_going_after_its_limit, "support.raising_search:keeps_going_after_its_limit", {"timeout": 1})
    assert await guarded.ainvoke({"query": "q"}) == SEARCH_UNAVAILABLE_MESSAGE
    assert [record.getMessage() for record in caplog.records] == ["web_search (raising_search) failed: no_answer"]
