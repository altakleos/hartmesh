"""Run the bundled search adapters against isolated loopback services."""

import asyncio
import ipaddress
import json
from unittest.mock import AsyncMock

import httpx
import pytest
from support.search_rows import PAGE, QUESTION, rows
from support.search_standin import LEAK, STALL, Answer, SearchStandIn, failure_body

from deerflow.community.search_guard import UNAVAILABLE_MESSAGES
from deerflow.community.search_runtime import SearchResult, check_search, routed_search_tool
from deerflow.config.app_config import peek_current_app_config
from deerflow.config.tool_config import ToolConfig

pytestmark = pytest.mark.anyio
PROVIDERS = {row.provider: row for row in rows()}


def settings(provider, server, name="web_search", **overrides):
    row = PROVIDERS[provider]
    options = dict(row.extra)
    if provider == "searxng":
        options["max_results"] = 1
    if row.address_field:
        options[row.address_field] = server.base
    return ToolConfig(name=name, group="web", use=row.tools[name], **{**options, **overrides})


def sign(status, body, message):
    if status == 403 and body.get("tag") == "invalid":
        return "key_refused"
    if status == 432:
        return "limit_reached"


def call(name="web_search", **args):
    return {"type": "tool_call", "name": name, "args": {"query": QUESTION, **args}, "id": "call-test"}


@pytest.mark.parametrize("provider", sorted(set(PROVIDERS) - {"searxng"}))
async def test_fallback_has_its_own_endpoint_and_classifies_before_the_sdk(monkeypatch, provider, caplog):
    async with SearchStandIn() as primary, SearchStandIn() as fallback:
        PROVIDERS[provider].point(monkeypatch, primary.base)
        primary.answer = Answer(403, failure_body(tag="invalid"))
        fallback.answer = Answer(200, PROVIDERS["searxng"].results("web_search"))
        observed = AsyncMock()
        tool = routed_search_tool(settings("searxng", fallback), settings(provider, primary), classify=sign, observe=observed)
        before = peek_current_app_config()
        events = [item async for item in tool.astream_events(call(time_range="week"), version="v2")]
        assert peek_current_app_config() is before
        assert len(primary.requests) == len(fallback.requests) == 1
        assert b"time_range=week" in fallback.requests[0][-1]
        assert "Standin" in events[-1]["data"]["output"].content
        assert events[-1]["data"]["output"].status == "success"
        assert [c.args for c in observed.await_args_list] == [(False, SearchResult("refused", 403, "key_refused")), (True, SearchResult("ok"))]
        for fragment in (*LEAK, PROVIDERS[provider].extra["api_key"]):
            assert fragment not in str(events) + caplog.text + str(fallback.requests)


async def test_empty_results_and_period_note(monkeypatch):
    async with SearchStandIn() as primary, SearchStandIn() as fallback:
        PROVIDERS["exa"].point(monkeypatch, primary.base)
        primary.answer = Answer(200, PROVIDERS["exa"].empty("web_search"))
        tool = routed_search_tool(settings("searxng", fallback), settings("exa", primary))
        assert json.loads(await tool.ainvoke({"query": QUESTION})) == []
        annotated = json.loads(await tool.ainvoke({"query": QUESTION, "time_range": "day"}))
        assert annotated["results"] == [] and "period" in annotated["note"]
        assert not fallback.requests


async def test_live_choice_and_failed_observer(monkeypatch):
    async with SearchStandIn() as primary, SearchStandIn() as fallback:
        PROVIDERS["brave"].point(monkeypatch, primary.base)
        primary.answer = Answer(200, {"results": "wrong shape"})
        fallback.answer = Answer(500)
        observe = AsyncMock(side_effect=RuntimeError("do not publish"))
        resolve = AsyncMock(side_effect=[(settings("brave", primary, "image_search"), observe, None), (None, observe, None)])
        tool = routed_search_tool(settings("searxng", fallback, "image_search"), resolve=resolve)
        result = await tool.ainvoke(call("image_search"))
        assert result.status == "error" and result.content == UNAVAILABLE_MESSAGES["image_search"]
        assert observe.await_args_list[0].args[1].kind == "unreadable"
        fallback.answer = Answer(200, PROVIDERS["searxng"].results("image_search"))
        assert (await tool.ainvoke(call("image_search"))).status == "success"
        assert len(primary.requests) == 1 and len(fallback.requests) == 2


async def test_deadline_is_per_attempt_and_cancellation_ends_the_route(monkeypatch):
    async with SearchStandIn() as primary, SearchStandIn() as fallback:
        PROVIDERS["tavily"].point(monkeypatch, primary.base)
        primary.answer = STALL
        fallback.answer = Answer(200, PROVIDERS["searxng"].results("web_search"))
        observe = AsyncMock()
        tool = routed_search_tool(settings("searxng", fallback, timeout=1), settings("tavily", primary, timeout=1), observe=observe)
        assert (await tool.ainvoke(call())).status == "success"
        assert observe.await_args_list[0].args[1].kind == "no_answer"
        task = asyncio.create_task(tool.ainvoke(call()))
        async with asyncio.timeout(3):
            while len(primary.requests) < 2:
                await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(fallback.requests) == 1 and await primary.settled() == 0


async def test_probe_uses_its_own_question_and_one_result(monkeypatch):
    async with SearchStandIn() as primary:
        PROVIDERS["tavily"].point(monkeypatch, primary.base)
        primary.answer = Answer(432, failure_body())
        cfg = settings("tavily", primary, max_results=7)
        assert await check_search(cfg, classify=sign) == SearchResult("limit", 432, "limit_reached")
        (request,) = primary.requests
        data = json.loads(request[-1])
        assert data["max_results"] == 1 and data["query"] and data["query"] != QUESTION
        assert cfg.max_results == 7


async def test_queued_builtin_does_not_report_an_outage(monkeypatch):
    from deerflow.community.searxng import tools

    monkeypatch.setattr(tools, "_search_slots", lambda: asyncio.Semaphore(0))
    observe = AsyncMock()
    async with SearchStandIn() as server:
        tool = routed_search_tool(settings("searxng", server, timeout=1), observe=observe)
        result = await tool.ainvoke(call())
        assert result.status == "error" and not server.requests
        observe.assert_not_awaited()


async def test_reader_preserves_call_identity_only_for_local_fetch(monkeypatch):
    from deerflow.community.direct_fetch import tools

    requests = []

    async def resolve(host):
        return [ipaddress.ip_address("93.184.216.34")]

    def handler(request):
        requests.append(request)
        return httpx.Response(200, text="Direct page")

    client = tools.DirectFetchClient
    monkeypatch.setattr(tools, "DirectFetchClient", lambda **kw: client(**kw, resolver=resolve, transport=httpx.MockTransport(handler)))
    async with SearchStandIn() as primary:
        row = PROVIDERS["groundroute"]
        row.point(monkeypatch, primary.base)
        local = ToolConfig(name="web_fetch", group="web", use="deerflow.community.direct_fetch.tools:web_fetch_tool", timeout=10)
        tool = routed_search_tool(local, settings("groundroute", primary, "web_fetch"))
        query = {"type": "tool_call", "name": "web_fetch", "args": {"url": PAGE}, "id": "page-call"}
        primary.answer = Answer(200, row.results("web_fetch"))
        assert "page text" in (await tool.ainvoke(query)).content
        assert not requests
        primary.answer = Answer(403, failure_body())
        result = await tool.ainvoke(query)
        (message,) = result.update["messages"]
        assert message.content == "Direct page" and message.tool_call_id == "page-call"
        (request,) = requests
        assert request.headers["host"] == "example.org"
        assert "authorization" not in request.headers
        assert len(primary.requests) == 2


async def test_concurrent_searches_have_independent_scopes():
    from deerflow.config.app_config import AppConfig, pop_current_app_config, push_current_app_config

    async with SearchStandIn() as a, SearchStandIn() as b:
        a.answer = b.answer = Answer(200, PROVIDERS["searxng"].results("web_search"))
        first, second = settings("searxng", a), settings("searxng", b)
        original = AppConfig.model_construct(tools=[first])._build_name_indexes()
        push_current_app_config(original)
        try:
            left, right = routed_search_tool(first), routed_search_tool(second)
            await asyncio.gather(left.ainvoke(call(time_range="year")), right.ainvoke(call(time_range="week")))
            assert b"time_range=year" in a.requests[0][-1] and b"time_range=week" in b.requests[0][-1]
            assert peek_current_app_config() is original
            assert original.get_tool_config("web_search") is first
        finally:
            pop_current_app_config()


@pytest.mark.parametrize("provider", ["firecrawl", "fastcrw", "serper"])
async def test_probe_does_not_retry_a_bad_gateway(monkeypatch, provider):
    async with SearchStandIn() as primary:
        PROVIDERS[provider].point(monkeypatch, primary.base)
        primary.answer = Answer(502, failure_body())
        cfg = settings(provider, primary, max_retries=3)
        assert (await check_search(cfg)).kind == "server"
        assert len(primary.requests) == 1


async def test_limit_without_a_matching_sign_cannot_restrict_a_key(monkeypatch):
    async with SearchStandIn() as primary:
        PROVIDERS["exa"].point(monkeypatch, primary.base)
        primary.answer = Answer(402, failure_body())
        cfg = settings("exa", primary)
        assert await check_search(cfg, classify=sign) == SearchResult("limit", 402)


async def test_match_only_the_message_field_even_when_error_is_a_string(monkeypatch):
    async with SearchStandIn() as primary:
        PROVIDERS["exa"].point(monkeypatch, primary.base)
        primary.answer = Answer(429, {"message": "balance low", "error": "other"})
        cfg = settings("exa", primary)

        def match(status, body, message):
            return "limit_reached" if message == "balance low" else None

        assert await check_search(cfg, classify=match) == SearchResult("limit", 429, "limit_reached")


async def test_successful_http_status_can_contain_an_explicit_service_error(monkeypatch):
    async with SearchStandIn() as primary:
        PROVIDERS["tencent_wsa"].point(monkeypatch, primary.base)
        primary.answer = Answer(200, {"Response": {"Error": {"Code": "AuthFailure", "Message": "check"}}})
        cfg = settings("tencent_wsa", primary)

        def match(status, body, message):
            return "key_refused" if status == 200 and body["Response"]["Error"]["Code"] == "AuthFailure" else None

        assert await check_search(cfg, classify=match) == SearchResult("refused", 200, "key_refused")


@pytest.mark.parametrize("provider", ["firecrawl", "fastcrw"])
async def test_explicit_refusal_in_success_envelope_matches_search_rules(monkeypatch, provider):
    async with SearchStandIn() as primary:
        PROVIDERS[provider].point(monkeypatch, primary.base)
        primary.answer = Answer(200, {"success": False, "message": "meter", "error": "out"})
        cfg = settings(provider, primary)

        def match(status, body, message):
            if status == 200 and body.get("error") == "out" and message == "meter":
                return "limit_reached"

        assert await check_search(cfg, classify=match) == SearchResult("server", 200, "limit_reached")


async def test_empty_company_key_never_uses_the_installation_key(monkeypatch):
    async with SearchStandIn() as primary, SearchStandIn() as fallback:
        PROVIDERS["tavily"].point(monkeypatch, primary.base)
        monkeypatch.setenv("TAVILY_API_KEY", "standin-installation")
        primary.answer = Answer(200, PROVIDERS["tavily"].empty("web_search"))
        fallback.answer = Answer(200, PROVIDERS["searxng"].empty("web_search"))
        cfg = settings("tavily", primary, api_key=" ")
        assert (await check_search(cfg)).kind == "misconfigured"
        tool = routed_search_tool(settings("searxng", fallback), cfg)
        assert (await tool.ainvoke(call())).status == "success"
        assert not primary.requests and fallback.requests
