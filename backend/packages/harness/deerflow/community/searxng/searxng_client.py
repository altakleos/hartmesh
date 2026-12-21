import asyncio
import logging
import time
from typing import Any

import httpx

from deerflow.community.search_guard import request_timeout
from deerflow.community.search_time_range import SearchTimeRange

logger = logging.getLogger(__name__)


def _bounded(value: object, limit: int = 80) -> str:
    """An engine's name or reason as the instance gives it, on one line and bounded for the log."""
    return " ".join(str(value).split())[:limit]


#: (instance, category, with a time range) -> (good until, engine names)
_ENGINES_CACHE: dict[tuple[str, str, bool], tuple[float, frozenset[str]]] = {}
_ENGINES_TTL = 300.0


class SearxngResponseError(ValueError):
    """Raised when a SearXNG instance answers with a malformed success payload.

    The search API answers HTTP 200 with ``results`` as its only contract; an
    instance behind a reverse proxy or captive portal instead answers an HTML or
    plain-text error page with the same status. Such a payload is not an empty
    search, so the caller reports a format error rather than "No results found"
    -- the containment rule the sibling providers already follow.
    """


class SearxngClient:
    """Client for SearXNG meta search engine API."""

    # SearXNG's search API has no ``limit`` parameter: ``/search`` answers with
    # one page of results (the instance's ``results_per_page``, 10 by default)
    # and ignores a limit it is handed. A ``max_results`` larger than a page
    # therefore has to be collected by walking ``pageno``. Cap the walk so an
    # unexpectedly large ``max_results`` cannot fan out into unbounded requests.
    _MAX_PAGES = 5

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    async def search(
        self,
        query: str,
        max_results: int = 5,
        categories: list[str] | None = None,
        time_range: SearchTimeRange | None = None,
    ) -> list[dict[str, Any]]:
        """Search, returning the rows only. See :meth:`search_with_status`."""
        rows, _ = await self.search_with_status(query, max_results=max_results, categories=categories, time_range=time_range)
        return rows

    async def engines(self, category: str, *, time_range: SearchTimeRange | None = None) -> frozenset[str] | None:
        """The engines the instance asks for ``category``, from its ``/config``; None when unknown.

        With a ``time_range`` only the engines that support one are asked, so
        only those count. The answer is kept for a few minutes per instance.
        """
        key = (self.base_url, category, time_range is not None)
        now = time.monotonic()
        cached = _ENGINES_CACHE.get(key)
        if cached is not None and cached[0] > now:
            return cached[1]
        try:
            async with await asyncio.to_thread(httpx.AsyncClient, timeout=10) as client:
                resp = await client.get(f"{self.base_url}/config", headers={"Accept": "application/json"})
                resp.raise_for_status()
                data = resp.json()
            names = frozenset(
                _bounded(engine["name"]) for engine in data["engines"] if isinstance(engine, dict) and engine.get("enabled") and category in (engine.get("categories") or []) and (time_range is None or engine.get("time_range_support"))
            )
        except Exception:
            # Without the list, an empty search cannot be called a failure.
            return None
        _ENGINES_CACHE[key] = (now + _ENGINES_TTL, names)
        return names

    async def search_with_status(
        self,
        query: str,
        max_results: int = 5,
        categories: list[str] | None = None,
        time_range: SearchTimeRange | None = None,
    ) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
        """Search, returning the rows and the engines of the first page that did not answer.

        Each engine is ``(name, reason)`` as the instance gives it; an engine
        the instance has set aside for a time reads ``Suspended: …``.

        Args:
            query: The search query.
            max_results: Maximum number of results to return. SearXNG returns
                one page per request, so a value larger than a page is collected
                across ``pageno`` pages. A falsy value means "no cap".
            categories: Search categories to use.
            time_range: Optional relative publication/update window.

        Returns:
            The search result dictionaries, and the first page's silent engines.
        """
        limit = max_results if isinstance(max_results, int) and max_results > 0 else None

        collected: list[dict[str, Any]] = []
        seen: set[str] = set()
        unresponsive: list[tuple[str, str]] = []
        for pageno in range(1, self._MAX_PAGES + 1):
            rows, missing = await self._search_page(query, pageno=pageno, categories=categories, time_range=time_range)
            if pageno == 1:
                unresponsive = missing
            if not rows:
                break

            added = 0
            for row in rows:
                key = str(row.get("url") or row.get("title") or "")
                if key and key in seen:
                    continue
                seen.add(key)
                collected.append(row)
                added += 1
                if limit is not None and len(collected) >= limit:
                    return collected, unresponsive

            # A page that adds nothing new means the instance is repeating
            # itself or the query is exhausted -- ask for no more.
            if added == 0:
                break

        return collected, unresponsive

    @staticmethod
    def _unresponsive(data: dict) -> list[tuple[str, str]]:
        """The engines the instance names as not having answered, as ``(name, reason)``."""
        named = data.get("unresponsive_engines")
        if not isinstance(named, list):
            return []
        return [(_bounded(entry[0]), _bounded(entry[1])) for entry in named if isinstance(entry, list | tuple) and len(entry) >= 2]

    @staticmethod
    def _response_rows(data: object) -> list[dict[str, Any]]:
        """Return the object rows of one page, or raise when the payload is malformed.

        Omitted rows require recognizable search metadata. A payload that is not
        an object, a ``results`` container that is not a list, and a non-empty
        list holding no object entries are all malformed: an instance behind a
        reverse proxy or captive portal answers an HTML or plain-text error page
        with HTTP 200, and reporting "No results found" for it would tell the
        agent the query legitimately matched nothing. Non-object entries in an
        otherwise valid list are skipped in order so the valid rows survive, and
        each skip is logged with the entry index: this is the provider where
        drift is most expected (a self-hosted instance serves whatever sits
        behind its reverse proxy), and with ``_MAX_PAGES`` requests per search a
        drifting instance would otherwise shed rows with no trace at all.
        """
        if not isinstance(data, dict):
            logger.debug("SearXNG returned an unexpected payload type: %s", type(data).__name__)
            raise SearxngResponseError("SearXNG returned an unexpected response format")
        if "error" in data or "message" in data or not data.keys() & {"results", "unresponsive_engines", "number_of_results", "answers", "suggestions"}:
            raise SearxngResponseError("SearXNG returned an unexpected response format")
        results = data.get("results")
        if results is None:
            return []
        if not isinstance(results, list):
            logger.debug("SearXNG returned an unexpected 'results' payload type: %s", type(results).__name__)
            raise SearxngResponseError("SearXNG returned an unexpected response format")
        usable: list[dict[str, Any]] = []
        for index, row in enumerate(results):
            if not isinstance(row, dict):
                logger.warning("Skipping malformed SearXNG result entry at results[%d]", index)
                continue
            usable.append(row)
        if results and not usable:
            logger.debug("SearXNG returned 'results' with no usable result objects")
            raise SearxngResponseError("SearXNG returned an unexpected response format")
        return usable

    async def _search_page(
        self,
        query: str,
        pageno: int,
        categories: list[str] | None,
        time_range: SearchTimeRange | None,
    ) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
        """Fetch a single page of results and the engines that did not answer for it.

        A failure raises as it came (an ``httpx`` error, or
        :class:`SearxngResponseError` for a body that is no search reply); the
        search guard turns it into the one sentence and the one log line.

        ``limit`` is deliberately not sent: it is not part of the SearXNG search
        API, so an instance ignores it and the caller cannot tell a truncated
        response from a complete one.
        """
        params: dict[str, Any] = {
            "q": query,
            "format": "json",
            "language": "auto",
            "pageno": pageno,
        }
        if categories:
            params["categories"] = ",".join(categories)
        if time_range is not None:
            params["time_range"] = time_range

        # The query is a person's question; it stays out of the log at every level.
        logger.debug("Searching SearXNG at %s (page %s)", self.base_url, pageno)
        async with await asyncio.to_thread(httpx.AsyncClient, timeout=request_timeout()) as client:
            # POST, not GET: SearXNG accepts either, and a GET would put
            # the person's question in a URL that httpx logs at INFO and
            # that any proxy or access log would keep. In the body it
            # stays between the Gateway and the search service.
            resp = await client.post(
                f"{self.base_url}/search",
                data=params,
                headers={
                    "User-Agent": "Mozilla/5.0 (compatible; DeerFlow/1.0)",
                    "Accept": "application/json",
                },
            )
            resp.raise_for_status()
            try:
                data = resp.json()
            except ValueError as e:
                raise SearxngResponseError("SearXNG returned an unexpected response format") from e
            return self._response_rows(data), self._unresponsive(data)
