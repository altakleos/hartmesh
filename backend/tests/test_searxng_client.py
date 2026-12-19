"""Tests for SearXNG community tools."""

import json
import logging
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import httpx
import pytest

from deerflow.community.search_guard import SearchUnavailable, guard_search_tool
from deerflow.community.searxng import tools
from deerflow.community.searxng.searxng_client import SearxngClient, SearxngResponseError


class AsyncMock(MagicMock):
    """Mock that supports async call."""

    async def __call__(self, *args, **kwargs):
        return super().__call__(*args, **kwargs)


_USES = {
    "web_search": "deerflow.community.searxng.tools:web_search_tool",
    "image_search": "deerflow.community.searxng.tools:image_search_tool",
}
_GUARD_LOGGER = "deerflow.community.search_guard"


def _guarded(tool):
    """The tool as tool assembly serves it: a failure it raises reads as the fixed sentence."""
    return guard_search_tool(tool, _USES[tool.name], {})


def _guard_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    """The failure lines the guard wrote, which are the only ones a failed search leaves."""
    return [record.getMessage() for record in caplog.records if record.name == _GUARD_LOGGER and record.levelno >= logging.ERROR]


@contextmanager
def _searxng_pages(pages: dict[int, list[dict]]):
    """Patch httpx so request page N answers with ``pages[N]``.

    A page that was not given answers with an empty result set, which is what a
    real instance does once the query is exhausted.
    """
    with patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient") as mock_cls:
        mock_ctx = MagicMock()
        mock_cls.return_value.__aenter__.return_value = mock_ctx

        def _post(url, data=None, headers=None):
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"results": pages.get(data["pageno"], [])}
            mock_resp.raise_for_status.return_value = None
            return mock_resp

        mock_ctx.post = AsyncMock(side_effect=_post)
        yield mock_ctx


@pytest.mark.asyncio
class TestSearxngClient:
    """Tests for the SearxngClient class."""

    async def test_search_success(self):
        """Search returns normalized results."""
        results_data = {
            "results": [
                {"title": "Page 1", "url": "https://example.com/1", "content": "Snippet 1"},
                {"title": "Page 2", "url": "https://example.com/2", "content": "Snippet 2"},
            ]
        }

        with patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient") as mock_cls:
            mock_ctx = MagicMock()
            mock_cls.return_value.__aenter__.return_value = mock_ctx

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = results_data
            mock_resp.raise_for_status.return_value = None
            mock_ctx.post = AsyncMock(return_value=mock_resp)

            client = SearxngClient(base_url="http://searxng:8080")
            result = await client.search("test query", max_results=5)

            assert len(result) == 2
            assert result[0]["title"] == "Page 1"
            assert result[1]["url"] == "https://example.com/2"

    async def test_search_empty_results(self):
        """Search returns empty list when no results."""
        with patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient") as mock_cls:
            mock_ctx = MagicMock()
            mock_cls.return_value.__aenter__.return_value = mock_ctx

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"results": []}
            mock_resp.raise_for_status.return_value = None
            mock_ctx.post = AsyncMock(return_value=mock_resp)

            client = SearxngClient(base_url="http://searxng:8080")
            result = await client.search("empty query")
            assert result == []

    async def test_search_http_error(self):
        """Search raises on HTTP error."""
        with patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient") as mock_cls:
            mock_ctx = MagicMock()
            mock_cls.return_value.__aenter__.return_value = mock_ctx

            import httpx

            mock_resp = MagicMock()
            mock_resp.raise_for_status.side_effect = httpx.HTTPStatusError("403 Forbidden", request=MagicMock(), response=MagicMock())
            mock_ctx.post = AsyncMock(return_value=mock_resp)

            client = SearxngClient(base_url="http://searxng:8080")
            with pytest.raises(httpx.HTTPStatusError):
                await client.search("blocked query")

    async def test_search_request_error(self):
        """Search raises on request error."""
        with patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient") as mock_cls:
            mock_ctx = MagicMock()
            mock_cls.return_value.__aenter__.return_value = mock_ctx

            import httpx

            mock_ctx.post = AsyncMock(side_effect=httpx.RequestError("Connection refused"))

            client = SearxngClient(base_url="http://searxng:8080")
            with pytest.raises(httpx.RequestError):
                await client.search("unreachable query")

    async def test_search_with_categories(self):
        """Search passes categories parameter."""
        with patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient") as mock_cls:
            mock_ctx = MagicMock()
            mock_cls.return_value.__aenter__.return_value = mock_ctx

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"results": []}
            mock_resp.raise_for_status.return_value = None
            mock_ctx.post = AsyncMock(return_value=mock_resp)

            client = SearxngClient(base_url="http://searxng:8080")
            await client.search("test", categories=["news", "science"])

            call_kwargs = mock_ctx.post.call_args.kwargs
            assert call_kwargs["data"]["categories"] == "news,science"

    async def test_search_with_time_range(self):
        """Search passes a native relative time range."""
        with patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient") as mock_cls:
            mock_ctx = MagicMock()
            mock_cls.return_value.__aenter__.return_value = mock_ctx

            mock_resp = MagicMock()
            mock_resp.json.return_value = {"results": []}
            mock_resp.raise_for_status.return_value = None
            mock_ctx.post = AsyncMock(return_value=mock_resp)

            client = SearxngClient(base_url="http://searxng:8080")
            await client.search("latest release", time_range="month")

            params = mock_ctx.post.call_args.kwargs["data"]
            assert params["time_range"] == "month"

    async def test_search_without_time_range_omits_parameter(self):
        """The default request shape remains unchanged."""
        with patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient") as mock_cls:
            mock_ctx = MagicMock()
            mock_cls.return_value.__aenter__.return_value = mock_ctx

            mock_resp = MagicMock()
            mock_resp.json.return_value = {"results": []}
            mock_resp.raise_for_status.return_value = None
            mock_ctx.post = AsyncMock(return_value=mock_resp)

            client = SearxngClient(base_url="http://searxng:8080")
            await client.search("stable documentation")

            params = mock_ctx.post.call_args.kwargs["data"]
            assert "time_range" not in params

    async def test_search_collects_results_across_pages(self):
        """A max_results larger than one page is collected by walking pageno.

        SearXNG's search API has no `limit` parameter -- /search answers with one
        page (the instance's results_per_page, 10 by default) and ignores a limit
        it is handed -- so a configured max_results above a page used to be
        silently capped at whatever the first page held.
        """
        pages = {
            1: [{"title": f"page1-{i}", "url": f"https://example.com/1/{i}", "content": "c"} for i in range(3)],
            2: [{"title": f"page2-{i}", "url": f"https://example.com/2/{i}", "content": "c"} for i in range(3)],
        }

        with _searxng_pages(pages) as mock_ctx:
            client = SearxngClient(base_url="http://searxng:8080")
            result = await client.search("test query", max_results=5)

        assert len(result) == 5
        assert [call.kwargs["data"]["pageno"] for call in mock_ctx.post.call_args_list] == [1, 2]

    async def test_search_makes_one_request_when_a_page_is_enough(self):
        """The default max_results still costs exactly one request."""
        rows = [{"title": f"r{i}", "url": f"https://example.com/{i}", "content": "c"} for i in range(10)]

        with _searxng_pages({1: rows}) as mock_ctx:
            client = SearxngClient(base_url="http://searxng:8080")
            result = await client.search("test query", max_results=5)

        assert len(result) == 5
        assert mock_ctx.post.call_count == 1

    async def test_search_stops_when_a_page_adds_nothing_new(self):
        """A repeating page ends the walk instead of duplicating results."""
        repeated = [{"title": f"r{i}", "url": f"https://example.com/{i}", "content": "c"} for i in range(2)]

        with _searxng_pages({1: repeated, 2: repeated, 3: repeated}) as mock_ctx:
            client = SearxngClient(base_url="http://searxng:8080")
            result = await client.search("test query", max_results=50)

        assert len(result) == 2
        assert mock_ctx.post.call_count == 2

    async def test_search_drops_collected_rows_when_a_later_page_is_malformed(self):
        """A malformed page aborts the walk and discards the rows already collected.

        SearXNG is the only contained provider whose ``search()`` paginates, so it
        is the only one where a multi-request search can fail midway. Pinning the
        trade-off: a reverse proxy or captive portal that starts failing between
        pages is assumed to be failing persistently, and returning the short first
        page would look like a complete search. Raising the format error is the
        sibling providers' behaviour too (they fail on their single request), so
        this keeps the family contract at the cost of the already-collected rows.
        """
        first_page = [{"title": f"r{i}", "url": f"https://example.com/1/{i}", "content": "c"} for i in range(3)]

        with patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient") as mock_cls:
            mock_ctx = MagicMock()
            mock_cls.return_value.__aenter__.return_value = mock_ctx

            def _post(url, data=None, headers=None):
                mock_resp = MagicMock()
                mock_resp.status_code = 200
                # Page 1 parses; page 2 is the proxy/captive-portal HTML page.
                mock_resp.json.return_value = {"results": first_page} if data["pageno"] == 1 else "upstream maintenance"
                mock_resp.raise_for_status.return_value = None
                return mock_resp

            mock_ctx.post = AsyncMock(side_effect=_post)

            client = SearxngClient(base_url="http://searxng:8080")
            with pytest.raises(SearxngResponseError):
                await client.search("test query", max_results=20)

        assert [call.kwargs["data"]["pageno"] for call in mock_ctx.post.call_args_list] == [1, 2]

    async def test_search_never_sends_the_unsupported_limit_parameter(self):
        """`limit` is not part of the SearXNG search API, so it is not sent."""
        with _searxng_pages({1: [{"title": "t", "url": "https://example.com/1", "content": "c"}]}) as mock_ctx:
            client = SearxngClient(base_url="http://searxng:8080")
            await client.search("test query", max_results=20)

        assert "limit" not in mock_ctx.post.call_args_list[0].kwargs["data"]

    @pytest.mark.parametrize(
        "payload",
        [
            {"results": "maintenance window"},
            {"results": {"a": 1}},
            {"results": 7},
            {"results": [1, 2, 3]},
            {"results": [None, None]},
            {"results": ["a"]},
            ["not-an-object"],
            "text",
        ],
        ids=[
            "results-is-a-string",
            "results-is-a-populated-dict",
            "results-is-an-int",
            "list-with-no-objects",
            "list-of-nulls",
            "list-of-strings",
            "payload-is-a-list",
            "payload-is-a-string",
        ],
    )
    async def test_search_malformed_payload_reports_a_format_error(self, payload, caplog):
        """A malformed 200 payload is a format error, not an empty search.

        An instance behind a reverse proxy or captive portal answers an HTML or
        plain-text error page with HTTP 200. Returning an empty list for it would
        tell the agent the query legitimately matched nothing -- and indexing the
        raw payload first leaked an AttributeError/TypeError instead.

        The client raises it as it came and logs no failure of its own: the
        search guard writes the one line, with the status. A client that logged
        here too would leave two lines for one failure.
        """
        with patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient") as mock_cls:
            mock_ctx = MagicMock()
            mock_cls.return_value.__aenter__.return_value = mock_ctx

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = payload
            mock_resp.raise_for_status.return_value = None
            mock_ctx.post = AsyncMock(return_value=mock_resp)

            client = SearxngClient(base_url="http://searxng:8080")
            with caplog.at_level(logging.ERROR, logger="deerflow.community.searxng.searxng_client"):
                with pytest.raises(SearxngResponseError):
                    await client.search("test query")

        assert [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR] == []

    async def test_search_keeps_valid_rows_from_a_mixed_page(self):
        """Non-object entries in an otherwise valid page are skipped in order.

        The page still has usable rows, so it is not malformed: dropping them
        would lose a valid answer.
        """
        rows = [
            {"title": "ok", "url": "https://example.com/1", "content": "c"},
            7,
            None,
        ]

        with _searxng_pages({1: rows}):
            client = SearxngClient(base_url="http://searxng:8080")
            result = await client.search("test query", max_results=5)

        assert [row["title"] for row in result] == ["ok"]

    async def test_search_logs_the_index_of_a_skipped_row(self, caplog):
        """Every skipped entry is logged with its position.

        The merged sibling #6932 reports the same drift for InfoQuest
        (``Skipping malformed InfoQuest result entry at results[1]``); SearXNG is
        the provider where drift is most expected and where a single search can
        span ``_MAX_PAGES`` requests, so the skip must leave a trace.
        """
        rows = [
            {"title": "kept-0", "url": "https://example.com/0", "content": "c"},
            7,
            {"title": "kept-2", "url": "https://example.com/2", "content": "c"},
        ]

        with _searxng_pages({1: rows}):
            client = SearxngClient(base_url="http://searxng:8080")
            with caplog.at_level(logging.WARNING, logger="deerflow.community.searxng.searxng_client"):
                result = await client.search("test query", max_results=5)

        assert [row["title"] for row in result] == ["kept-0", "kept-2"]
        warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
        assert any("results[1]" in message for message in warnings), warnings
        assert not any("example.com" in message for message in warnings), warnings

    async def test_search_non_json_body_reports_a_format_error(self):
        """A 200 body that is not JSON at all is a format error, not a crash."""
        with patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient") as mock_cls:
            mock_ctx = MagicMock()
            mock_cls.return_value.__aenter__.return_value = mock_ctx

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.side_effect = ValueError("Expecting value: line 1 column 1 (char 0)")
            mock_resp.raise_for_status.return_value = None
            mock_ctx.post = AsyncMock(return_value=mock_resp)

            client = SearxngClient(base_url="http://searxng:8080")
            with pytest.raises(SearxngResponseError):
                await client.search("test query")


@pytest.mark.asyncio
class TestSearxngTools:
    """Tests for the SearXNG tool functions."""

    @patch("deerflow.community.searxng.tools._get_searxng_client")
    async def test_web_search_tool_success(self, mock_get_client):
        """web_search_tool returns JSON results."""
        mock_client = MagicMock()
        mock_client.search_with_status = AsyncMock(
            return_value=(
                [
                    {"title": "Result 1", "url": "https://example.com/1", "content": "Desc 1"},
                ],
                [],
            )
        )
        mock_get_client.return_value = mock_client

        with patch("deerflow.community.searxng.tools._get_tool_config", return_value=None):
            result = await tools.web_search_tool.ainvoke("test query")

        data = json.loads(result)
        assert len(data) == 1
        assert data[0]["title"] == "Result 1"

    @patch("deerflow.community.searxng.tools._get_searxng_client")
    async def test_web_search_tool_error(self, mock_get_client, caplog):
        """A failure comes back as the fixed sentence, never as the exception or the query.

        The tool lets an exception it did not expect propagate; the guard turns
        it into the sentence and logs the exception's type, not its text.
        """
        mock_client = MagicMock()
        mock_client.search_with_status = AsyncMock(side_effect=Exception("API error"))
        mock_get_client.return_value = mock_client

        with patch("deerflow.community.searxng.tools._get_tool_config", return_value=None):
            with caplog.at_level(logging.DEBUG):
                result = await _guarded(tools.web_search_tool).ainvoke("test query")

        assert result == tools.SEARCH_UNAVAILABLE_MESSAGE
        assert "API error" not in result and "test query" not in result
        assert _guard_lines(caplog) == ["web_search (SearXNG) failed: error Exception"]
        assert "API error" not in caplog.text and "test query" not in caplog.text

    @pytest.mark.parametrize(
        ("failure", "kind", "status"),
        [
            (httpx.HTTPStatusError("401 Unauthorized", request=MagicMock(), response=httpx.Response(401)), "refused", 401),
            (httpx.HTTPStatusError("429 Too Many Requests", request=MagicMock(), response=httpx.Response(429)), "limit", 429),
            (httpx.HTTPStatusError("503 Service Unavailable", request=MagicMock(), response=httpx.Response(503)), "server", 503),
            (httpx.ConnectError("Connection refused"), "no_answer", None),
            (SearxngResponseError("SearXNG returned an unexpected response format"), "unreadable", None),
        ],
        ids=["refused", "limit", "server", "no-answer", "unreadable"],
    )
    @patch("deerflow.community.searxng.tools._get_searxng_client")
    async def test_web_search_tool_raises_each_failure_as_its_kind(self, mock_get_client, failure, kind, status):
        """The tool names the failure by kind and status, and carries none of the exception's text.

        ``SearxngResponseError`` is a ``ValueError``: it must be routed to
        ``unreadable`` by name, because left alone it would reach the guard as a
        stray exception and be logged as ``error SearxngResponseError``.
        """
        mock_client = MagicMock()
        mock_client.search_with_status = AsyncMock(side_effect=failure)
        mock_get_client.return_value = mock_client

        with patch("deerflow.community.searxng.tools._get_tool_config", return_value=None):
            with pytest.raises(SearchUnavailable) as raised:
                await tools.web_search_tool.ainvoke("test query")

        assert (raised.value.kind, raised.value.status) == (kind, status)
        assert raised.value.sources == ()
        assert str(raised.value) == kind
        assert raised.value.__cause__ is None and raised.value.__suppress_context__

    @patch("deerflow.community.searxng.tools._get_searxng_client")
    async def test_web_search_tool_with_max_results(self, mock_get_client):
        """web_search_tool respects max_results config."""
        mock_client = MagicMock()
        # Return 10 results; the tool should slice to max_results=3
        mock_client.search_with_status = AsyncMock(return_value=([{"title": f"Result {i}", "url": f"https://example.com/{i}", "content": f"Desc {i}"} for i in range(10)], []))
        mock_get_client.return_value = mock_client

        with patch("deerflow.community.searxng.tools._get_tool_config", return_value={"max_results": "3"}):
            await tools.web_search_tool.ainvoke("test query")

        # Verify that search was called with max_results=3 (coerced from string)
        mock_client.search_with_status.assert_called_once()
        call_kwargs = mock_client.search_with_status.call_args.kwargs
        assert call_kwargs["max_results"] == 3

    @patch("deerflow.community.searxng.tools._get_searxng_client")
    async def test_web_search_tool_unparseable_max_results_uses_default(self, mock_get_client):
        """A max_results the config cannot give as a number falls back to the default."""
        mock_client = MagicMock()
        mock_client.search_with_status = AsyncMock(return_value=([], []))
        mock_get_client.return_value = mock_client

        # ``max_results:`` left blank in config.yaml loads as None; a word is a
        # typo an operator can just as easily make. Neither is a reason to stop
        # searching -- every sibling provider falls back to the default.
        for raw in (None, "many"):
            with patch("deerflow.community.searxng.tools._get_tool_config", return_value={"max_results": raw}):
                result = await tools.web_search_tool.ainvoke("test query")

            assert "error" not in json.loads(result), f"max_results={raw!r} failed the whole call"
            mock_client.search_with_status.assert_called_once_with("test query", max_results=5, categories=None, time_range=None)
            mock_client.search_with_status.reset_mock()

    @patch("deerflow.community.searxng.tools._get_searxng_client")
    async def test_web_search_tool_forwards_time_range(self, mock_get_client):
        """web_search_tool forwards the requested relative time range."""
        mock_client = MagicMock()
        mock_client.search_with_status = AsyncMock(return_value=([], []))
        mock_get_client.return_value = mock_client

        with patch("deerflow.community.searxng.tools._get_tool_config", return_value=None):
            await tools.web_search_tool.ainvoke({"query": "latest release", "time_range": "week"})

        mock_client.search_with_status.assert_called_once_with("latest release", max_results=5, categories=None, time_range="week")

    @patch("deerflow.community.searxng.tools._get_searxng_client")
    async def test_web_search_tool_inf_max_results_falls_back_to_default(self, mock_get_client):
        """A YAML `.inf` max_results must fall back to the default, not error out."""
        mock_client = MagicMock()
        mock_client.search_with_status = AsyncMock(
            return_value=(
                [
                    {"title": "Result 1", "url": "https://example.com/1", "content": "Desc 1"},
                ],
                [],
            )
        )
        mock_get_client.return_value = mock_client

        with patch(
            "deerflow.community.searxng.tools._get_tool_config",
            return_value={"max_results": float("inf")},
        ):
            result = await tools.web_search_tool.ainvoke("test query")

        data = json.loads(result)
        assert "error" not in data
        assert mock_client.search_with_status.call_args.kwargs["max_results"] == 5

    async def test_web_search_tool_reads_the_fixed_sentence_for_a_malformed_page(self, caplog):
        """A page that parses but holds no usable entry is an unreadable reply, said as the sentence.

        The agent reads the fixed sentence, not a raw Python error and not a
        format-error JSON echoing the query; the operator's log line names the
        kind as ``unreadable``, not as a stray exception. Pre-fix, indexing the
        raw payload leaked an AttributeError/TypeError into the model-visible
        result instead.
        """
        with patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient") as mock_cls:
            mock_ctx = MagicMock()
            mock_cls.return_value.__aenter__.return_value = mock_ctx

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"results": [1, None, "x"]}
            mock_resp.raise_for_status.return_value = None
            mock_ctx.post = AsyncMock(return_value=mock_resp)

            with patch("deerflow.community.searxng.tools._get_tool_config", return_value=None):
                with caplog.at_level(logging.DEBUG):
                    result = await _guarded(tools.web_search_tool).ainvoke("test query")

        assert result == tools.SEARCH_UNAVAILABLE_MESSAGE
        assert "unexpected response format" not in result and "test query" not in result
        assert _guard_lines(caplog) == ["web_search (SearXNG) failed: unreadable"]
        assert "test query" not in caplog.text

    async def test_web_search_tool_keeps_the_valid_rows_of_a_mixed_page(self):
        """A page with usable rows still answers with those rows."""
        with patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient") as mock_cls:
            mock_ctx = MagicMock()
            mock_cls.return_value.__aenter__.return_value = mock_ctx

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {
                "results": [
                    {"title": "Result 1", "url": "https://example.com/1", "content": "Desc 1"},
                    7,
                ]
            }
            mock_resp.raise_for_status.return_value = None
            mock_ctx.post = AsyncMock(return_value=mock_resp)

            with patch("deerflow.community.searxng.tools._get_tool_config", return_value=None):
                result = await tools.web_search_tool.ainvoke("test query")

        data = json.loads(result)
        assert [row["title"] for row in data] == ["Result 1"]

    @patch("deerflow.community.searxng.tools._get_searxng_client")
    async def test_web_search_tool_keeps_other_failures_as_their_own_kind(self, mock_get_client, caplog):
        """A transport failure is its own kind in the log, and is not the unreadable-reply kind."""
        mock_client = MagicMock()
        mock_client.search_with_status = AsyncMock(side_effect=httpx.RequestError("Connection refused"))
        mock_get_client.return_value = mock_client

        with patch("deerflow.community.searxng.tools._get_tool_config", return_value=None):
            with caplog.at_level(logging.DEBUG):
                result = await _guarded(tools.web_search_tool).ainvoke("test query")

        # HartMesh answers a service failure with one fixed sentence instead of
        # an error JSON echoing the query; it is still not the format error.
        assert result == tools.SEARCH_UNAVAILABLE_MESSAGE
        assert "unexpected response format" not in result
        assert _guard_lines(caplog) == ["web_search (SearXNG) failed: no_answer"]
        assert mock_client.search_with_status.call_args.kwargs["max_results"] == 5

    @pytest.mark.parametrize(
        ("tool_name", "category"),
        [("web_search", "general"), ("image_search", "images")],
    )
    @patch("deerflow.community.searxng.tools._get_searxng_client")
    async def test_no_rows_and_some_engines_silent_says_the_search_was_incomplete(self, mock_get_client, tool_name, category, caplog):
        """Nothing found, with some engines silent, is not an outage and not proof of absence.

        Another engine of the category did answer, so the call is a search that
        found nothing; the model is told some sources were silent so it does
        not read the empty list as "nothing exists".
        """
        mock_client = MagicMock()
        mock_client.search_with_status = AsyncMock(return_value=([], [("duckduckgo", "CAPTCHA")]))
        mock_client.engines = AsyncMock(return_value=frozenset({"duckduckgo", "brave"}))
        mock_get_client.return_value = mock_client

        tool = getattr(tools, f"{tool_name}_tool")
        with patch("deerflow.community.searxng.tools._get_tool_config", return_value=None):
            with caplog.at_level(logging.DEBUG):
                result = await _guarded(tool).ainvoke({"query": "test query"})

        assert json.loads(result) == {"results": [], "note": tools.SOME_SOURCES_SILENT_NOTE}
        mock_client.engines.assert_called_once_with(category, time_range=None)
        assert _guard_lines(caplog) == []

    @pytest.mark.parametrize(
        ("tool_name", "category", "sentence"),
        [
            ("web_search", "general", tools.SEARCH_UNAVAILABLE_MESSAGE),
            ("image_search", "images", tools.IMAGE_SEARCH_UNAVAILABLE_MESSAGE),
        ],
    )
    @patch("deerflow.community.searxng.tools._get_searxng_client")
    async def test_no_rows_and_every_engine_silent_is_a_failure_naming_each_engine(self, mock_get_client, tool_name, category, sentence, caplog):
        """When every engine of the category failed to answer, nothing was searched.

        The model reads the fixed sentence, and the operator's one log line
        names each engine with the reason the instance gave for it.
        """
        silent = [("duckduckgo", "CAPTCHA"), ("brave", "Suspended: too many requests")]
        mock_client = MagicMock()
        mock_client.search_with_status = AsyncMock(return_value=([], silent))
        mock_client.engines = AsyncMock(return_value=frozenset({"duckduckgo", "brave"}))
        mock_get_client.return_value = mock_client

        tool = getattr(tools, f"{tool_name}_tool")
        with patch("deerflow.community.searxng.tools._get_tool_config", return_value=None):
            with pytest.raises(SearchUnavailable) as raised:
                await tool.ainvoke({"query": "test query"})
            with caplog.at_level(logging.DEBUG):
                result = await _guarded(tool).ainvoke({"query": "test query"})

        assert (raised.value.kind, raised.value.status, raised.value.sources) == ("no_answer", None, tuple(silent))
        assert result == sentence
        assert _guard_lines(caplog) == [f"{tool_name} (SearXNG) failed: no_answer; sources: duckduckgo: CAPTCHA, brave: Suspended: too many requests"]
        assert "test query" not in caplog.text
        mock_client.engines.assert_called_with(category, time_range=None)

    @pytest.mark.parametrize("asked", [None, frozenset()], ids=["unknown", "empty"])
    @patch("deerflow.community.searxng.tools._get_searxng_client")
    async def test_no_rows_with_an_unknown_engine_list_is_the_note_not_a_failure(self, mock_get_client, asked, caplog):
        """Without the instance's engine list, silence is no proof that every engine failed.

        ``/config`` unreachable (``None``) or listing no engine for the category
        leaves the tool unable to say all were silent, so an empty search stays
        a search that found nothing, with the note.
        """
        mock_client = MagicMock()
        mock_client.search_with_status = AsyncMock(return_value=([], [("duckduckgo", "CAPTCHA")]))
        mock_client.engines = AsyncMock(return_value=asked)
        mock_get_client.return_value = mock_client

        with patch("deerflow.community.searxng.tools._get_tool_config", return_value=None):
            with caplog.at_level(logging.DEBUG):
                result = await _guarded(tools.web_search_tool).ainvoke({"query": "test query"})

        assert json.loads(result) == {"results": [], "note": tools.SOME_SOURCES_SILENT_NOTE}
        assert _guard_lines(caplog) == []


@pytest.mark.asyncio
async def test_a_search_that_cannot_be_served_tells_the_model_what_to_do() -> None:
    """The person is waiting on an answer, not on a retry loop.

    A connection failure used to come back as a JSON error carrying the
    query, which the model read as something to retry or apologize for. The
    result is now one fixed sentence: stop retrying this turn, answer from
    what is known, and say plainly that the web was not checked.
    """

    with patch("deerflow.community.searxng.tools._get_tool_config", return_value={}), patch("deerflow.community.searxng.tools._get_searxng_client") as client_factory:
        client = MagicMock()
        client.search_with_status = AsyncMock(side_effect=httpx.ConnectError("refused"))
        client_factory.return_value = client

        result = await _guarded(tools.web_search_tool).ainvoke({"query": "VAT rate Germany 2026"})

    assert result == tools.SEARCH_UNAVAILABLE_MESSAGE
    assert "VAT rate" not in result, "the query never comes back through the failure path"
    assert "do not retry" in result.lower()
    assert "could not check the web" in result.lower()


@pytest.mark.asyncio
async def test_a_served_search_still_returns_its_results() -> None:
    with patch("deerflow.community.searxng.tools._get_tool_config", return_value={}), patch("deerflow.community.searxng.tools._get_searxng_client") as client_factory:
        client = MagicMock()
        client.search_with_status = AsyncMock(return_value=([{"title": "Paris", "url": "https://example.org/paris", "content": "Capital of France"}], []))
        client_factory.return_value = client

        result = await tools.web_search_tool.ainvoke({"query": "capital of France"})

    assert json.loads(result) == [{"title": "Paris", "url": "https://example.org/paris", "snippet": "Capital of France"}]


# ── What reaches the log, and what reaches the model ─────────────────────


def _mock_transport(status: int, body: bytes = b"", content_type: str = "application/json"):
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=body, headers={"Content-Type": content_type}, request=request)

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_an_error_status_is_logged_without_the_query(caplog: pytest.LogCaptureFixture) -> None:
    """An httpx status error's text is the request URL, and the URL carries ``q=``.

    A SearXNG that answers 503 under load must not leave every question a
    tenant asked in the Gateway's error log. The tool reads the status off the
    error and the guard writes it as the one line; no log record at any level,
    from any logger, carries the question.
    """

    import httpx

    real_async_client = httpx.AsyncClient

    def client_with_transport(**kwargs):
        return real_async_client(transport=_mock_transport(503), **kwargs)

    with patch("deerflow.community.searxng.tools._get_tool_config", return_value={"base_url": "http://searxng:8080"}), patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient", side_effect=client_with_transport):
        with caplog.at_level("DEBUG"):
            result = await _guarded(tools.web_search_tool).ainvoke({"query": "VAT rate Germany 2026 secret client name"})

    assert result == tools.SEARCH_UNAVAILABLE_MESSAGE
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "VAT rate" not in logged and "secret+client" not in logged and "secret client" not in logged and "q=" not in logged, logged
    assert _guard_lines(caplog) == ["web_search (SearXNG) failed: server 503"], "the operator still learns what the service answered"


@pytest.mark.asyncio
async def test_a_connection_failure_is_logged_by_type_only(caplog: pytest.LogCaptureFixture) -> None:
    """The log says what kind of failure it was (no answer), never the exception's text or the question."""

    import httpx

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("All connection attempts failed", request=request)

    real_async_client = httpx.AsyncClient

    def client_with_transport(**kwargs):
        return real_async_client(transport=httpx.MockTransport(refuse), **kwargs)

    with patch("deerflow.community.searxng.tools._get_tool_config", return_value={"base_url": "http://searxng:8080"}), patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient", side_effect=client_with_transport):
        with caplog.at_level("DEBUG"):
            result = await _guarded(tools.web_search_tool).ainvoke({"query": "who is my competitor"})

    assert result == tools.SEARCH_UNAVAILABLE_MESSAGE
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "competitor" not in logged, logged
    assert "All connection attempts failed" not in logged, "the exception's text is never logged"
    assert _guard_lines(caplog) == ["web_search (SearXNG) failed: no_answer"], logged


def test_results_reaching_the_model_are_web_addresses_with_bounded_fields() -> None:
    """A result page is text somebody else wrote; the tool bounds what of it the model sees."""

    results = [
        {"title": "javascript scheme", "url": "javascript:alert(1)", "content": "dropped"},
        {"title": "no url", "content": "dropped"},
        {"title": "T" * 1000, "url": "https://example.org/" + "p" * 5000, "content": "S" * 10000},
        {"title": "ftp", "url": "ftp://example.org/file", "content": "dropped"},
        {"title": "second", "url": "http://example.org/2", "content": "kept"},
        {"title": "third", "url": "https://example.org/3", "content": "beyond max_results"},
    ]

    normalized = tools.normalize_results(results, max_results=2)

    assert [item["title"][:6] for item in normalized] == ["TTTTTT", "second"]
    assert len(normalized[0]["title"]) == tools.MAX_TITLE_CHARS
    assert len(normalized[0]["url"]) == tools.MAX_URL_CHARS
    assert len(normalized[0]["snippet"]) == tools.MAX_SNIPPET_CHARS
    assert normalized[1] == {"title": "second", "url": "http://example.org/2", "snippet": "kept"}


@pytest.mark.asyncio
async def test_searches_in_flight_per_process_are_bounded() -> None:
    """A research fan-out must not hit the engines with everything at once."""

    import asyncio

    in_flight = 0
    peak = 0
    started = asyncio.Event()

    async def slow_search(query: str, **kwargs):
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        started.set()
        await asyncio.sleep(0.02)
        in_flight -= 1
        return [], []

    with patch("deerflow.community.searxng.tools._get_tool_config", return_value={}), patch("deerflow.community.searxng.tools._get_searxng_client") as client_factory:
        client = MagicMock()
        client.search_with_status = slow_search
        client_factory.return_value = client
        await asyncio.gather(*(tools.web_search_tool.ainvoke({"query": f"q{i}"}) for i in range(3 * tools.CONCURRENT_SEARCHES)))

    assert started.is_set()
    assert peak == tools.CONCURRENT_SEARCHES, peak


@pytest.mark.asyncio
async def test_the_question_never_travels_in_a_url() -> None:
    """httpx logs every request line at INFO, and a GET would carry ``q=``."""

    import httpx

    seen: dict[str, object] = {}

    def capture(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"results": []}, request=request)

    real_async_client = httpx.AsyncClient

    def client_with_transport(**kwargs):
        return real_async_client(transport=httpx.MockTransport(capture), **kwargs)

    with patch("deerflow.community.searxng.searxng_client.httpx.AsyncClient", side_effect=client_with_transport):
        await SearxngClient(base_url="http://searxng:8080").search("who are my competitors in Leeds")

    assert seen["method"] == "POST"
    assert "competitors" not in str(seen["url"]), seen["url"]
    assert "competitors" in str(seen["body"])


# ── image_search ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_image_search_asks_the_images_category_and_returns_usable_addresses() -> None:
    """The caller is about to hand these to an image generator."""

    with patch("deerflow.community.searxng.tools._get_tool_config", return_value={"max_results": 3}), patch("deerflow.community.searxng.tools._get_searxng_client") as client_factory:
        client = MagicMock()
        client.search_with_status = AsyncMock(
            return_value=(
                [
                    {"title": "A", "img_src": "https://example.org/a.jpg", "thumbnail_src": "https://example.org/a-t.jpg", "url": "https://example.org/a"},
                    # No direct image address: useless to the caller, dropped.
                    {"title": "B", "url": "https://example.org/b"},
                    {"title": "C", "img_src": "https://example.org/c.jpg", "url": "https://example.org/c"},
                ],
                [],
            )
        )
        client_factory.return_value = client

        result = await tools.image_search_tool.ainvoke({"query": "espresso machine stainless steel"})

    client.search_with_status.assert_called_once_with("espresso machine stainless steel", max_results=3, categories=["images"], time_range=None)
    payload = json.loads(result)
    assert [item["image_url"] for item in payload["results"]] == ["https://example.org/a.jpg", "https://example.org/c.jpg"]
    assert payload["results"][1]["thumbnail_url"] == "", "a thumbnail is optional; a missing one is not a broken address"
    assert "usage_hint" in payload


@pytest.mark.asyncio
async def test_image_search_never_exceeds_the_deployment_s_limit() -> None:
    """A model asking for fifty references must not make fifty a tenant's problem."""

    with patch("deerflow.community.searxng.tools._get_tool_config", return_value={"max_results": 5}), patch("deerflow.community.searxng.tools._get_searxng_client") as client_factory:
        client = MagicMock()
        client.search_with_status = AsyncMock(return_value=([], []))
        client_factory.return_value = client

        await tools.image_search_tool.ainvoke({"query": "anything", "max_results": 50})

    assert client.search_with_status.call_args.kwargs["max_results"] == 5


@pytest.mark.asyncio
async def test_a_down_service_tells_the_image_caller_to_continue_without_references() -> None:
    with patch("deerflow.community.searxng.tools._get_tool_config", return_value={}), patch("deerflow.community.searxng.tools._get_searxng_client") as client_factory:
        client = MagicMock()
        client.search_with_status = AsyncMock(side_effect=httpx.ConnectError("refused"))
        client_factory.return_value = client

        result = await _guarded(tools.image_search_tool).ainvoke({"query": "portrait reference 1990s"})

    assert result == tools.IMAGE_SEARCH_UNAVAILABLE_MESSAGE
    assert "portrait reference" not in result
    assert "continue without reference images" in result.lower()


@pytest.mark.asyncio
async def test_an_answered_image_search_with_nothing_usable_is_not_an_outage() -> None:
    """A service that answered and had nothing is a different thing to say."""

    with patch("deerflow.community.searxng.tools._get_tool_config", return_value={}), patch("deerflow.community.searxng.tools._get_searxng_client") as client_factory:
        client = MagicMock()
        client.search_with_status = AsyncMock(return_value=([{"title": "no address", "url": "https://example.org/x"}], []))
        client_factory.return_value = client

        result = await tools.image_search_tool.ainvoke({"query": "obscure subject"})

    assert result != tools.IMAGE_SEARCH_UNAVAILABLE_MESSAGE
    payload = json.loads(result)
    assert payload["results"] == []
    assert "No images" in payload["note"]
