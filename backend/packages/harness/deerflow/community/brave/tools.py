"""
Web and image search tools powered by the Brave Search API.

Brave Search provides web and image results from an independent search index
via a REST API. An API key is required. Sign up at
https://brave.com/search/api/ to get one.

Unlike the DuckDuckGo ``backend: brave`` option (which scrapes results via the
DDGS aggregator), this provider calls the official Brave Search API directly,
giving structured results, authenticated quota, and a documented SLA.
"""

import asyncio
import json
import logging
import os
from collections.abc import Mapping

import httpx
from langchain.tools import tool

from deerflow.community.provider_credentials import resolve_api_key
from deerflow.community.search_guard import SearchUnavailable, kind_for_status, request_timeout
from deerflow.community.search_signs import inspect_error
from deerflow.community.search_time_range import BRAVE_FRESHNESS_BY_TIME_RANGE, SearchTimeRange
from deerflow.community.url_safety import safe_public_result_url as _safe_public_url
from deerflow.community.web_reads import web_read
from deerflow.config import get_app_config

logger = logging.getLogger(__name__)

_BRAVE_WEB_ENDPOINT = "https://api.search.brave.com/res/v1/web/search"
_BRAVE_IMAGES_ENDPOINT = "https://api.search.brave.com/res/v1/images/search"
_DEFAULT_MAX_RESULTS = 5
# Brave Search API caps the `count` parameter at 20 results per request.
_BRAVE_WEB_MAX_COUNT = 20
# Brave Image Search supports larger batches than web search.
_BRAVE_IMAGE_MAX_COUNT = 200


def _get_api_key(tool_name: str = "web_search", *, extras: Mapping[str, object] | None = None) -> str | None:
    """Resolve a key using captured tool settings, then the environment."""
    if extras is None:
        config = get_app_config().get_tool_config(tool_name)
        extras = (config.model_extra or {}) if config is not None else {}
    return resolve_api_key(extras.get("api_key")) or resolve_api_key(os.getenv("BRAVE_SEARCH_API_KEY"))


def _coerce_max_results(
    value: object,
    *,
    default: int = _DEFAULT_MAX_RESULTS,
    max_allowed: int = _BRAVE_WEB_MAX_COUNT,
) -> int:
    try:
        coerced = int(value)
    except (TypeError, ValueError, OverflowError):
        logger.warning(
            "Invalid Brave Search max_results=%r; using default %s",
            value,
            default,
        )
        coerced = default

    return max(1, min(coerced, max_allowed))


def _clean_query(query: str, *, max_length: int = 400) -> str:
    query = query.strip()
    if len(query) > max_length:
        query = query[:max_length]
    return query


def _nothing_found(query: str) -> str:
    """The company answered and had nothing: its own answer, not a failure."""
    return json.dumps({"query": query, "total_results": 0, "results": []}, ensure_ascii=False)


def _is_url_present(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


async def _brave_get(endpoint: str, api_key: str, params: dict[str, object]) -> dict:
    """Send a GET request to a Brave endpoint and return its JSON object.

    The question travels in the URL's query string, so nothing here may name
    the URL, and no exception text may travel on: every failure is a
    :class:`SearchUnavailable` that carries a kind and a status only. The whole
    call runs under the search guard's limit, which cancels it and so closes
    its connection.

    Raises :class:`SearchUnavailable` when Brave refuses, fails, does not
    answer or answers what is not a JSON object.
    """
    headers = {
        "X-Subscription-Token": api_key,
        "Accept": "application/json",
    }
    try:
        # The client's TLS setup reads certificate files: build it off the loop.
        async with await asyncio.to_thread(httpx.AsyncClient, timeout=request_timeout()) as client:
            response = await client.get(endpoint, headers=headers, params=params)
        response.raise_for_status()
        data = response.json()
    except httpx.HTTPStatusError as e:
        inspect_error(e.response)
        raise SearchUnavailable(kind_for_status(e.response.status_code), e.response.status_code) from None
    except httpx.RequestError:
        raise SearchUnavailable("no_answer") from None
    except ValueError:
        raise SearchUnavailable("unreadable") from None
    if not isinstance(data, dict):
        raise SearchUnavailable("unreadable")
    return data


def _read_config(tool_name: str):
    return get_app_config().get_tool_config(tool_name)


@tool("web_search", parse_docstring=True)
async def web_search_tool(query: str, max_results: int = 5, time_range: SearchTimeRange | None = None) -> str:
    """Search the web for information using Brave Search.

    Args:
        query: Search keywords describing what you want to find. Be specific for better results.
        max_results: Maximum number of search results to return. Default is 5.
        time_range: Optional relative publication/update window. Use only when the request requires recent results.
    """
    # Config resolution stats and hashes files: read it off the event loop.
    config = await asyncio.to_thread(_read_config, "web_search")
    extra = (config.model_extra or {}) if config is not None else {}
    if "max_results" in extra:
        max_results = extra["max_results"]

    count = _coerce_max_results(max_results, max_allowed=_BRAVE_WEB_MAX_COUNT)
    query = _clean_query(query)

    api_key = _get_api_key("web_search", extras=extra)
    if not api_key:
        raise SearchUnavailable("misconfigured", "api_key")

    params = {"q": query, "count": count, "text_decorations": False}
    if time_range is not None:
        params["freshness"] = BRAVE_FRESHNESS_BY_TIME_RANGE[time_range]

    web_read("web_search")
    data = await _brave_get(_BRAVE_WEB_ENDPOINT, api_key, params)

    if "error" in data or "message" in data or not data.keys() & {"web", "query", "mixed"}:
        raise SearchUnavailable("unreadable")
    web = data.get("web")
    if web is None:
        web = {}
    if not isinstance(web, dict):
        raise SearchUnavailable("unreadable")
    web_results = web.get("results")
    if web_results is None:
        web_results = []
    if not isinstance(web_results, list):
        raise SearchUnavailable("unreadable")
    if not web_results:
        return _nothing_found(query)

    normalized_results = [
        {
            "title": r.get("title", ""),
            "url": _safe_public_url(r.get("url")),
            "content": r.get("description", ""),
        }
        for r in web_results
        if isinstance(r, dict)
    ]
    if not normalized_results:
        # A populated list holding no objects is malformed, not an empty search.
        raise SearchUnavailable("unreadable")

    output = {
        "query": query,
        "total_results": len(normalized_results),
        "results": normalized_results,
    }
    return json.dumps(output, indent=2, ensure_ascii=False)


@tool("image_search", parse_docstring=True)
async def image_search_tool(query: str, max_results: int = 5) -> str:
    """Search for images online using Brave Image Search. Use this tool BEFORE image generation to find reference images for characters, portraits, objects, scenes, or any content requiring visual accuracy.

    The returned image URLs can be used as reference images in image generation to significantly improve quality.

    Args:
        query: Search keywords describing the images you want to find. Be specific for better results.
        max_results: Maximum number of images to return. Default is 5, capped at 200.
    """
    # Config resolution stats and hashes files: read it off the event loop.
    config = await asyncio.to_thread(_read_config, "image_search")
    extra = (config.model_extra or {}) if config is not None else {}
    if "max_results" in extra:
        max_results = extra["max_results"]
    count = _coerce_max_results(max_results, max_allowed=_BRAVE_IMAGE_MAX_COUNT)
    query = _clean_query(query)

    api_key = _get_api_key("image_search", extras=extra)
    if not api_key:
        raise SearchUnavailable("misconfigured", "api_key")

    params: dict[str, object] = {"q": query, "count": count}
    for key in ("country", "search_lang", "safesearch", "spellcheck"):
        if key in extra:
            params[key] = extra[key]

    web_read("image_search")
    data = await _brave_get(_BRAVE_IMAGES_ENDPOINT, api_key, params)

    if "error" in data or "message" in data or not data.keys() & {"results", "query"}:
        raise SearchUnavailable("unreadable")
    images = data.get("results")
    if images is None:
        images = []
    if not isinstance(images, list):
        raise SearchUnavailable("unreadable")
    if not images:
        return _nothing_found(query)
    if not any(isinstance(item, dict) for item in images):
        # A populated list holding no objects is malformed, not an empty search.
        raise SearchUnavailable("unreadable")

    normalized_results = []
    for item in images:
        if not isinstance(item, dict):
            continue
        thumbnail = item.get("thumbnail") if isinstance(item.get("thumbnail"), dict) else {}
        properties = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        raw_image = properties.get("url")
        raw_thumb = thumbnail.get("src")
        raw_source = item.get("url")

        safe_image = _safe_public_url(raw_image)
        safe_thumb = _safe_public_url(raw_thumb)
        safe_source = _safe_public_url(raw_source)

        # Surface a URL and remember which dict it came from, so the reported
        # width/height describe the URL we actually return rather than a
        # dropped one.
        if safe_image:
            image_url, image_dims = safe_image, properties
        elif not _is_url_present(raw_image):
            image_url, image_dims = safe_thumb, thumbnail
        else:
            image_url, image_dims = "", {}

        if safe_thumb:
            thumbnail_url, thumb_dims = safe_thumb, thumbnail
        elif not _is_url_present(raw_thumb):
            thumbnail_url, thumb_dims = safe_image, properties
        else:
            thumbnail_url, thumb_dims = "", {}

        if not image_url and not thumbnail_url:
            continue

        dims = image_dims if image_url else thumb_dims

        normalized_results.append(
            {
                "title": item.get("title", ""),
                "image_url": image_url,
                "thumbnail_url": thumbnail_url,
                "source_url": safe_source,
                "source": item.get("source", ""),
                "width": dims.get("width"),
                "height": dims.get("height"),
            }
        )
        if len(normalized_results) >= count:
            break

    if not normalized_results:
        return _nothing_found(query)

    output = {
        "query": query,
        "total_results": len(normalized_results),
        "results": normalized_results,
        "usage_hint": "Use the 'image_url' values as reference images in image generation. Download them first if needed.",
    }
    return json.dumps(output, indent=2, ensure_ascii=False)
