import asyncio
import json
import logging
import weakref
from typing import Any

import httpx
from langchain.tools import tool

from deerflow.community.search_guard import IMAGE_SEARCH_UNAVAILABLE_MESSAGE, SEARCH_UNAVAILABLE_MESSAGE, SearchUnavailable, kind_for_status, waiting_for_slot
from deerflow.community.search_time_range import SearchTimeRange
from deerflow.community.url_safety import safe_public_result_url
from deerflow.community.web_reads import web_read
from deerflow.config import get_app_config

from .searxng_client import SearxngClient, SearxngResponseError

logger = logging.getLogger(__name__)

#: How the search guard names this search in its log line; the guide names that line.
SEARCH_LABEL = "SearXNG"

__all__ = ["IMAGE_SEARCH_UNAVAILABLE_MESSAGE", "SEARCH_UNAVAILABLE_MESSAGE", "SOME_SOURCES_SILENT_NOTE", "image_search_tool", "web_search_tool"]

# No result, and some of the instance's sources did not answer: not a failure,
# but not proof that nothing exists either.
SOME_SOURCES_SILENT_NOTE = "Some of the search's sources did not answer, so finding nothing here does not show that nothing exists. Say that the search was incomplete if it matters to the answer."

# A result page is text somebody else wrote. These bound what of it reaches
# the model: only web addresses, and no field long enough to carry a page.
MAX_TITLE_CHARS = 256
MAX_URL_CHARS = 2048
MAX_SNIPPET_CHARS = 2048

# How many searches one Gateway process has in flight at once. A research
# fan-out that asks dozens of questions in a minute is what gets a tenant's
# address gated by the engines; the bound keeps the burst to what the
# instance and the engines were measured under.
CONCURRENT_SEARCHES = 4
_slots_by_loop: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = weakref.WeakKeyDictionary()


def _search_slots() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    slots = _slots_by_loop.get(loop)
    if slots is None:
        slots = asyncio.Semaphore(CONCURRENT_SEARCHES)
        _slots_by_loop[loop] = slots
    return slots


def _get_tool_config(tool_name: str) -> dict | None:
    """Get tool config extras safely, returning None if not configured."""
    config = get_app_config().get_tool_config(tool_name)
    if config is None:
        return None
    extras = config.model_extra
    return extras if extras is not None else {}


_UNSET = object()


def _get_searxng_client(tool_name: str = "web_search", cfg: dict | None = _UNSET) -> SearxngClient:
    """Build a SearXNG client, from ``cfg`` when the caller already read it."""
    if cfg is _UNSET:
        cfg = _get_tool_config(tool_name)
    base_url = "http://localhost:8088"
    if cfg is not None:
        base_url = cfg.get("base_url", base_url)
    return SearxngClient(base_url=base_url)


def _configured_max_results(tool_name: str, default: int = 5, cfg: dict | None = _UNSET) -> int:
    if cfg is _UNSET:
        cfg = _get_tool_config(tool_name)
    if cfg is None:
        return default
    raw = cfg.get("max_results", default)
    if isinstance(raw, int):
        return raw
    try:
        return int(raw)
    except (TypeError, ValueError, OverflowError):
        logger.warning("Invalid SearXNG max_results=%r; using default %s", raw, default)
        return default


def normalize_results(results: list[dict[str, Any]], max_results: int) -> list[dict[str, str]]:
    """Keep web results only, each field bounded, at most *max_results* of them."""

    normalized: list[dict[str, str]] = []
    for result in results:
        # Results are untrusted: an intranet or metadata URL would otherwise
        # reach the model and the user's browser as a clickable link.
        url = safe_public_result_url(result.get("url"))
        if not url:
            continue
        normalized.append(
            {
                "title": str(result.get("title") or "")[:MAX_TITLE_CHARS],
                "url": url[:MAX_URL_CHARS],
                "snippet": str(result.get("content") or "")[:MAX_SNIPPET_CHARS],
            }
        )
        if len(normalized) >= max_results:
            break
    return normalized


async def _search(client: SearxngClient, query: str, category: str, *, max_results: int, time_range: SearchTimeRange | None = None) -> tuple[list[dict[str, Any]], bool]:
    """Search one category; return its rows and whether some of its sources did not answer.

    Raises :class:`SearchUnavailable` when the instance fails, answers what is
    no search reply, or returns nothing because none of the category's sources
    answered -- the same line in the log as an instance that is down, with each
    source and its reason. Results are results whatever sources did not answer.
    """
    categories = None if category == "general" else [category]
    try:
        # The wait for one of this process's places counts against the call's
        # limit: a search ends within it however many are asked at once.
        waiting_for_slot.set(True)
        async with _search_slots():
            waiting_for_slot.set(False)
            rows, silent = await client.search_with_status(query, max_results=max_results, categories=categories, time_range=time_range)
    except httpx.HTTPStatusError as e:
        raise SearchUnavailable(kind_for_status(e.response.status_code), e.response.status_code) from None
    except SearxngResponseError:
        raise SearchUnavailable("unreadable") from None
    except httpx.RequestError:
        raise SearchUnavailable("no_answer") from None
    if rows and silent:
        return rows, True
    if rows or not silent:
        return rows, False
    asked = await client.engines(category, time_range=time_range)
    # Unknown (None) or empty: no proof that every source was asked and silent.
    if asked and asked <= {name for name, _ in silent}:
        raise SearchUnavailable("no_answer", sources=silent)
    return rows, True


@tool("web_search", parse_docstring=True)
async def web_search_tool(query: str, time_range: SearchTimeRange | None = None) -> str:
    """Search the web using SearXNG.

    Args:
        query: The query to search for.
        time_range: Optional relative publication/update window. Use only when the request requires recent results.
    """
    # Configuration errors are ours and raise; only the service's failure
    # becomes the sentence below. Config resolution stats and hashes the config
    # files, so read it once off the event loop and build everything from it.
    cfg = await asyncio.to_thread(_get_tool_config, "web_search")
    max_results = _configured_max_results("web_search", cfg=cfg)
    client = _get_searxng_client("web_search", cfg)
    search_kwargs: dict[str, object] = {"max_results": max_results}
    if time_range is not None:
        search_kwargs["time_range"] = time_range

    web_read("web_search")
    results, partial = await _search(client, query, "general", **search_kwargs)
    normalized = normalize_results(results, max_results)
    if partial and not normalized:
        return json.dumps({"results": [], "note": SOME_SOURCES_SILENT_NOTE}, ensure_ascii=False)
    return json.dumps(normalized, indent=2, ensure_ascii=False)


def normalize_image_results(results: list[dict[str, Any]], max_results: int) -> list[dict[str, str]]:
    """Keep results carrying a usable image address, each field bounded."""

    normalized: list[dict[str, str]] = []
    for result in results:
        image_url = safe_public_result_url(result.get("img_src"))
        if not image_url:
            # A result with no direct image address is no use to a caller
            # that is about to hand one to an image generator.
            continue
        thumbnail = safe_public_result_url(result.get("thumbnail_src") or result.get("thumbnail"))
        normalized.append(
            {
                "title": str(result.get("title") or "")[:MAX_TITLE_CHARS],
                "image_url": image_url[:MAX_URL_CHARS],
                "thumbnail_url": thumbnail[:MAX_URL_CHARS],
                "source_url": safe_public_result_url(result.get("url"))[:MAX_URL_CHARS],
            }
        )
        if len(normalized) >= max_results:
            break
    return normalized


@tool("image_search", parse_docstring=True)
async def image_search_tool(query: str, max_results: int | None = None) -> str:
    """Search for images online. Use this tool BEFORE image generation to find reference images for characters, portraits, objects, scenes, or any content requiring visual accuracy.

    **When to use:**
    - Before generating character/portrait images: search for similar poses, expressions, styles
    - Before generating specific objects/products: search for accurate visual references
    - Before generating scenes/locations: search for architectural or environmental references
    - Before generating fashion/clothing: search for style and detail references

    The returned image URLs can be used as reference images in image generation to significantly improve quality.

    Args:
        query: Search keywords describing the images you want to find. Be specific for better results (e.g., "Japanese woman street photography 1990s" instead of just "woman").
        max_results: Maximum number of images to return. Defaults to the deployment's configured limit.
    """
    cfg = await asyncio.to_thread(_get_tool_config, "image_search")
    configured = _configured_max_results("image_search", cfg=cfg)
    limit = configured if max_results is None else max(1, min(int(max_results), configured))
    client = _get_searxng_client("image_search", cfg)

    web_read("image_search")
    results, partial = await _search(client, query, "images", max_results=limit)
    normalized = normalize_image_results(results, limit)
    if not normalized:
        # Distinct from a failure: the service answered and had nothing
        # usable, which a different query might fix.
        note = SOME_SOURCES_SILENT_NOTE if partial else "No images with a usable address were found for this query."
        return json.dumps({"results": [], "note": note}, ensure_ascii=False)

    return json.dumps(
        {
            "results": normalized,
            "usage_hint": "Use the 'image_url' values as reference images in image generation. Download them first if needed.",
        },
        indent=2,
        ensure_ascii=False,
    )
