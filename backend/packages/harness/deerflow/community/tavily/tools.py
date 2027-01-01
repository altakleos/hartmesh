import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable

import httpx
from langchain.tools import tool
from tavily import AsyncTavilyClient
from tavily.errors import BadRequestError, ForbiddenError, InvalidAPIKeyError, MissingAPIKeyError, UsageLimitExceededError
from tavily.errors import TimeoutError as TavilyTimeout

from deerflow.community.provider_credentials import resolve_api_key
from deerflow.community.search_guard import SearchUnavailable, kind_for_status, request_timeout
from deerflow.community.search_signs import inspect_sdk_error
from deerflow.community.search_time_range import SearchTimeRange
from deerflow.community.url_safety import safe_public_result_url, validate_hosted_fetch_url
from deerflow.community.web_fetch_outcome import FetchRefusal, describe_refusal
from deerflow.community.web_reads import web_read
from deerflow.config import get_app_config
from deerflow.config.tool_config import ToolConfig
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)

_UNSET = object()

#: Tavily answers 432 when a key or plan limit is reached and 433 when the pay-as-you-go limit is.
_LIMIT_STATUSES = (432, 433)
# What the AI reads when the company reports a page it could not extract.
_PAGE_UNREADABLE = FetchRefusal("origin", "unknown", "the page could not be read")
_PAGE_EMPTY = FetchRefusal("origin", "unsupported", "the page had no readable text")


def _get_tavily_client(tool_name: str = "web_search", config: ToolConfig | None = _UNSET) -> AsyncTavilyClient:
    """Build a Tavily client, from ``config`` when the caller already read it."""
    if config is _UNSET:
        config = get_app_config().get_tool_config(tool_name)
    api_key = None
    if config is not None and "api_key" in config.model_extra:
        api_key = resolve_api_key(config.model_extra.get("api_key"))
    if api_key is None:
        api_key = resolve_api_key(os.getenv("TAVILY_API_KEY"))
    # The SDK re-reads TAVILY_API_KEY unstripped when api_key is None; "" makes a
    # blank value fail as a missing key instead.
    return AsyncTavilyClient(api_key=api_key or "")


async def _open_tavily_client(tool_name: str = "web_search", config: ToolConfig | None = _UNSET) -> AsyncTavilyClient:
    """Build the client off-loop and close it if construction is cancelled."""
    construction = asyncio.create_task(asyncio.to_thread(_get_tavily_client, tool_name, config))
    try:
        return await asyncio.shield(construction)
    except asyncio.CancelledError:

        async def close_after_construction() -> None:
            try:
                client = await construction
                await client.close()
            except Exception as exc:
                logger.error("Tavily client cleanup after cancellation failed (%s)", type(exc).__name__)

        await await_drained(close_after_construction())
        raise


def _watch_statuses(client: AsyncTavilyClient) -> list[int]:
    """Record the HTTP status of every reply the client gets.

    The SDK turns 403, 432 and 433 into one ``ForbiddenError`` that carries no
    status, so a refused key and a reached limit read alike by class alone.
    Without the SDK's private HTTP client (an SDK that lays it out otherwise, a
    test double) nothing is recorded and the class decides.
    """
    statuses: list[int] = []
    hooks = getattr(getattr(client, "_client", None), "event_hooks", None)
    if isinstance(hooks, dict) and isinstance(hooks.get("response"), list):

        async def note(response: httpx.Response) -> None:
            statuses.append(response.status_code)
            await inspect_sdk_error(response)
            if response.status_code == 200:
                # The SDK fills omitted result lists before returning the reply.
                await response.aread()
                if not _recognized(response.json()):
                    raise ValueError("Unrecognized Tavily response")

        hooks["response"].append(note)
    return statuses


def _unavailable(error: Exception, statuses: list[int]) -> SearchUnavailable | None:
    """What a Tavily SDK exception means, by its class or the status it was raised for.

    Never by its text: that is the company's. ``None`` for an exception that is
    not Tavily's failing.
    """
    status = statuses[-1] if statuses else None
    if isinstance(error, UsageLimitExceededError):
        return SearchUnavailable("limit", 429)
    if isinstance(error, InvalidAPIKeyError):
        return SearchUnavailable("refused", 401)
    if isinstance(error, ForbiddenError):
        return SearchUnavailable("limit" if status in _LIMIT_STATUSES else "refused", status)
    if isinstance(error, BadRequestError):
        return SearchUnavailable(kind_for_status(400), 400)
    if isinstance(error, httpx.HTTPStatusError):
        return SearchUnavailable(kind_for_status(error.response.status_code), error.response.status_code)
    if isinstance(error, TavilyTimeout | httpx.RequestError):
        return SearchUnavailable("no_answer")
    # A 200 that is not JSON, or JSON the SDK cannot index (it calls ``.get`` on the body).
    if isinstance(error, ValueError | AttributeError):
        return SearchUnavailable("unreadable")
    return None


async def _request(tool_name: str, config: ToolConfig | None, send: Callable[[AsyncTavilyClient], Awaitable[object]]) -> object:
    """Open a client, make the one request ``send`` describes, and close the client.

    Tavily's failures leave as :class:`SearchUnavailable`; anything else an
    exception of this code's own, which the guard reports by its class name.
    """
    try:
        client = await _open_tavily_client(tool_name, config)
    except MissingAPIKeyError:
        raise SearchUnavailable("misconfigured", "api_key") from None
    statuses = _watch_statuses(client)
    try:
        return await send(client)
    except Exception as error:
        unavailable = _unavailable(error, statuses)
        if unavailable is None:
            raise
        raise unavailable from None
    finally:
        await client.close()


def _recognized(data: object) -> bool:
    return isinstance(data, dict) and "error" not in data and "message" not in data and bool(data.keys() & {"results", "failed_results", "query", "response_time"})


def _response_objects(data: object, container: str) -> list[dict]:
    """Return the object entries of a Tavily response container.

    Omitted rows require a recognizable response. A reply that is not an object, a
    container that is not a list, or a non-empty list holding no objects is a
    reply no search answers: :class:`SearchUnavailable`, never a result the
    agent would misread.
    """
    if not isinstance(data, dict) or not _recognized(data):
        raise SearchUnavailable("unreadable")
    value = data.get(container)
    if value is None:
        return []
    if not isinstance(value, list):
        raise SearchUnavailable("unreadable")
    objects = [item for item in value if isinstance(item, dict)]
    if value and not objects:
        raise SearchUnavailable("unreadable")
    return objects


@tool("web_search", parse_docstring=True)
async def web_search_tool(query: str, time_range: SearchTimeRange | None = None) -> str:
    """Search the web.

    Args:
        query: The query to search for.
        time_range: Optional relative publication/update window. Use only when the request requires recent results.
    """
    # Config resolution stats and hashes the config files; keep it off the event
    # loop, and build the client from the same read.
    config = (await asyncio.to_thread(get_app_config)).get_tool_config("web_search")
    max_results = 5
    if config is not None and "max_results" in config.model_extra:
        max_results = config.model_extra.get("max_results")

    search_kwargs: dict[str, object] = {"max_results": max_results}
    if config is not None:
        for key in ("include_domains", "exclude_domains"):
            if key in config.model_extra:
                search_kwargs[key] = config.model_extra[key]
    if search_kwargs.get("include_domains"):
        search_kwargs["include_domains_mode"] = "filter"
    if time_range is not None:
        search_kwargs["time_range"] = time_range
    if request_timeout(60) > 60:
        search_kwargs["timeout"] = request_timeout(60)
    web_read("web_search")
    res = await _request("web_search", config, lambda client: client.search(query, **search_kwargs))
    results = _response_objects(res, "results")
    normalized_results = [
        {
            "title": result.get("title") or "",
            "url": safe_public_result_url(result.get("url")),
            "snippet": result.get("content") or "",
        }
        for result in results
    ]
    json_results = json.dumps(normalized_results, indent=2, ensure_ascii=False)
    return json_results


@tool("web_fetch", parse_docstring=True)
async def web_fetch_tool(url: str) -> str:
    """Fetch the contents of a web page at a given URL.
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
    # Config resolution stats and hashes the config files; the client reads it off the event loop.
    limit = request_timeout()
    options = {"timeout": limit} if limit > 30 else {}
    web_read("web_fetch")
    res = await _request("web_fetch", _UNSET, lambda client: client.extract([url], **options))
    # The company failing is SearchUnavailable above. A page it reports it could not
    # extract is that page's failure, and its reason is the company's text: not kept.
    if _response_objects(res, "failed_results"):
        return describe_refusal(url, _PAGE_UNREADABLE)
    results = _response_objects(res, "results")
    if not results:
        return describe_refusal(url, _PAGE_EMPTY)
    result = results[0]
    # Extract results guarantee a URL and content, but not a page title.
    title = result.get("title") or result.get("url") or url
    raw_content = result.get("raw_content")
    if not isinstance(raw_content, str):
        raw_content = "" if raw_content is None else str(raw_content)
    return f"# {title}\n\n{raw_content[:4096]}"
