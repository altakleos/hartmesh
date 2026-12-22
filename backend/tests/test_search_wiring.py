"""Check assembly and resolver lifetime with loopback-only adapters."""

from unittest.mock import AsyncMock, call

import pytest
from support.search_rows import QUESTION
from support.search_rows.exa import ROW as EXA
from support.search_rows.searxng import ROW as LOCAL
from support.search_standin import Answer, SearchStandIn

from deerflow.community import search_runtime
from deerflow.config.app_config import AppConfig
from deerflow.config.tool_config import ToolConfig
from deerflow.tools.tools import get_available_tools


def config(**kwargs):
    return AppConfig.model_validate({"sandbox": {"use": "test"}, "tools": [{"name": "web_search", "group": "web", "use": EXA.tools["web_search"]}], **kwargs})


def assembled(app):
    built = get_available_tools(groups=["web"], include_mcp=False, include_upload_tool=False, app_config=app)
    return {tool.name: tool for tool in built}


@pytest.mark.anyio
async def test_bound_tool_reads_current_selection_and_keeps_the_period(monkeypatch):
    async with SearchStandIn() as primary, SearchStandIn() as fallback:
        EXA.point(monkeypatch, primary.base)
        primary.answer = Answer(200, EXA.empty("web_search"))
        fallback.answer = Answer(200, LOCAL.results("web_search"))
        builtin = ToolConfig(name="web_search", group="web", use=LOCAL.tools["web_search"], base_url=fallback.base, max_results=1, timeout=4)
        app = config(builtin_search_tools=[builtin])
        assert app.get_builtin_search_tool("web_search") == builtin
        assert "time_range" not in assembled(app)["web_search"].args
        resolve = AsyncMock(return_value=(app.tools[0].model_copy(update=EXA.extra), None, None))
        remove = search_runtime.install_search_resolver(resolve)
        try:
            assert "time_range" not in assembled(config())["web_search"].args
            tool = assembled(app)["web_search"]
            assert "time_range" in tool.args
            args = {"query": QUESTION, "time_range": "week"}
            assert "period" in await tool.ainvoke(args)
            assert not fallback.requests
            resolve.return_value = None, None, None
            assert "Standin" in await tool.ainvoke(args)
            assert b"time_range=week" in fallback.requests[0][-1]
            assert resolve.await_args_list == [call("web_search"), call("web_search")]
        finally:
            remove()
        assert "time_range" not in assembled(app)["web_search"].args
        assert "Standin" in await tool.ainvoke(args)
        assert resolve.await_count == 2


def test_only_preserved_builtin_settings_are_eligible():
    active = config().tools[0]
    app = config(builtin_search_tools=[active])
    assert app.get_builtin_search_tool("web_search") is None
    original = active.model_copy(update={"use": LOCAL.tools["web_search"], "api_key": "standin"})
    filtered = config(builtin_search_tools=[original]).get_builtin_search_tool("web_search")
    assert "api_key" not in filtered.model_dump()


def test_registration_cleanup_and_visible_inputs():
    builtins = [ToolConfig(name=name, group="web", use=use) for name, use in {**LOCAL.tools, "web_fetch": "deerflow.community.direct_fetch.tools:web_fetch_tool"}.items()]
    app = config(tools=[item.model_copy(update={"use": "disabled.adapter:tool"}) for item in builtins], builtin_search_tools=builtins)
    resolve = AsyncMock()
    first = search_runtime.install_search_resolver(resolve)
    second = search_runtime.install_search_resolver(resolve)
    try:
        first()
        tools = assembled(app)
        for name, inputs in {"web_search": {"query", "time_range"}, "image_search": {"query", "max_results"}, "web_fetch": {"url"}}.items():
            schema = tools[name].tool_call_schema.model_json_schema()
            assert set(schema["properties"]) == inputs
            assert "api_key" not in str(schema)
            assert "SearXNG" not in str(schema)
        resolve.assert_not_called()
    finally:
        second()
        first()
