import asyncio
import inspect
import json
import logging
import os

import httpx
from firecrawl import AsyncFirecrawlApp
from langchain.tools import tool

from deerflow.community.firecrawl.envelope import check_envelopes
from deerflow.community.provider_credentials import resolve_api_key
from deerflow.community.search_guard import SearchUnavailable, kind_for_status
from deerflow.community.search_max_results import DEFAULT_MAX_RESULTS, coerce_max_results
from deerflow.community.url_safety import safe_public_result_url, validate_delegated_backend_url, validate_public_http_url
from deerflow.community.web_fetch_outcome import FetchRefusal, describe_refusal
from deerflow.community.web_reads import web_read
from deerflow.config import get_app_config
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)

# fastCRW is a Firecrawl-compatible web data engine (single Rust binary; self-host
# or cloud). Because the REST API is Firecrawl-compatible, this provider reuses the
# Firecrawl client and only swaps the base URL. Cloud default points at the managed
# service; override `base_url` in the tool config (or set CRW_API_URL) for self-host.
DEFAULT_BASE_URL = "https://api.fastcrw.com/firecrawl"

# What the AI reads when the company reports a page it could not scrape.
_SITE_REFUSED = FetchRefusal("origin", "permission", "this site refuses automated readers")
_PAGE_EMPTY = FetchRefusal("origin", "unsupported", "the page had no readable text")


def _get_fastcrw_client(
    tool_name: str = "web_search",
    *,
    cfg: dict | None = None,
    base_url: str | None = None,
) -> AsyncFirecrawlApp:
    """Build a fastCRW client from one configuration snapshot.

    ``cfg`` is the tool config extras already read by the caller. Resolving the
    API key and endpoint from that same snapshot keeps a backend change made
    between the URL screen and client construction from pairing one revision's
    endpoint with another revision's key.

    The client builds its HTTP pool as it is constructed (TLS setup reads
    certificate files): call this off the event loop.
    """
    if cfg is None:
        cfg = _get_tool_config_extra(tool_name)
    api_key = resolve_api_key(cfg.get("api_key"))
    if base_url is None:
        base_url = cfg.get("base_url")
    if api_key is None:
        api_key = resolve_api_key(os.getenv("CRW_API_KEY"))
    if base_url is None:
        base_url = os.getenv("CRW_API_URL", DEFAULT_BASE_URL)
    # The Firecrawl SDK reads FIRECRAWL_API_KEY when api_key is None; "" stops it
    # sending another provider's key to the fastCRW endpoint. Only the SDK's v2
    # client, which serves search and scrape, honours "": its v1 client still reads
    # FIRECRAWL_API_KEY, so never call ``client.v1`` here.
    return AsyncFirecrawlApp(api_key=api_key or "", api_url=base_url)  # type: ignore[arg-type]


async def _aclose_fastcrw_client(client: AsyncFirecrawlApp) -> None:
    """Close the HTTP pool a call's client built, so no connection outlives the call.

    The SDK has no public teardown, so reach the pool through its v2 client. The
    declared dependency range includes versions without that attribute, and this
    runs from a ``finally``: its absence or failure never masks the call's result.
    """
    pooled = getattr(getattr(client, "_v2_client", None), "async_http_client", None)
    close = getattr(pooled, "close", None)
    if not callable(close):
        return
    try:
        result = close()
        if inspect.isawaitable(result):
            await result
    except Exception:
        logger.debug("The fastCRW HTTP pool did not close cleanly")


async def _open_fastcrw_client(tool_name: str, *, cfg: dict, base_url: str | None = None) -> AsyncFirecrawlApp:
    """Build the client off the loop, and close it if the call is cancelled while it is built."""
    construction = asyncio.ensure_future(asyncio.to_thread(_get_fastcrw_client, tool_name, cfg=cfg, base_url=base_url))
    try:
        return check_envelopes(await asyncio.shield(construction))
    except ValueError:
        # The SDK refuses to be built for a hosted Firecrawl address without a key.
        raise SearchUnavailable("misconfigured", "api_key") from None
    except asyncio.CancelledError:

        async def close_after_construction() -> None:
            try:
                client = await construction
            except Exception:
                return
            await _aclose_fastcrw_client(client)

        await await_drained(close_after_construction())
        raise


def _unavailable(exc: Exception) -> SearchUnavailable:
    """What a failure of the SDK call means, by its class or status. Nothing it says is kept.

    The SDK's own errors carry the HTTP status they were raised for; a transport
    failure is an ``httpx`` error once the SDK's retries are used up; a reply it
    cannot decode fails as the language's own error. A bare ``Exception`` (a 200
    that says ``success: false``) carries no status: the company failed.
    """
    if isinstance(exc, httpx.RequestError):
        return SearchUnavailable("no_answer")
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(status, int) and not isinstance(status, bool) and status >= 400:
        # 408 is the service's own timeout: it did not answer in time.
        return SearchUnavailable("no_answer" if status == 408 else kind_for_status(status), status)
    if status is None and isinstance(exc, ValueError | KeyError | TypeError | AttributeError):
        # The reply was not JSON, or not the shape the SDK reads.
        return SearchUnavailable("unreadable")
    return SearchUnavailable("server")


def _resolve_fastcrw_base_url(cfg: dict | None) -> str:
    """Resolve the fastCRW base URL from config, then the ``CRW_API_URL`` env var.

    The backend screen must run on this resolved value (config key first, then the
    env fallback), not on the raw config key, or the ``CRW_API_URL`` path would
    bypass the gate.
    """
    base_url = cfg.get("base_url") if cfg is not None else None
    if base_url is None:
        base_url = os.getenv("CRW_API_URL", DEFAULT_BASE_URL)
    return base_url


def _get_tool_config_extra(tool_name: str) -> dict:
    config = get_app_config().get_tool_config(tool_name)
    return dict(config.model_extra or {}) if config is not None else {}


def _coerce_bool(value: object, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    return default


def _validate_backend_base_url(cfg: dict, base_url: str) -> str | None:
    """Refuse delegation to a self-hosted fastCRW backend unless its egress is isolated.

    fastCRW resolves the target URL, follows redirects, and loads subresources in
    the fastCRW service's own network namespace, so the target-URL screen cannot be
    enforced end-to-end. Delegation is only safe when the backend's outbound network
    is isolated from private and metadata networks, which the operator confirms via
    ``network_isolation_confirmed``. Blocking; call via ``asyncio.to_thread``.
    """
    network_isolation_confirmed = _coerce_bool(cfg.get("network_isolation_confirmed"), False)
    return validate_delegated_backend_url(base_url, network_isolation_confirmed=network_isolation_confirmed)


@tool("web_search", parse_docstring=True)
async def web_search_tool(query: str) -> str:
    """Search the web.

    Args:
        query: The query to search for.
    """
    # Config resolution stats and hashes the config files; keep it off the
    # event loop, and build the client from the same read.
    cfg = await asyncio.to_thread(_get_tool_config_extra, "web_search")
    max_results = coerce_max_results(cfg.get("max_results", DEFAULT_MAX_RESULTS), provider="fastCRW", logger=logger)

    client = await _open_fastcrw_client("web_search", cfg=cfg)
    try:
        try:
            web_read("web_search")
            result = await client.search(query, limit=max_results)

            # result.web contains list of SearchResultWeb objects
            web_results = result.web or []
            normalized_results = [
                {
                    "title": getattr(item, "title", "") or "",
                    "url": safe_public_result_url(getattr(item, "url", None)),
                    "snippet": getattr(item, "description", "") or "",
                }
                for item in web_results
            ]
        except Exception as exc:
            raise _unavailable(exc) from None
    finally:
        await _aclose_fastcrw_client(client)
    # Nothing found is the empty list, fastCRW's own answer.
    return json.dumps(normalized_results, indent=2, ensure_ascii=False)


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
    # Config resolution stats and hashes the config files; keep it off the event loop.
    cfg = await asyncio.to_thread(_get_tool_config_extra, "web_fetch")
    allow_private_addresses = _coerce_bool(cfg.get("allow_private_addresses"), False)
    # Both screens resolve host names, a blocking lookup: off the loop.
    url_error = await asyncio.to_thread(validate_public_http_url, url, allow_private_addresses=allow_private_addresses)
    if url_error:
        return url_error
    base_url = _resolve_fastcrw_base_url(cfg)
    backend_error = await asyncio.to_thread(_validate_backend_base_url, cfg, base_url)
    if backend_error:
        raise SearchUnavailable("misconfigured", "base_url/network_isolation_confirmed")

    client = await _open_fastcrw_client("web_fetch", cfg=cfg, base_url=base_url)
    try:
        try:
            web_read("web_fetch")
            result = await client.scrape(url, formats=["markdown"])

            markdown_content = result.markdown or ""
            metadata = result.metadata
            title = metadata.title if metadata and metadata.title else "Untitled"
        except Exception as exc:
            # The service answers 403 for a site it does not scrape: that is the page's refusal.
            if getattr(exc, "status_code", None) == 403:
                return describe_refusal(url, _SITE_REFUSED)
            raise _unavailable(exc) from None
    finally:
        await _aclose_fastcrw_client(client)

    if not markdown_content:
        # fastCRW answered, and the page gave it nothing to read: the page's failure, not fastCRW's.
        return describe_refusal(url, _PAGE_EMPTY)
    return f"# {title}\n\n{markdown_content[:4096]}"
