"""How long one search or page read may take, and the entry field that changes it.

Every configured ``web_search``, ``image_search`` and ``web_fetch`` runs under
a limit: the entry's ``timeout`` when it has one, otherwise 20 seconds for a
search (retries included) and 60 for a page read. A ``timeout`` outside 1 to
120 seconds stops the configuration from loading, so the Gateway does not start
on it, and the error names the field and the rule but never the entry, which
holds the key.
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest
import yaml
from langchain_core.tools import StructuredTool
from pydantic import ValidationError

from deerflow.community.search_guard import FETCH_UNAVAILABLE_MESSAGE, SEARCH_UNAVAILABLE_MESSAGE, call_limit, guard_search_tool
from deerflow.config.app_config import AppConfig
from deerflow.config.tool_config import ToolConfig

pytestmark = pytest.mark.anyio

KEY = "standin-key-tail-9f3e"


def test_a_search_may_take_twenty_seconds_and_a_page_read_sixty():
    assert call_limit("web_search", {}) == 20
    assert call_limit("image_search", {}) == 20
    assert call_limit("web_fetch", {}) == 60


def test_an_entry_s_own_timeout_is_its_limit():
    assert call_limit("web_search", {"timeout": 5}) == 5
    assert call_limit("web_fetch", {"timeout": 90}) == 90
    assert call_limit("image_search", {"timeout": 1}) == 1


BAD = [0, 0.5, 121, -3, "soon", True, None, float("nan"), float("inf"), [5]]


@pytest.mark.parametrize("value", BAD, ids=repr)
@pytest.mark.parametrize("name", ["web_search", "image_search", "web_fetch"])
def test_a_bad_timeout_stops_the_configuration_naming_the_field(tmp_path, monkeypatch, name, value):
    monkeypatch.setenv("STANDIN_SEARCH_KEY", KEY)
    path = tmp_path / "config.yaml"
    entry = {"name": name, "group": "web", "use": "deerflow.community.serper.tools:web_search_tool", "api_key": "$STANDIN_SEARCH_KEY", "timeout": value}
    path.write_text(yaml.safe_dump({"sandbox": {"use": "test"}, "tools": [entry]}, allow_unicode=True), encoding="utf-8")

    with pytest.raises(ValidationError) as caught:
        AppConfig.from_file(str(path))

    assert caught.value.errors()[0]["loc"][:2] == ("tools", 0)
    assert "timeout must be" in str(caught.value)
    assert KEY[-6:] not in str(caught.value), "the entry holds the key"
    assert KEY[-6:] not in repr(caught.value.errors(include_input=False))


def test_an_entry_checked_alone_does_not_print_its_key():
    with pytest.raises(ValidationError) as caught:
        ToolConfig(name="web_search", group="web", use="x:y", api_key=KEY, timeout=0)
    assert "timeout must be from 1 to 120 seconds" in str(caught.value)
    assert KEY[-6:] not in str(caught.value)


@pytest.mark.parametrize("value", [1, 7.5, 120, "30"], ids=repr)
def test_a_timeout_in_range_loads(value):
    assert ToolConfig(name="web_search", group="web", use="x:y", timeout=value).model_extra["timeout"] == value


def test_other_tools_keep_their_own_timeout_meaning():
    # Only the three guarded tools read ``timeout`` as a call limit.
    assert ToolConfig(name="bash", group="sandbox", use="x:y", timeout=600).model_extra["timeout"] == 600


def _slow(name: str, seconds: float) -> StructuredTool:
    async def run(query: str = "", url: str = "") -> str:
        await asyncio.sleep(seconds)
        return "# A page\n\nIt was read." if name == "web_fetch" else json.dumps([{"title": "T", "url": "https://example.org/t"}])

    return StructuredTool.from_function(coroutine=run, name=name, description="standin")


async def test_a_slow_page_within_its_limit_is_still_read():
    guarded = guard_search_tool(_slow("web_fetch", 1.2), "tests.standin:web_fetch_tool", {"timeout": 3})
    assert await guarded.ainvoke({"url": "https://example.org/slow"}) == "# A page\n\nIt was read."


async def test_a_search_past_its_entry_s_limit_ends_there():
    guarded = guard_search_tool(_slow("web_search", 10), "tests.standin:web_search_tool", {"timeout": 1})
    started = time.monotonic()
    assert await guarded.ainvoke({"query": "q"}) == SEARCH_UNAVAILABLE_MESSAGE
    assert time.monotonic() - started < 2.5


async def test_a_page_read_past_its_limit_says_so():
    guarded = guard_search_tool(_slow("web_fetch", 10), "tests.standin:web_fetch_tool", {"timeout": 1})
    assert await guarded.ainvoke({"url": "https://example.org/slow"}) == FETCH_UNAVAILABLE_MESSAGE


@pytest.mark.parametrize("timeout", [1, 2])
async def test_the_default_fetch_still_names_a_slow_site(monkeypatch, timeout):
    """The default fetch's own deadline is the site's; it answers inside the call's limit.

    With an entry ``timeout`` both the call and the site have one, and the
    site's must fire first: the slow party is the site, not the fetch service.
    """
    import ipaddress
    from types import SimpleNamespace

    import httpx

    from deerflow.community.direct_fetch import tools as direct_tools
    from deerflow.config.tool_config import ToolConfig as Entry

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(30)
        return httpx.Response(200, text="late", request=request)

    async def public(hostname: str):
        return [ipaddress.ip_address("93.184.216.34")]

    real_client = direct_tools.DirectFetchClient

    def client(**kwargs):
        return real_client(resolver=public, transport=httpx.MockTransport(slow), **kwargs)

    entry = Entry(name="web_fetch", group="web", use="deerflow.community.direct_fetch.tools:web_fetch_tool", timeout=timeout)
    monkeypatch.setattr(direct_tools, "DirectFetchClient", client)
    monkeypatch.setattr(direct_tools, "get_app_config", lambda: SimpleNamespace(get_tool_config=lambda name: entry if name == "web_fetch" else None))
    guarded = guard_search_tool(direct_tools.web_fetch_tool, entry.use, entry.model_extra)

    started = time.monotonic()
    outcome = await guarded.ainvoke({"args": {"url": "https://example.org/slow"}, "name": "web_fetch", "type": "tool_call", "id": "call-slow"})
    content = outcome.update["messages"][0].content if hasattr(outcome, "update") else outcome.content
    assert "did not answer in time" in str(content), content
    assert time.monotonic() - started < timeout


async def test_a_fetch_waiting_for_a_place_still_gets_its_limit(monkeypatch):
    """Four fetches run at once; a fifth waits, and the wait is not taken from its site's time."""
    import ipaddress
    from types import SimpleNamespace

    import httpx

    from deerflow.community.direct_fetch import tools as direct_tools
    from deerflow.config.tool_config import ToolConfig as Entry

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1.2)
        return httpx.Response(200, text="A page that took its time.", headers={"Content-Type": "text/plain"}, request=request)

    async def public(hostname: str):
        return [ipaddress.ip_address("93.184.216.34")]

    real_client = direct_tools.DirectFetchClient
    monkeypatch.setattr(direct_tools, "DirectFetchClient", lambda **kwargs: real_client(resolver=public, transport=httpx.MockTransport(slow), **kwargs))
    entry = Entry(name="web_fetch", group="web", use="deerflow.community.direct_fetch.tools:web_fetch_tool", timeout=2)
    monkeypatch.setattr(direct_tools, "get_app_config", lambda: SimpleNamespace(get_tool_config=lambda name: entry if name == "web_fetch" else None))
    guarded = guard_search_tool(direct_tools.web_fetch_tool, entry.use, entry.model_extra)

    def call(i: int) -> dict:
        return {"args": {"url": f"https://example.org/{i}"}, "name": "web_fetch", "type": "tool_call", "id": f"call-{i}"}

    outcomes = await asyncio.gather(*(guarded.ainvoke(call(i)) for i in range(direct_tools.CONCURRENT_FETCHES + 1)))
    contents = [outcome.update["messages"][0].content if hasattr(outcome, "update") else outcome.content for outcome in outcomes]
    assert all("took its time" in str(content) for content in contents), contents


async def test_a_search_waiting_for_a_place_still_ends_within_its_limit(monkeypatch):
    """The built-in search runs four at once; a fifth waits, and the wait counts against its limit."""
    from unittest.mock import MagicMock

    from deerflow.community.searxng import tools as searxng_tools

    async def stalled(query, **kwargs):
        await asyncio.sleep(30)

    client = MagicMock()
    client.search_with_status = stalled
    monkeypatch.setattr(searxng_tools, "_get_searxng_client", lambda *args: client)
    monkeypatch.setattr(searxng_tools, "_get_tool_config", lambda name: None)
    use = "deerflow.community.searxng.tools:web_search_tool"
    guarded = guard_search_tool(searxng_tools.web_search_tool, use, {"timeout": 1})

    started = time.monotonic()
    replies = await asyncio.gather(*(guarded.ainvoke({"query": f"q{i}"}) for i in range(searxng_tools.CONCURRENT_SEARCHES * 2 + 1)))
    assert replies == [SEARCH_UNAVAILABLE_MESSAGE] * len(replies)
    assert time.monotonic() - started < 2.0


@pytest.mark.parametrize("name", ["web_search", "web_fetch"])
async def test_without_a_timeout_the_default_is_the_limit(monkeypatch, name):
    """The defaults are what a call without ``timeout`` gets: scaled to a second here."""
    from deerflow.community import search_guard

    monkeypatch.setitem(search_guard.DEFAULT_LIMITS, name, 1.0)
    guarded = guard_search_tool(_slow(name, 10), f"tests.standin:{name}_tool", {})
    started = time.monotonic()
    reply = await guarded.ainvoke({"url": "https://example.org/x"} if name == "web_fetch" else {"query": "q"})
    assert reply == (FETCH_UNAVAILABLE_MESSAGE if name == "web_fetch" else SEARCH_UNAVAILABLE_MESSAGE)
    assert 0.9 <= time.monotonic() - started < 2.5


@pytest.mark.parametrize(("extra", "page_wait", "request_timeout"), [({"timeout": 10}, "8", 10), ({"timeout": 30}, "28", 30), ({}, "10", 10)])
async def test_jinas_wait_for_the_page_ends_before_the_call(monkeypatch, extra, page_wait, request_timeout):
    """Jina's ``timeout`` is its wait for the page, the client's request timeout and the call's limit.

    Only Jina's wait ends early, so its answer at the end of that wait is not raced by
    the client's own timeout, nor by the call's limit.
    """
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from deerflow.community.jina_ai import jina_client
    from deerflow.community.jina_ai import tools as jina_tools
    from deerflow.config.tool_config import ToolConfig as Entry

    response = MagicMock(status_code=200, text="<html><body><p>A page that took its time.</p></body></html>")
    client = MagicMock()
    client.post = AsyncMock(return_value=response)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(jina_client.httpx, "AsyncClient", lambda **options: client)
    entry = Entry(name="web_fetch", group="web", use="deerflow.community.jina_ai.tools:web_fetch_tool", **extra)
    monkeypatch.setattr(jina_tools, "get_app_config", lambda: SimpleNamespace(get_tool_config=lambda name: entry))
    guarded = guard_search_tool(jina_tools.web_fetch_tool, entry.use, entry.model_extra)
    await guarded.ainvoke({"url": "https://example.org/a"})
    (call,) = client.post.await_args_list
    assert call.kwargs["headers"]["X-Timeout"] == page_wait
    assert call.kwargs["timeout"] == request_timeout
