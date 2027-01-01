"""
Web and image search tools powered by Serper (Google Search API).

Serper provides real-time Google Search and Google Images results via a JSON
API. An API key is required. Sign up at https://serper.dev to get one.
"""

import asyncio
import json
import logging
import math
import os
import random
import re
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

import httpx
from langchain.tools import tool

from deerflow.community.provider_credentials import resolve_api_key
from deerflow.community.search_filters import domain_list, matches_domain_scope
from deerflow.community.search_guard import SearchUnavailable, call_remaining, kind_for_status, request_timeout
from deerflow.community.search_max_results import coerce_max_results
from deerflow.community.search_signs import inspect_error
from deerflow.community.search_time_range import SearchTimeRange
from deerflow.community.url_safety import safe_public_result_url as _safe_public_url
from deerflow.community.web_reads import web_read
from deerflow.config import get_app_config

logger = logging.getLogger(__name__)

_SERPER_SEARCH_ENDPOINT = "https://google.serper.dev/search"
_SERPER_IMAGES_ENDPOINT = "https://google.serper.dev/images"
_SERPER_MAX_RESULTS = 10
_SERPER_TBS_BY_TIME_RANGE: dict[SearchTimeRange, str] = {
    "day": "qdr:d",
    "week": "qdr:w",
    "month": "qdr:m",
    "year": "qdr:y",
}


def _get_api_key(tool_name: str, *, extras: Mapping[str, object] | None = None) -> str | None:
    """Resolve a key using captured tool settings, then the environment."""
    if extras is None:
        config = get_app_config().get_tool_config(tool_name)
        extras = config.model_extra if config is not None else {}
    return resolve_api_key(extras.get("api_key")) or resolve_api_key(os.getenv("SERPER_API_KEY"))


def _count_for_request(value: object) -> int:
    """Coerce ``max_results`` via the shared owner, then mirror Serper's clamp.

    ``deerflow.community.search_max_results.coerce_max_results`` owns what
    "invalid" means (booleans, non-integral floats and ``OverflowError`` all
    fall back to the default); the 10-result cap stays here because clamping
    policy is deliberately per-provider.
    """
    return min(
        coerce_max_results(value, provider="Serper", logger=logger),
        _SERPER_MAX_RESULTS,
    )


def _nothing_found(query: str) -> str:
    """The company answered and had nothing: its own answer, not a failure."""
    return json.dumps({"query": query, "total_results": 0, "results": []}, ensure_ascii=False)


def _response_items(data: dict, field: str) -> list[dict]:
    if "error" in data or "message" in data or not data.keys() & {"organic", "images", "searchParameters", "answerBox", "knowledgeGraph"}:
        raise SearchUnavailable("unreadable")
    items = data.get(field)
    # Treat a missing or null field as "no results" (some APIs return
    # ``{"organic": null}`` to signal that) rather than a malformed payload.
    if items is None:
        return []
    if not isinstance(items, list):
        raise SearchUnavailable("unreadable")
    usable = [item for item in items if isinstance(item, dict)]
    if items and not usable:
        # Same containment rule as groundroute/tavily: a populated container
        # holding nothing usable is malformed, not an empty search. Reporting
        # "No results found" tells the agent the query matched nothing.
        raise SearchUnavailable("unreadable")
    return usable


def _clean_query(query: str) -> str:
    """Normalize a raw query into the value actually sent to Serper."""
    query = query.strip()
    if len(query) > 500:
        query = query[:500]
    return query


def _domain_query(query: str, include: list[str], exclude: list[str]) -> str:
    if not include and not exclude:
        return query
    parts = [f"({query})"]
    if include:
        parts.append("(" + " OR ".join(f"site:{domain}" for domain in include) + ")")
    parts.extend(f"-site:{domain}" for domain in exclude)
    scoped = " ".join(parts)
    if len(scoped) > 500:
        raise ValueError("Serper query with domain filters exceeds 500 characters; shorten the query or domain lists")
    return scoped


def _is_url_present(value: object) -> bool:
    """Return ``True`` when *value* is a non-empty URL string.

    Used to distinguish a field that was *absent* (eligible for cross-field
    fallback) from one that was *present but filtered* by the SSRF guard (which
    must stay empty rather than collapse onto its counterpart).
    """
    return isinstance(value, str) and bool(value.strip())


def _retry_options(config) -> dict:
    extra = config.model_extra if config is not None else {}
    return {name: extra[name] for name in ("max_retries", "retry_budget_seconds") if name in extra}


_DAY = r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)"
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
_CLOCK = r"[0-9]{2}:[0-9]{2}:[0-9]{2}"
_HTTP_DATE = re.compile(
    rf"(?:{_DAY}, [0-9]{{2}} {_MONTH} [0-9]{{4}} {_CLOCK} GMT"
    rf"|(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), [0-9]{{2}}-{_MONTH}-[0-9]{{2}} {_CLOCK} GMT"
    rf"|{_DAY} {_MONTH} (?:[0-9]{{2}}| [0-9]) {_CLOCK} [0-9]{{4}})"
)


def _retry_after(response: httpx.Response) -> float | None:
    """Return a server floor, or None for an invalid HTTP Retry-After value."""
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    value = value.strip(" \t")
    if value and value.isascii() and value.isdecimal():
        digits = value.lstrip("0") or "0"
        # Bound integer conversion work. Infinity is a valid, unfit floor, not
        # a parsing failure that could cause an early fallback retry.
        if len(digits) > 309:
            return math.inf
        seconds = int(digits)
        try:
            floor = float(seconds)
        except OverflowError:
            return math.inf
        return math.nextafter(floor, math.inf) if floor < seconds else floor
    if not _HTTP_DATE.fullmatch(value):
        return None
    try:
        date = parsedate_to_datetime(value).replace(tzinfo=UTC)
        now = time.time()
        if "-" in value:
            # RFC 850 two-digit years: choose the most recent matching year
            # no more than 50 years in the future (RFC 9110 section 5.6.7).
            current = datetime.fromtimestamp(now, UTC)
            year = (current.year + 50) // 100 * 100 + date.year % 100
            if (year, date.month, date.day, date.hour, date.minute, date.second) > (current.year + 50, current.month, current.day, current.hour, current.minute, current.second):
                year -= 100
            date = date.replace(year=year)
        return max(0.0, date.timestamp() - now)
    except (ValueError, OverflowError):
        return None


async def _serper_post(
    endpoint: str,
    api_key: str,
    query: str,
    max_results: int,
    *,
    time_range: SearchTimeRange | None = None,
    base_url: object | None = None,
    max_retries: int = 0,
    retry_budget_seconds: float = 30,
) -> dict:
    """Send a POST request to a Serper endpoint and return its JSON object.

    Retries share a scheduling deadline. The whole call, retries included, also
    runs under the search guard's limit, which cancels it and so closes its
    connection; ``retry_budget_seconds`` can only shorten that.

    ``query`` is expected to already be normalized via :func:`_clean_query`.
    A non-blank string ``base_url`` overrides ``SERPER_BASE_URL``; other raw
    tool-config values fall back to the environment and then the default endpoint.
    Overrides must be absolute HTTP(S) URLs with a host and no query or fragment.
    The API key is sent only via ``X-API-KEY`` to the resolved endpoint.

    Raises :class:`SearchUnavailable` when Serper refuses, fails, does not
    answer or answers what is not a JSON object; nothing it wrote is kept.
    """
    headers = {
        "X-API-KEY": api_key,
        "Content-Type": "application/json",
    }
    payload = {"q": query, "num": max_results}
    if time_range is not None:
        payload["tbs"] = _SERPER_TBS_BY_TIME_RANGE[time_range]

    if isinstance(max_retries, bool) or not isinstance(max_retries, int) or not 0 <= max_retries <= 3:
        raise SearchUnavailable("misconfigured", "max_retries")
    if isinstance(retry_budget_seconds, bool) or not isinstance(retry_budget_seconds, (int, float)) or not 0 < retry_budget_seconds <= 300 or not math.isfinite(retry_budget_seconds):
        raise SearchUnavailable("misconfigured", "retry_budget_seconds")
    try:
        deadline = time.monotonic() + retry_budget_seconds
        # Resolve once before transport setup so retries can reuse this endpoint.
        if not isinstance(base_url, str) or not base_url.strip():
            base_url = os.getenv("SERPER_BASE_URL") or ""
        base_url = base_url.strip()
        if base_url:
            try:
                parsed_base = urlparse(base_url)
                valid_base = parsed_base.scheme in {"http", "https"} and bool(parsed_base.netloc and parsed_base.hostname) and "?" not in base_url and "#" not in base_url
                # Accessing port also rejects invalid and out-of-range ports.
                parsed_base.port
            except ValueError:
                valid_base = False
            if not valid_base:
                raise SearchUnavailable("misconfigured", "base_url")
            endpoint = base_url.rstrip("/") + "/" + endpoint.rsplit("/", 1)[-1]
            parsed_endpoint = urlparse(endpoint)
            logger.debug(
                "Serper endpoint from base_url/SERPER_BASE_URL: %s://%s%s",
                parsed_endpoint.scheme,
                parsed_endpoint.netloc.rsplit("@", 1)[-1],
                parsed_endpoint.path,
            )
        # The client's TLS setup reads certificate files: build it off the loop.
        async with await asyncio.to_thread(httpx.AsyncClient, timeout=request_timeout()) as client:
            for attempt in range(max_retries + 1):
                try:
                    response = await client.post(endpoint, headers=headers, json=payload)
                    response.raise_for_status()
                    break
                except (httpx.ConnectError, httpx.ConnectTimeout, httpx.HTTPStatusError) as exc:
                    if attempt >= max_retries:
                        raise
                    hint = None
                    if isinstance(exc, httpx.HTTPStatusError):
                        status = exc.response.status_code
                        if status in (429, 503):
                            hint = _retry_after(exc.response)
                        if status not in (502, 503, 504) and not (status == 429 and hint is not None):
                            raise
                    # Equal jitter retains exponential pacing even for Retry-After: 0.
                    backoff = min(0.5 * 2**attempt, 2.0)
                    delay = max(random.uniform(backoff / 2, backoff), hint or 0.0)
                    remaining = call_remaining()
                    if delay >= deadline - time.monotonic() or (remaining is not None and delay >= remaining):
                        raise
                    await asyncio.sleep(delay)
                    if time.monotonic() >= deadline:
                        raise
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
    """Search the web for information using Google Search via Serper.

    Args:
        query: Search keywords describing what you want to find. Be specific for better results.
        max_results: Maximum number of search results to return. Default is 5, capped at 10.
        time_range: Optional relative publication/update window. Use only when the request requires recent results.
    """
    # Config resolution stats and hashes files: read it off the event loop.
    config = await asyncio.to_thread(_read_config, "web_search")
    if config is not None and "max_results" in config.model_extra:
        max_results = config.model_extra.get("max_results", max_results)
    max_results = _count_for_request(max_results)
    query = _clean_query(query)

    extra = config.model_extra if config is not None else {}
    try:
        include = domain_list(extra, "include_domains")
        exclude = domain_list(extra, "exclude_domains")
    except ValueError:
        raise SearchUnavailable("misconfigured", "include_domains/exclude_domains") from None
    try:
        search_query = _domain_query(query, include, exclude)
    except ValueError:
        # Only the configured filters bring a question near Serper's limit.
        raise SearchUnavailable("misconfigured", "domain_filters_length") from None

    api_key = _get_api_key("web_search", extras=extra)
    if not api_key:
        raise SearchUnavailable("misconfigured", "api_key")

    base_url = extra.get("base_url")
    web_read("web_search")
    data = await _serper_post(_SERPER_SEARCH_ENDPOINT, api_key, search_query, max_results, time_range=time_range, base_url=base_url, **_retry_options(config))
    organic = _response_items(data, "organic")
    if not organic and not (include or exclude):
        return _nothing_found(query)

    if include or exclude:
        organic = [result for result in organic if matches_domain_scope(result.get("link"), include, exclude)]

    # Search result links go through _safe_public_url like image URLs, so a
    # loopback or metadata-service address never reaches the model as a
    # citation, even though this tool does not fetch it (#7036).
    normalized_results = [
        {
            "title": r.get("title", ""),
            "url": _safe_public_url(r.get("link")),
            "content": r.get("snippet", ""),
        }
        for r in organic[:max_results]
    ]

    output = {
        "query": query,
        "total_results": len(normalized_results),
        "results": normalized_results,
    }
    return json.dumps(output, indent=2, ensure_ascii=False)


@tool("image_search", parse_docstring=True)
async def image_search_tool(query: str, max_results: int = 5) -> str:
    """Search for images online using Google Images via Serper. Use this tool BEFORE image generation to find reference images for characters, portraits, objects, scenes, or any content requiring visual accuracy.

    The returned image URLs can be used as reference images in image generation to significantly improve quality.

    Args:
        query: Search keywords describing the images you want to find. Be specific for better results (e.g., "Japanese woman street photography 1990s" instead of just "woman").
        max_results: Maximum number of images to return. Default is 5, capped at 10.
    """
    config = await asyncio.to_thread(_read_config, "image_search")
    if config is not None and "max_results" in config.model_extra:
        max_results = config.model_extra.get("max_results", max_results)
    max_results = _count_for_request(max_results)
    query = _clean_query(query)

    extra = config.model_extra if config is not None else {}
    api_key = _get_api_key("image_search", extras=extra)
    if not api_key:
        raise SearchUnavailable("misconfigured", "api_key")

    base_url = extra.get("base_url")
    web_read("image_search")
    data = await _serper_post(_SERPER_IMAGES_ENDPOINT, api_key, query, max_results, base_url=base_url, **_retry_options(config))
    images = _response_items(data, "images")
    if not images:
        return _nothing_found(query)

    normalized_results = []
    for r in images:
        raw_image = r.get("imageUrl")
        raw_thumb = r.get("thumbnailUrl")
        # Evaluate the (non-trivial) SSRF guard once per field instead of twice.
        safe_image = _safe_public_url(raw_image)
        safe_thumb = _safe_public_url(raw_thumb)
        # Cross-fall back only when the other field was *absent*. A field that
        # was present but failed the SSRF filter is left empty rather than
        # collapsed onto its counterpart, so a dropped high-res URL never
        # silently masquerades as the preview (and vice versa), preserving the
        # high-res/preview contract callers rely on.
        image_url = safe_image or (safe_thumb if not _is_url_present(raw_image) else "")
        thumbnail_url = safe_thumb or (safe_image if not _is_url_present(raw_thumb) else "")
        if not image_url and not thumbnail_url:
            continue
        normalized_results.append(
            {
                "title": r.get("title", ""),
                "image_url": image_url,
                "thumbnail_url": thumbnail_url,
                "source_url": _safe_public_url(r.get("link")),
            }
        )
        if len(normalized_results) >= max_results:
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
