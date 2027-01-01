"""GroundRoute community web search + fetch tools.

GroundRoute (https://groundroute.ai) is a meta search layer: one API in front of
six search engines (Serper, Brave, Exa, Tavily, Firecrawl, Perplexity). It routes
each query to the cheapest engine that clears a quality bar and caches repeats, so
high-volume research runs keep working when one engine is down and pay no more than
going to a single engine direct. Pricing is gain-share: the caller keeps about half
of any cache savings.

This module is self-contained (httpx only, no GroundRoute SDK). The /v1/search
request and response mapping mirrors the GroundRoute MCP server and the verified
Langflow component:
  results[] = {url, title, snippet, content, source_engine, published_at}

`web_search` returns a normalized JSON list of {title, url, snippet, source_engine}.
`web_fetch` reads one URL via GroundRoute mode=page and returns its extracted text.
"""

import asyncio
import json
import logging
import os

import httpx
from langchain.tools import tool

from deerflow.community.provider_credentials import resolve_api_key
from deerflow.community.search_guard import SearchUnavailable, kind_for_status, request_timeout
from deerflow.community.search_signs import inspect_error
from deerflow.community.url_safety import safe_public_result_url, validate_hosted_fetch_url
from deerflow.community.web_fetch_outcome import FetchRefusal, describe_refusal
from deerflow.community.web_reads import web_read
from deerflow.config import get_app_config

logger = logging.getLogger(__name__)

_GROUNDROUTE_ENDPOINT = "https://api.groundroute.ai/v1/search"
_DEFAULT_MAX_RESULTS = 5
# GroundRoute clamps max_results to 1-50 server-side; clamp here too to mirror it.
_MAX_RESULTS_CAP = 50
_TIMEOUT_S = 30.0
_FETCH_SNIPPET_LIMIT = 4096


def _resolve_tool_settings(tool_name: str) -> tuple[str | None, object]:
    """Resolve the API key and the configured `max_results` in one config read.

    Config resolution stats the config file, so callers must run this off the
    agent event loop. Reading the key and the result count from a single
    resolution keeps the tool from touching the config file twice per call.

    `tool_name` is the config section to read (web_search vs web_fetch) so a
    flow that runs GroundRoute for fetch but a different engine for search
    still reads the right key.
    """
    tool_config = get_app_config().get_tool_config(tool_name)
    max_results = None
    api_key = None
    if tool_config is not None:
        extra = tool_config.model_extra or {}
        max_results = extra.get("max_results")
        api_key = resolve_api_key(extra.get("api_key"))
    if api_key is None:
        api_key = resolve_api_key(os.getenv("GROUNDROUTE_API_KEY"))
    return api_key, max_results


def _coerce_max_results(value: object, *, default: int = _DEFAULT_MAX_RESULTS) -> int:
    try:
        coerced = int(value)
    except (TypeError, ValueError, OverflowError):
        logger.warning("Invalid GroundRoute max_results=%r; using default %s", value, default)
        coerced = default
    return max(1, min(coerced, _MAX_RESULTS_CAP))


def _nothing_found() -> str:
    """The company answered and had nothing: its own answer, an empty list, not a failure."""
    return json.dumps([])


def _response_results(data: object) -> list[dict]:
    """Return the result objects of a GroundRoute response.

    Omitted rows require a request identifier. A non-list container, or a
    non-empty list holding no objects, is malformed and raises
    :class:`SearchUnavailable`, which would otherwise tell the agent the query
    legitimately matched nothing.
    """
    if not isinstance(data, dict):
        raise SearchUnavailable("unreadable")
    if "error" in data or "message" in data or not data.keys() & {"results", "request_id"}:
        raise SearchUnavailable("unreadable")
    results = data.get("results")
    if results is None:
        return []
    if not isinstance(results, list):
        raise SearchUnavailable("unreadable")
    usable = [item for item in results if isinstance(item, dict)]
    if results and not usable:
        raise SearchUnavailable("unreadable")
    return usable


async def _post_search(api_key: str, body: dict) -> dict:
    """POST to GroundRoute and return its JSON reply.

    The call runs under the search guard's limit, which cancels it and so closes
    its connection. Every failure is a :class:`SearchUnavailable` carrying a kind
    and a status only: nothing GroundRoute wrote, and no exception text.
    """
    try:
        # The client's TLS setup reads certificate files: build it off the loop.
        async with await asyncio.to_thread(httpx.AsyncClient, timeout=request_timeout(_TIMEOUT_S)) as client:
            response = await client.post(
                _GROUNDROUTE_ENDPOINT,
                json=body,
                headers={"Authorization": f"Bearer {api_key}"},
            )
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as e:
        inspect_error(e.response)
        raise SearchUnavailable(kind_for_status(e.response.status_code), e.response.status_code) from None
    except httpx.RequestError:
        raise SearchUnavailable("no_answer") from None
    except ValueError:
        raise SearchUnavailable("unreadable") from None


@tool("web_search", parse_docstring=True)
async def web_search_tool(query: str, max_results: int | None = None) -> str:
    """Search the web for information using GroundRoute.

    GroundRoute routes the query across six search engines and returns the result
    set from the engine it selected, with failover if one engine is unavailable.

    Args:
        query: Search keywords describing what you want to find. Be specific for better results.
        max_results: Maximum number of search results to return. If omitted, uses the configured value (default 5). Clamped to 1-50.
    """
    # Config resolution can read files; keep it off the event loop.
    api_key, configured_max_results = await asyncio.to_thread(_resolve_tool_settings, "web_search")
    # Honor the caller-supplied max_results; fall back to config only when omitted.
    if max_results is None:
        max_results = configured_max_results
    count = _DEFAULT_MAX_RESULTS if max_results is None else _coerce_max_results(max_results)

    if not api_key:
        raise SearchUnavailable("misconfigured", "api_key")

    web_read("web_search")
    data = await _post_search(api_key, {"query": query, "max_results": count})

    results = _response_results(data)
    if not results:
        return _nothing_found()

    normalized_results = [
        {
            "title": r.get("title", ""),
            "url": safe_public_result_url(r.get("url")),
            "snippet": r.get("snippet", ""),
            "source_engine": r.get("source_engine", ""),
        }
        for r in results
    ]
    return json.dumps(normalized_results, indent=2, ensure_ascii=False)


@tool("web_fetch", parse_docstring=True)
async def web_fetch_tool(url: str) -> str:
    """Fetch the contents of a web page at a given URL via GroundRoute.
    Only fetch EXACT URLs that have been provided directly by the user or have been returned in results from the web_search and web_fetch tools.
    This tool can NOT access content that requires authentication, such as private Google Docs or pages behind login walls.
    Do NOT add www. to URLs that do NOT have them.
    URLs must include the schema: https://example.com is a valid URL while example.com is an invalid URL.

    Args:
        url: The URL to fetch the contents of.
    """
    target_error = validate_hosted_fetch_url(url)
    if target_error:
        return target_error
    api_key, _ = await asyncio.to_thread(_resolve_tool_settings, "web_fetch")
    if not api_key:
        raise SearchUnavailable("misconfigured", "api_key")

    web_read("web_fetch")
    data = await _post_search(api_key, {"query": url, "mode": "page", "max_results": 1})

    results = _response_results(data)
    result = results[0] if results else {}
    content = result.get("content") or result.get("snippet") or ""
    content = content if isinstance(content, str) else str(content)
    if not content.strip():
        # GroundRoute answered and had no text for this page: the page's failure, in fixed words.
        return describe_refusal(url, FetchRefusal(scope="origin", error_type="no_results", reason="the page could not be read"))
    title = result.get("title") or ""
    return f"# {title}\n\n{content[:_FETCH_SNIPPET_LIMIT]}"
