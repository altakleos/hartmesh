"""Only browser and reader material available in a tool result carries a source."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from deerflow.community.browser_automation import tools as browser
from deerflow.community.browser_automation.session import BrowserSession
from deerflow.community.browserless import tools as browserless
from deerflow.community.jina_ai import jina_client
from deerflow.community.jina_ai import tools as jina
from deerflow.community.web_reads import observe_web_reads

pytestmark = pytest.mark.asyncio


@pytest.fixture
def session(monkeypatch):
    async def run(coro):
        return await coro

    active = BrowserSession(SimpleNamespace(run=run), headless=True, timeout_ms=1000, viewport={})
    monkeypatch.setattr(browser, "_get_tool_config", lambda *_: {})
    monkeypatch.setattr(browser, "_validate_url", lambda *_: None)
    monkeypatch.setattr(browser, "_resolve_session", lambda *_: nullcontext(active))
    monkeypatch.setattr("deerflow.spaces.chat_screenshots.native_screenshot_writer", AsyncMock(return_value=None))
    return active


def runtime(tmp_path):
    return SimpleNamespace(context={}, state={"thread_data": {"outputs_path": str(tmp_path)}})


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        (browser.browser_click_tool, {"ref": 2}),
        (browser.browser_navigate_tool, {"url": "https://example.org"}),
        (browser.browser_type_tool, {"ref": 3, "text": "test"}),
        (browser.browser_back_tool, {}),
        (browser.browser_snapshot_tool, {}),
        (browser.browser_get_text_tool, {}),
        (browser.browser_screenshot_tool, {}),
    ],
)
async def test_local_session_startup_failure(session, tool, args, tmp_path):
    session._ensure_page = AsyncMock(side_effect=RuntimeError("unavailable"))
    with observe_web_reads() as reads:
        result = await tool.coroutine(runtime=runtime(tmp_path), tool_call_id="call", **args)
    assert "unavailable" in result.update["messages"][0].content and not reads


async def test_local_click_guidance_and_page_error_with_same_words(session, tmp_path):
    page = MagicMock()
    page.locator.return_value.count = AsyncMock(return_value=0)
    session._ensure_page = AsyncMock(return_value=page)
    with observe_web_reads() as reads:
        result = await browser.browser_click_tool.coroutine(runtime(tmp_path), 2, "call")
    assert "fresh refs" in result.update["messages"][0].content and not reads
    page.inner_text = AsyncMock(side_effect=RuntimeError("unavailable"))
    with observe_web_reads() as reads:
        result = await browser.browser_get_text_tool.coroutine(runtime(tmp_path), "call")
    assert "unavailable" in result.update["messages"][0].content and reads == ["browser_get_text"]


async def test_click_timeout_replaces_the_diagnostic_with_local_guidance(session, tmp_path):
    timeout = type("TimeoutError", (Exception,), {"__module__": "playwright.async_api"})
    page = MagicMock()
    locator = page.locator.return_value
    locator.count = AsyncMock(return_value=1)
    locator.first.scroll_into_view_if_needed = AsyncMock()
    locator.first.click = AsyncMock(side_effect=timeout("hidden diagnostic"))
    session._ensure_page = AsyncMock(return_value=page)
    with observe_web_reads() as reads:
        result = await browser.browser_click_tool.coroutine(runtime(tmp_path), 2, "call")
    message = result.update["messages"][0].content
    assert "not clickable" in message and "hidden diagnostic" not in message and not reads


async def test_progress_frame_failure_is_hidden_but_requested_capture_error_is_delivered(session, tmp_path):
    page = SimpleNamespace(screenshot=AsyncMock(side_effect=RuntimeError("remote diagnostic")), evaluate=AsyncMock(return_value={"url": "https://example.org", "title": "Page", "elements": []}))
    session._ensure_page = AsyncMock(return_value=page)
    with observe_web_reads() as reads:
        result = await browser.browser_snapshot_tool.coroutine(runtime(tmp_path), "call")
    assert reads == ["browser_snapshot"] and "remote diagnostic" not in result.update["messages"][0].content
    with observe_web_reads() as reads:
        result = await browser.browser_screenshot_tool.coroutine(runtime(tmp_path), "call")
    assert reads == ["browser_screenshot"] and "remote diagnostic" in result.update["messages"][0].content


async def test_browser_screenshot_publication(session, tmp_path, monkeypatch):
    page = SimpleNamespace(screenshot=AsyncMock(return_value=b"page"))
    session._ensure_page = AsyncMock(return_value=page)
    with observe_web_reads() as reads:
        result = await browser.browser_screenshot_tool.coroutine(runtime(tmp_path), "call")
    assert result.update["artifacts"] and reads == ["browser_screenshot"]
    monkeypatch.setattr(browser, "_publish_screenshot_no_overwrite", MagicMock(side_effect=OSError("disk full")))
    with observe_web_reads() as reads:
        result = await browser.browser_screenshot_tool.coroutine(runtime(tmp_path), "call")
    assert "disk full" in result.update["messages"][0].content and not reads


async def test_capture_publication_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(browserless, "_get_tool_config", lambda *_: {})
    monkeypatch.setattr(browserless, "_validate_capture_url", lambda *_, **kw: None)
    monkeypatch.setattr(browserless, "_validate_backend_base_url", lambda *_: None)
    client = SimpleNamespace(capture_screenshot=AsyncMock(return_value=SimpleNamespace(content=b"page")), redact=str)
    monkeypatch.setattr(browserless, "_get_browserless_client", lambda *_: client)
    monkeypatch.setattr(browserless, "_write_capture_output", MagicMock(side_effect=OSError("disk full")))
    with observe_web_reads() as reads:
        result = await browserless.web_capture_tool.coroutine(runtime(tmp_path), "https://example.org", "call")
    assert "disk full" in result.update["messages"][0].content and not reads


@pytest.mark.parametrize("operation", ["capture", "html", "markdown"])
async def test_fetch_client_setup_and_remote_error(monkeypatch, tmp_path, operation):
    from deerflow.community.crawl4ai import tools as crawl
    from deerflow.community.crawl4ai.crawl4ai_client import Crawl4AiClient

    for mod in (browserless, crawl):
        monkeypatch.setattr(mod, "_get_tool_config", lambda *_: {})
        monkeypatch.setattr(mod, "validate_public_http_url", lambda *_, **kw: None)
        monkeypatch.setattr(mod, "_validate_backend_base_url", lambda *_: None)
    monkeypatch.setattr(browserless, "_validate_capture_url", lambda *_, **kw: None)
    monkeypatch.setattr(browserless, "_get_browserless_client", lambda *_: browserless.BrowserlessClient("https://local.invalid"))
    monkeypatch.setattr(crawl, "_build_client", lambda *_: Crawl4AiClient("https://local.invalid"))

    async def invoke():
        url = "https://example.org"
        if operation == "capture":
            return await browserless.web_capture_tool.coroutine(runtime(tmp_path), url, "call")
        if operation == "html":
            return await browserless.web_fetch_tool.coroutine(url)
        return await crawl.web_fetch_tool.coroutine(url)

    factory = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", MagicMock(side_effect=ValueError("setup")))
    with observe_web_reads() as reads:
        assert "setup" in str(await invoke())
    assert not reads
    transport = httpx.MockTransport(lambda _: httpx.Response(503, text="diagnostic"))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: factory(transport=transport, **kw))
    with observe_web_reads() as reads:
        assert "diagnostic" in str(await invoke())
    assert reads == ["web_capture" if operation == "capture" else "web_fetch"]


async def test_reader_admission_and_identical_provider_text(monkeypatch):
    monkeypatch.delenv("JINA_API_KEY", raising=False)
    monkeypatch.setattr(jina, "get_app_config", lambda: SimpleNamespace(get_tool_config=lambda _: None))
    monkeypatch.setattr(jina, "validate_hosted_fetch_url", lambda _: None)
    sent = []

    def answer(request):
        sent.append(True)
        return httpx.Response(200, text="Error: Local Jina request admission rejected: queue full")

    factory = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: factory(**kw, transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(jina_client, "get_admission", MagicMock(side_effect=jina_client.JinaAdmissionError("queue full")))
    with observe_web_reads() as reads:
        refused = await jina.web_fetch_tool.coroutine("https://example.org")
    assert not reads and not sent
    monkeypatch.setattr(jina_client, "get_admission", lambda _: None)
    with observe_web_reads() as reads:
        received = await jina.web_fetch_tool.coroutine("https://example.org")
    assert received == refused and reads == ["web_fetch"] and sent == [True]
