"""Web search tool powered by Tencent Cloud Web Search API (WSA)."""

import asyncio
import json
import logging
import os
import re
from collections.abc import Mapping
from typing import Any

import httpx
from langchain.tools import tool

from deerflow.community.provider_credentials import resolve_api_key
from deerflow.community.search_guard import Kind, SearchUnavailable, kind_for_status, request_timeout
from deerflow.community.search_signs import current_check, inspect_error
from deerflow.community.url_safety import safe_public_result_url
from deerflow.community.web_reads import web_read
from deerflow.config import get_app_config

logger = logging.getLogger(__name__)

_SEARCH_ENDPOINT = "https://api.wsa.cloud.tencent.com/SearchPro"
_API_KEY_ENV = "TENCENTCLOUD_WSA_APIKEY"
_DEFAULT_MAX_RESULTS = 5
_DEFAULT_API_RESULT_COUNT = 10
_MAX_RESULTS = 50
_REQUEST_TIMEOUT_S = 30.0
# Tencent Cloud error codes are dotted identifiers such as ``AuthFailure.SignatureFailure``.
_ERROR_CODE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,79}")
# What the log says when the company's error carries no code of that shape.
_UNKNOWN_ERROR_CODE = "UnknownError"
# Code family (the part before the first dot) -> kind. Anything else is the company's own fault.
_REFUSED_CODE_FAMILIES = frozenset({"AuthFailure", "UnauthorizedOperation"})
_LIMIT_CODE_FAMILIES = frozenset({"RequestLimitExceeded", "LimitExceeded", "ResourceInsufficient"})


def _get_tool_extras(tool_name: str) -> Mapping[str, Any]:
    config = get_app_config().get_tool_config(tool_name)
    if config is None or config.model_extra is None:
        return {}
    return config.model_extra


def _get_api_key(tool_name: str = "web_search", *, extras: Mapping[str, Any] | None = None) -> str | None:
    api_key = (extras if extras is not None else _get_tool_extras(tool_name)).get("api_key")
    return resolve_api_key(api_key) or resolve_api_key(os.getenv(_API_KEY_ENV))


def _coerce_max_results(value: object, *, default: int = _DEFAULT_MAX_RESULTS) -> int:
    """Coerce configured/tool max_results into a bounded positive int.

    Bools and all floats (including integral ones such as 2.0) fall back to
    the default; only ints and integer strings are accepted.
    String parsing uses ``int(...)`` inside a try/except so digit-class Unicode
    that ``str.isdigit()`` accepts but ``int`` rejects (e.g. ``"²"``, ``"1²"``)
    falls back to the default instead of raising, matching Brave/Serply/etc.
    Valid decimal Unicode such as ``"٣"`` still parses.
    """
    if isinstance(value, bool):
        logger.warning("Invalid Tencent Cloud WSA max_results=%r; using default %s", value, default)
        return default
    if isinstance(value, int):
        result = value
    elif isinstance(value, str):
        try:
            result = int(value.strip())
        except (ValueError, OverflowError):
            logger.warning("Invalid Tencent Cloud WSA max_results=%r; using default %s", value, default)
            return default
    else:
        logger.warning("Invalid Tencent Cloud WSA max_results=%r; using default %s", value, default)
        return default
    if result <= 0:
        logger.warning("Invalid Tencent Cloud WSA max_results=%r; using default %s", value, default)
        return default
    if result > _MAX_RESULTS:
        logger.warning("Tencent Cloud WSA max_results=%s exceeds maximum %s; clamping", result, _MAX_RESULTS)
        return _MAX_RESULTS
    return result


def _get_mode(*, extras: Mapping[str, Any] | None = None) -> int | None:
    """Return an explicitly configured WSA result mode, if valid.

    Tencent Cloud defaults to natural web results when ``Mode`` is omitted.  Keep
    that default so the provider does not request VR or mixed results implicitly.
    """

    extras = extras if extras is not None else _get_tool_extras("web_search")
    if "mode" not in extras:
        return None
    mode = extras["mode"]
    if not isinstance(mode, int) or isinstance(mode, bool):
        logger.warning("Invalid Tencent Cloud WSA mode=%r; omitting Mode", extras["mode"])
        return None
    if mode not in {0, 1, 2}:
        logger.warning("Tencent Cloud WSA mode=%r is outside 0, 1, 2; omitting Mode", mode)
        return None
    return mode


def _request_count(max_results: int) -> int | None:
    """Return Tencent Cloud's supported Cnt value when one is needed.

    The API's default response size is 10. Cnt is available only on Tencent
    Cloud plans that support it, so omit it for requests that fit in the
    default response and request the smallest supported batch otherwise.
    """

    if max_results <= _DEFAULT_API_RESULT_COUNT:
        return None
    return ((max_results + _DEFAULT_API_RESULT_COUNT - 1) // _DEFAULT_API_RESULT_COUNT) * _DEFAULT_API_RESULT_COUNT


def _output(query: str, results: list[dict[str, Any]], request_id: str | None) -> str:
    """The search's own answer: results, or none when it found nothing."""
    output: dict[str, object] = {
        "query": query,
        "total_results": len(results),
        "results": results,
    }
    if request_id:
        output["request_id"] = request_id
    return json.dumps(output, indent=2, ensure_ascii=False)


def _request_id(response: Mapping[str, Any]) -> str | None:
    value = response.get("RequestId")
    return value if isinstance(value, str) and value else None


def _error_code(api_error: Mapping[str, Any]) -> str:
    """The company's error code, if it is shaped like one. Never its message."""
    code = api_error.get("Code")
    if isinstance(code, str) and _ERROR_CODE_RE.fullmatch(code):
        return code
    return _UNKNOWN_ERROR_CODE


def _kind_for_code(code: str) -> Kind:
    """The kind of failure a Tencent Cloud error code means, by its family (``AuthFailure.SignatureFailure`` -> ``AuthFailure``)."""
    family = code.split(".", 1)[0]
    if family in _REFUSED_CODE_FAMILIES:
        return "refused"
    if family in _LIMIT_CODE_FAMILIES:
        return "limit"
    return "server"


async def _search(api_key: str, payload: dict[str, object]) -> dict[str, Any]:
    """Send one search and return its JSON object.

    The whole call runs under the search guard's limit, which cancels it and so
    closes its connection.

    Raises :class:`SearchUnavailable` when Tencent Cloud refuses, fails, does
    not answer or answers what is not a JSON object; nothing it wrote is kept.
    """
    try:
        # The client's TLS setup reads certificate files: build it off the loop.
        async with await asyncio.to_thread(httpx.AsyncClient, timeout=request_timeout(_REQUEST_TIMEOUT_S)) as client:
            response = await client.post(
                _SEARCH_ENDPOINT,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json; charset=utf-8",
                },
                json=payload,
            )
            response.raise_for_status()
        data = response.json()
    except httpx.HTTPStatusError as exc:
        inspect_error(exc.response)
        raise SearchUnavailable(kind_for_status(exc.response.status_code), exc.response.status_code) from None
    except httpx.RequestError:
        raise SearchUnavailable("no_answer") from None
    except (TypeError, ValueError):
        raise SearchUnavailable("unreadable") from None

    if not isinstance(data, dict):
        raise SearchUnavailable("unreadable")
    return data


def _get_response(data: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Return the ``Response`` object and its request id, or raise for an error the company reports.

    Tencent Cloud reports an API error as ``Response.Error`` even with HTTP 200.
    Only its ``Code`` is kept, as the failure's status: the message and the
    request id are the company's text and stay out of the failure.
    """
    response = data.get("Response")
    if not isinstance(response, dict):
        raise SearchUnavailable("unreadable")

    api_error = response.get("Error")
    if isinstance(api_error, dict):
        if check := current_check.get():
            check.match(200, data)
        code = _error_code(api_error)
        raise SearchUnavailable(_kind_for_code(code), code)
    return response, _request_id(response)


def _parse_results(response: dict[str, Any], *, max_results: int) -> list[dict[str, Any]]:
    """Return the result rows of a WSA response.

    A missing or null ``Pages`` is an empty search. A non-list container, or a
    non-empty container holding no usable page, is malformed: it raises
    ``SearchUnavailable("unreadable")`` rather than reading as nothing found,
    which would tell the agent the query legitimately matched nothing — the
    containment rule the sibling providers already apply (brave, groundroute,
    tavily, sofya). Individual malformed entries in an otherwise valid
    container are still skipped so the valid rows survive.
    """
    pages = response.get("Pages")
    if pages is None:
        return []
    if not isinstance(pages, list):
        raise SearchUnavailable("unreadable")

    results: list[dict[str, Any]] = []
    for page in pages:
        # The skips below are debug lines: when they end in a failure the
        # search guard writes the one line for it.
        if isinstance(page, str):
            try:
                page_data = json.loads(page)
            except json.JSONDecodeError:
                logger.debug("Skipping malformed Tencent Cloud WSA page entry")
                continue
        elif isinstance(page, dict):
            # The documented schema is a JSON-string array. Accepting an object
            # too keeps the provider forward-compatible with a harmless API
            # representation change.
            page_data = page
        else:
            logger.debug("Skipping Tencent Cloud WSA page entry of type %s", type(page).__name__)
            continue

        if not isinstance(page_data, dict):
            logger.debug("Skipping Tencent Cloud WSA page entry that is not an object")
            continue

        title = page_data.get("title")
        url = page_data.get("url")
        content = page_data.get("content") or page_data.get("passage") or ""
        result = {
            "title": title if isinstance(title, str) else "",
            "url": safe_public_result_url(url),
            "snippet": content if isinstance(content, str) else "",
        }
        for field in ("date", "site", "score"):
            value = page_data.get(field)
            if isinstance(value, (str, int, float)) and not isinstance(value, bool):
                result[field] = value
        results.append(result)
        if len(results) >= max_results:
            break
    if pages and not results:
        raise SearchUnavailable("unreadable")
    return results


@tool("web_search", parse_docstring=True)
async def web_search_tool(query: str, max_results: int = _DEFAULT_MAX_RESULTS) -> str:
    """Search the web using Tencent Cloud Web Search API.

    Args:
        query: Search keywords describing what you want to find.
        max_results: Maximum number of search results to return. Default is 5.
    """

    # Config resolution stats and hashes files: read it off the event loop.
    extras = await asyncio.to_thread(_get_tool_extras, "web_search")
    if "max_results" in extras:
        max_results = extras["max_results"]
    max_results = _coerce_max_results(max_results)
    query = query.strip()
    if not query:
        # Nothing to look for, so nothing is asked of the paid API.
        return _output(query, [], None)

    api_key = _get_api_key("web_search", extras=extras)
    if not api_key:
        raise SearchUnavailable("misconfigured", "api_key")

    payload: dict[str, object] = {"Query": query}
    mode = _get_mode(extras=extras)
    if mode is not None:
        payload["Mode"] = mode
    request_count = _request_count(max_results)
    if request_count is not None:
        payload["Cnt"] = request_count

    web_read("web_search")
    data = await _search(api_key, payload)
    response, request_id = _get_response(data)
    results = _parse_results(response, max_results=max_results)
    return _output(query, results, request_id)
