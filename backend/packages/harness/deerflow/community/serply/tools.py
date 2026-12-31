"""
Web search tool powered by the Serply API.

Serply returns live Google results as JSON. One API key covers the regular
web SERP plus the Google News and Google Scholar verticals, so a research run
can be pointed at recent coverage or at papers by switching ``vertical`` in
config.yaml. An API key is required. Sign up at https://serply.io and see
https://serply.io/docs for the endpoint reference.
"""

import asyncio
import html
import json
import logging
import os
import re
from collections.abc import Mapping

import httpx
from langchain.tools import tool

from deerflow.community.provider_credentials import resolve_api_key
from deerflow.community.search_guard import SearchUnavailable, kind_for_status, request_timeout
from deerflow.community.search_max_results import coerce_max_results
from deerflow.community.search_signs import inspect_error
from deerflow.community.url_safety import safe_public_result_url
from deerflow.community.web_reads import web_read
from deerflow.config import get_app_config

logger = logging.getLogger(__name__)

_SERPLY_BASE_URL = "https://api.serply.io/v1"
_DEFAULT_MAX_RESULTS = 5
# Serply accepts ``num`` values from 1 to 100 per request.
_SERPLY_MAX_RESULTS = 100
_DEFAULT_VERTICAL = "search"
# vertical -> (URL path segment, response key that holds the result rows)
_VERTICALS: dict[str, tuple[str, str]] = {
    "search": ("search", "results"),
    "news": ("news", "entries"),
    "scholar": ("scholar", "articles"),
}
# Optional request parameters that are passed through from config.yaml as-is.
_PASSTHROUGH_PARAMS = ("gl", "hl")
_TAG_RE = re.compile(r"<[^>]+>")


def _get_api_key(tool_name: str = "web_search", *, extras: Mapping[str, object] | None = None) -> str | None:
    """Resolve a key using captured tool settings, then the environment."""
    if extras is None:
        config = get_app_config().get_tool_config(tool_name)
        extras = (config.model_extra or {}) if config is not None else {}
    return resolve_api_key(extras.get("api_key")) or resolve_api_key(os.getenv("SERPLY_API_KEY"))


def _count_for_request(value: object) -> int:
    """Coerce ``max_results`` via the shared owner, then mirror Serply's clamp.

    ``deerflow.community.search_max_results.coerce_max_results`` owns what
    "invalid" means (booleans, non-integral floats and ``OverflowError`` all
    fall back to the default); the 1-100 cap stays here because clamping
    policy is deliberately per-provider.
    """
    return min(
        coerce_max_results(value, provider="Serply", logger=logger, default=_DEFAULT_MAX_RESULTS),
        _SERPLY_MAX_RESULTS,
    )


def _coerce_vertical(value: object) -> str:
    if value is None:
        return _DEFAULT_VERTICAL
    if isinstance(value, str) and value.strip().lower() in _VERTICALS:
        return value.strip().lower()
    logger.warning("Invalid Serply vertical=%r; using %r (one of %s)", value, _DEFAULT_VERTICAL, sorted(_VERTICALS))
    return _DEFAULT_VERTICAL


def _clean_query(query: str, *, max_length: int = 500) -> str:
    query = query.strip()
    if len(query) > max_length:
        query = query[:max_length]
    return query


def _clean_text(value: object) -> str:
    """Flatten a Serply text field to plain text (news summaries arrive as HTML)."""
    if not isinstance(value, str):
        return ""
    return html.unescape(_TAG_RE.sub("", value)).strip()


def _nothing_found(query: str) -> str:
    """The company answered and had nothing: its own answer, not a failure."""
    return json.dumps({"query": query, "total_results": 0, "results": []}, ensure_ascii=False)


def _response_rows(data: dict, rows_key: str) -> list[dict]:
    """Return the object rows of a Serply vertical container.

    Omitted rows require metadata from the search. A container that is not a
    list, or a non-empty list holding no objects, is malformed: it raises
    ``SearchUnavailable("unreadable")`` rather than reading as nothing found,
    which would tell the agent the query legitimately matched nothing — the
    containment rule the sibling providers already apply (brave, groundroute,
    tavily, sofya). Non-object entries in an otherwise valid list are skipped
    in order so the valid rows survive.
    """
    if "error" in data or "message" in data or not data.keys() & {rows_key, "total", "answer"}:
        raise SearchUnavailable("unreadable")
    rows = data.get(rows_key)
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise SearchUnavailable("unreadable")
    usable = [row for row in rows if isinstance(row, dict)]
    if rows and not usable:
        raise SearchUnavailable("unreadable")
    return usable


async def _serply_get(path: str, api_key: str, params: dict[str, object]) -> dict:
    """Send a GET request to a Serply endpoint and return its JSON object.

    The whole call runs under the search guard's limit, which cancels it and so
    closes its connection.

    Raises :class:`SearchUnavailable` when Serply refuses, fails, does not
    answer or answers what is not a JSON object; nothing it wrote is kept.
    """
    headers = {
        "X-Api-Key": api_key,
        "Accept": "application/json",
        "User-Agent": "deerflow",
    }
    try:
        # The client's TLS setup reads certificate files: build it off the loop.
        async with await asyncio.to_thread(httpx.AsyncClient, timeout=request_timeout()) as client:
            response = await client.get(f"{_SERPLY_BASE_URL}/{path}/", headers=headers, params=params)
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


def _normalize_row(vertical: str, row: dict) -> dict:
    """Map one Serply row onto the common ``title``/``url``/``content`` shape.

    News and Scholar rows carry a few extra fields worth surfacing to the model.
    """
    result = {"title": row.get("title", ""), "url": safe_public_result_url(row.get("link"))}
    if vertical == "news":
        result["content"] = _clean_text(row.get("summary"))
        result["published"] = row.get("published", "")
        source = row.get("source") if isinstance(row.get("source"), dict) else {}
        result["source"] = source.get("title", "")
    elif vertical == "scholar":
        result["content"] = row.get("description", "")
        author = row.get("author") if isinstance(row.get("author"), dict) else {}
        authors = author.get("authors") if isinstance(author.get("authors"), list) else []
        result["authors"] = [a.get("name", "") for a in authors if isinstance(a, dict)]
        extras = row.get("extras") if isinstance(row.get("extras"), dict) else {}
        citations = extras.get("citations") if isinstance(extras.get("citations"), dict) else {}
        result["cited_by"] = citations.get("count", 0)
        doc = row.get("doc") if isinstance(row.get("doc"), dict) else {}
        result["pdf_url"] = safe_public_result_url(doc.get("link"))
    else:
        result["content"] = row.get("description", "")
    return result


def _read_config(tool_name: str):
    return get_app_config().get_tool_config(tool_name)


@tool("web_search", parse_docstring=True)
async def web_search_tool(query: str, max_results: int = 5) -> str:
    """Search the web for information using Google Search via Serply.

    Args:
        query: Search keywords describing what you want to find. Be specific for better results.
        max_results: Maximum number of search results to return. Default is 5, capped at 100.
    """
    # Config resolution stats and hashes files: read it off the event loop.
    config = await asyncio.to_thread(_read_config, "web_search")
    extra = (config.model_extra or {}) if config is not None else {}
    if "max_results" in extra:
        max_results = extra["max_results"]
    max_results = _count_for_request(max_results)
    vertical = _coerce_vertical(extra.get("vertical"))
    query = _clean_query(query)

    api_key = _get_api_key("web_search", extras=extra)
    if not api_key:
        raise SearchUnavailable("misconfigured", "api_key")

    path, rows_key = _VERTICALS[vertical]
    params: dict[str, object] = {"q": query, "num": max_results}
    for key in _PASSTHROUGH_PARAMS:
        if key in extra:
            params[key] = extra[key]

    web_read("web_search")
    data = await _serply_get(path, api_key, params)
    rows = _response_rows(data, rows_key)
    if not rows:
        return _nothing_found(query)

    # The news feed ignores ``num`` server-side, so the cap is also applied here.
    normalized_results = [_normalize_row(vertical, row) for row in rows[:max_results]]

    output = {
        "query": query,
        "total_results": len(normalized_results),
        "results": normalized_results,
    }
    return json.dumps(output, indent=2, ensure_ascii=False)
