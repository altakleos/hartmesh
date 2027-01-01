import asyncio
import json
import logging
import os
from urllib.parse import urlparse

import httpx
from exa_py import AsyncExa
from langchain.tools import tool

from deerflow.community.provider_credentials import resolve_api_key
from deerflow.community.search_guard import SearchUnavailable, kind_for_status
from deerflow.community.search_signs import inspect_sdk_error
from deerflow.community.url_safety import safe_public_result_url, validate_delegated_backend_url, validate_hosted_fetch_url
from deerflow.community.web_fetch_outcome import FetchRefusal, describe_refusal
from deerflow.community.web_reads import web_read
from deerflow.config import get_app_config
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)

DEFAULT_MAX_RESULTS = 5
DEFAULT_CONTENTS_MAX_CHARACTERS = 1000
FETCH_MAX_CHARACTERS = 4096


def _coerce_positive_int(value: object, default: int, option: str) -> int:
    """Normalize a config value before handing it to the Exa SDK.

    ``$VAR`` references in config.yaml resolve to strings, and exa-py rejects a
    string ``num_results`` outright, so every search would fail. Only an integer
    or an integer-form string is accepted: ``int()`` would silently truncate a
    float such as an unquoted ``3.5`` and turn ``true`` into 1. Anything else
    (blank, non-numeric, fractional, boolean, zero or negative) warns and keeps
    the default instead.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        count = value
    elif isinstance(value, str) and value.strip().isdecimal():
        count = int(value.strip())
    else:
        count = 0
    if count <= 0:
        logger.warning("Invalid Exa %s=%r; using default %s", option, value, default)
        return default
    return count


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


def _resolve_base_url(extra: dict) -> str | None:
    """Return the configured Exa-compatible base URL, or ``None`` for the SDK default.

    A non-blank string ``base_url`` in the tool entry takes precedence over
    ``EXA_BASE_URL``. Overrides must be absolute HTTP(S) URLs with a host, a
    valid port, and no query or fragment; an invalid one raises without echoing
    the configured value and never falls back to another host.
    """
    base_url = extra.get("base_url")
    if not isinstance(base_url, str) or not base_url.strip():
        base_url = os.getenv("EXA_BASE_URL") or ""
    base_url = base_url.strip()
    if not base_url:
        return None
    try:
        parsed = urlparse(base_url)
        valid = parsed.scheme in {"http", "https"} and bool(parsed.netloc and parsed.hostname) and "?" not in base_url and "#" not in base_url
        # Accessing port also rejects invalid and out-of-range ports.
        parsed.port
    except ValueError:
        valid = False
    if not valid:
        raise SearchUnavailable("misconfigured", "base_url")
    return base_url.rstrip("/")


def _read_extra(tool_name: str) -> dict:
    """The tool entry's extra fields. Config resolution stats and hashes files: call it off the loop."""
    config = get_app_config().get_tool_config(tool_name)
    return dict(config.model_extra or {}) if config is not None else {}


def _uses_hosted_exa(base_url: str | None) -> bool:
    if base_url is None:
        return True
    endpoint = urlparse(base_url)
    return endpoint.scheme == "https" and (endpoint.hostname or "").removesuffix(".") == "api.exa.ai" and endpoint.port in (None, 443)


async def _refuse_error_status(response: httpx.Response) -> None:
    """Raise the company's HTTP status before the SDK turns it into text.

    ``AsyncExa`` answers any status but 200 and 201 with a bare ``ValueError``
    whose message holds the status and the company's whole reply, so the kinds of
    failure (a refused key, a used-up budget, a failing service) could only be told
    apart by reading that text. Raised here, the status is a number and the body
    is only examined when the selected search has a failure classifier.
    """
    if response.status_code not in (200, 201):
        await inspect_sdk_error(response)
        raise SearchUnavailable(kind_for_status(response.status_code), response.status_code)


def _build_exa(api_key: str, base_url: str | None) -> AsyncExa:
    """Build the SDK client and its HTTP client together: both set up TLS and read files, so run it off the loop."""
    exa = AsyncExa(api_key, base_url) if base_url else AsyncExa(api_key)
    exa.client.event_hooks = {"request": [], "response": [_refuse_error_status]}
    return exa


async def _aclose(exa: AsyncExa) -> None:
    """Close the HTTP client a call built. ``AsyncExa`` keeps its connection alive until then."""
    try:
        await exa.client.aclose()
    except Exception:
        logger.debug("The Exa HTTP client did not close cleanly")


async def _open_exa(extra: dict, base_url: str | None) -> AsyncExa:
    """Build the client off the loop, and close it if the call is cancelled while it is built."""
    api_key = resolve_api_key(extra.get("api_key")) or resolve_api_key(os.getenv("EXA_API_KEY"))
    # The SDK re-reads EXA_API_KEY unstripped when api_key is None and sends "" as
    # is, so a missing or blank key fails here, before any request.
    if api_key is None:
        raise SearchUnavailable("misconfigured", "api_key")
    construction = asyncio.ensure_future(asyncio.to_thread(_build_exa, api_key, base_url))
    try:
        return await asyncio.shield(construction)
    except asyncio.CancelledError:

        async def close_after_construction() -> None:
            try:
                exa = await construction
            except Exception:
                return
            await _aclose(exa)

        await await_drained(close_after_construction())
        raise


def _unavailable(exc: Exception) -> SearchUnavailable:
    """What a failure of the SDK call means, by its class. Nothing it says is kept."""
    if isinstance(exc, httpx.RequestError):
        return SearchUnavailable("no_answer")
    if isinstance(exc, ValueError | KeyError | TypeError | AttributeError):
        # The reply was not JSON, or not the shape the SDK reads. (A status
        # other than 200 never gets this far: see ``_refuse_error_status``.)
        return SearchUnavailable("unreadable")
    return SearchUnavailable("server")


@tool("web_search", parse_docstring=True)
async def web_search_tool(query: str) -> str:
    """Search the web.

    Args:
        query: The query to search for.
    """
    extra = await asyncio.to_thread(_read_extra, "web_search")
    max_results = _coerce_positive_int(extra.get("max_results", DEFAULT_MAX_RESULTS), DEFAULT_MAX_RESULTS, "max_results")
    search_type = extra.get("search_type", "auto")
    contents_max_characters = _coerce_positive_int(
        extra.get("contents_max_characters", DEFAULT_CONTENTS_MAX_CHARACTERS),
        DEFAULT_CONTENTS_MAX_CHARACTERS,
        "contents_max_characters",
    )
    # Any string goes to Exa, which decides what it knows (config.example.yaml also names "keyword");
    # a blank entry (None) is left out and Exa searches with its default. Anything else the SDK refuses.
    if search_type is not None and not isinstance(search_type, str):
        raise SearchUnavailable("misconfigured", "search_type")
    base_url = _resolve_base_url(extra)

    exa = await _open_exa(extra, base_url)
    try:
        try:
            web_read("web_search")
            res = await exa.search(
                query,
                type=search_type,
                num_results=max_results,
                contents={"highlights": {"max_characters": contents_max_characters}},
            )
            normalized_results = [
                {
                    "title": result.title or "",
                    "url": safe_public_result_url(result.url),
                    "snippet": "\n".join(result.highlights) if result.highlights else "",
                }
                for result in res.results
            ]
        except SearchUnavailable:
            raise
        except Exception as exc:
            raise _unavailable(exc) from None
    finally:
        await _aclose(exa)
    # Nothing found is the empty list, Exa's own answer.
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
    extra = await asyncio.to_thread(_read_extra, "web_fetch")
    base_url = _resolve_base_url(extra)
    if _uses_hosted_exa(base_url):
        target_error = validate_hosted_fetch_url(url)
        if target_error:
            return target_error
    if base_url:
        # A custom backend fetches the URL in its own network, like other delegated fetch services.
        # The check resolves the backend's host: off the loop.
        backend_error = await asyncio.to_thread(
            validate_delegated_backend_url,
            base_url,
            network_isolation_confirmed=_coerce_bool(extra.get("network_isolation_confirmed"), False),
        )
        if backend_error:
            raise SearchUnavailable("misconfigured", "base_url/network_isolation_confirmed")

    exa = await _open_exa(extra, base_url)
    try:
        try:
            web_read("web_fetch")
            res = await exa.get_contents([url], text={"max_characters": FETCH_MAX_CHARACTERS})
            page = res.results[0] if res.results else None
            title = (page.title if page is not None and isinstance(page.title, str) else None) or "Untitled"
            text = page.text if page is not None and isinstance(page.text, str) else ""
        except SearchUnavailable:
            raise
        except Exception as exc:
            raise _unavailable(exc) from None
    finally:
        await _aclose(exa)

    if not text.strip():
        # Exa answered, and the page gave it nothing to read: the page's failure, not Exa's.
        return describe_refusal(url, FetchRefusal(scope="origin", error_type="unsupported", reason="the page could not be read"))
    return f"# {title}\n\n{text[:FETCH_MAX_CHARACTERS]}"
