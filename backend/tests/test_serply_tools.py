"""Unit tests for the Serply community web search tool."""

import asyncio
import json
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from deerflow.community.search_guard import UNAVAILABLE_MESSAGES, SearchUnavailable, guard_search_tool


def _serve(mock_client, response=None, error=None) -> AsyncMock:
    """Make the patched ``httpx.AsyncClient`` answer ``get`` with ``response``, or raise ``error``; return ``get``."""
    get = mock_client.return_value.__aenter__.return_value.get = AsyncMock(return_value=response, side_effect=error)
    return get


def _nothing_found(query: str) -> dict:
    return {"query": query, "total_results": 0, "results": []}


def _patch_config(extra: dict | None):
    """Patch get_app_config so web_search resolves to a tool config with ``extra``."""
    patcher = patch("deerflow.community.serply.tools.get_app_config")
    mock = patcher.start()
    if extra is None:
        mock.return_value.get_tool_config.return_value = None
    else:
        tool_config = MagicMock()
        tool_config.model_extra = extra
        mock.return_value.get_tool_config.return_value = tool_config
    return patcher, mock


@pytest.fixture
def mock_config_with_key():
    patcher, mock = _patch_config({"api_key": "test-serply-key", "max_results": 5})
    yield mock
    patcher.stop()


@pytest.fixture
def mock_config_no_key():
    patcher, mock = _patch_config({})
    yield mock
    patcher.stop()


def _make_response(payload: object) -> MagicMock:
    mock_resp = MagicMock()
    mock_resp.json.return_value = payload
    mock_resp.raise_for_status = MagicMock()
    return mock_resp


def _search_rows(n: int) -> list[dict]:
    return [{"title": f"Result {i}", "link": f"https://example.com/{i}", "description": f"Snippet {i}", "position": i} for i in range(1, n + 1)]


def _call(query: str, max_results: int) -> str:
    from deerflow.community.serply.tools import web_search_tool

    return asyncio.run(web_search_tool.ainvoke({"query": query, "max_results": max_results}))


def _run(query: str = "test query", max_results: int = 5) -> dict:
    return json.loads(_call(query, max_results))


def _fails(query: str = "test query", max_results: int = 5) -> SearchUnavailable:
    """The failure a call raises; the guard around the tool says it in one fixed sentence."""
    with pytest.raises(SearchUnavailable) as caught:
        _call(query, max_results)
    return caught.value


class TestGetApiKey:
    def test_returns_config_key_when_present(self):
        patcher, _ = _patch_config({"api_key": "from-config"})
        try:
            from deerflow.community.serply.tools import _get_api_key

            assert _get_api_key("web_search") == "from-config"
        finally:
            patcher.stop()

    def test_falls_back_to_env_when_config_key_blank(self):
        patcher, _ = _patch_config({"api_key": "   "})
        try:
            with patch.dict("os.environ", {"SERPLY_API_KEY": "env-key"}):
                from deerflow.community.serply.tools import _get_api_key

                assert _get_api_key("web_search") == "env-key"
        finally:
            patcher.stop()

    def test_falls_back_to_env_when_no_config(self):
        patcher, _ = _patch_config(None)
        try:
            with patch.dict("os.environ", {"SERPLY_API_KEY": "env-only"}):
                from deerflow.community.serply.tools import _get_api_key

                assert _get_api_key("web_search") == "env-only"
        finally:
            patcher.stop()

    def test_returns_none_when_no_key_anywhere(self):
        patcher, _ = _patch_config(None)
        try:
            with patch.dict("os.environ", {}, clear=True):
                from deerflow.community.serply.tools import _get_api_key

                assert _get_api_key("web_search") is None
        finally:
            patcher.stop()


class TestCountForRequest:
    def test_returns_value_when_valid(self):
        from deerflow.community.serply.tools import _count_for_request

        assert _count_for_request(3) == 3
        assert _count_for_request("7") == 7

    def test_caps_at_serply_maximum(self):
        from deerflow.community.serply.tools import _count_for_request

        assert _count_for_request(999) == 100

    @pytest.mark.parametrize(
        "raw",
        ["oops", None, 0, -3, True, False, 3.5, float("inf")],
        ids=["invalid-string", "none", "zero", "negative", "true", "false", "non-integral-float", "yaml-inf"],
    )
    def test_invalid_values_fall_back_to_default(self, raw):
        from deerflow.community.serply.tools import _count_for_request

        assert _count_for_request(raw) == 5


class TestCoerceVertical:
    def test_accepts_known_verticals(self):
        from deerflow.community.serply.tools import _coerce_vertical

        assert _coerce_vertical(None) == "search"
        assert _coerce_vertical("news") == "news"
        assert _coerce_vertical(" Scholar ") == "scholar"

    def test_unknown_vertical_falls_back_to_search(self, caplog):
        from deerflow.community.serply.tools import _coerce_vertical

        with caplog.at_level(logging.WARNING):
            assert _coerce_vertical("images") == "search"
        assert "Invalid Serply vertical" in caplog.text


class TestWebSearchTool:
    def test_basic_search_returns_normalized_results(self, mock_config_with_key):
        with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
            _serve(mock_client, _make_response({"results": _search_rows(2)}))
            result = _run("test query")

        assert result["query"] == "test query"
        assert result["total_results"] == 2
        assert result["results"][0] == {"title": "Result 1", "url": "https://example.com/1", "content": "Snippet 1"}

    def test_sends_correct_headers_and_params(self, mock_config_with_key):
        with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
            mock_get = _serve(mock_client, _make_response({"results": _search_rows(1)}))
            _run("  padded query  ")

        args, kwargs = mock_get.call_args
        assert args[0] == "https://api.serply.io/v1/search/"
        assert kwargs["headers"]["X-Api-Key"] == "test-serply-key"
        assert kwargs["headers"]["Accept"] == "application/json"
        assert kwargs["params"] == {"q": "padded query", "num": 5}

    def test_config_max_results_overrides_parameter(self):
        patcher, _ = _patch_config({"api_key": "k", "max_results": 2})
        try:
            with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
                mock_get = _serve(mock_client, _make_response({"results": _search_rows(5)}))
                result = _run("q", max_results=5)
        finally:
            patcher.stop()

        assert mock_get.call_args.kwargs["params"]["num"] == 2
        assert result["total_results"] == 2

    def test_passes_through_locale_params_from_config(self):
        patcher, _ = _patch_config({"api_key": "k", "gl": "fr", "hl": "fr", "ignored": "x"})
        try:
            with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
                mock_get = _serve(mock_client, _make_response({"results": _search_rows(1)}))
                _run("q")
        finally:
            patcher.stop()

        params = mock_get.call_args.kwargs["params"]
        assert params["gl"] == "fr"
        assert params["hl"] == "fr"
        assert "ignored" not in params

    def test_news_vertical_uses_news_endpoint_and_trims_client_side(self):
        entries = [
            {
                "title": f"Story {i}",
                "link": f"https://news.example.com/{i}",
                "summary": "<a href='x'>Genuine&nbsp;attention</a> &amp; chatbots",
                "published": "Mon, 01 Jun 2026 08:00:00 GMT",
                "source": {"title": "Example Times"},
            }
            for i in range(10)
        ]
        patcher, _ = _patch_config({"api_key": "k", "max_results": 3, "vertical": "news"})
        try:
            with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
                mock_get = _serve(mock_client, _make_response({"entries": entries}))
                result = _run("q")
        finally:
            patcher.stop()

        assert mock_get.call_args.args[0] == "https://api.serply.io/v1/news/"
        assert result["total_results"] == 3
        first = result["results"][0]
        assert first["content"] == "Genuine\xa0attention & chatbots"
        assert first["published"] == "Mon, 01 Jun 2026 08:00:00 GMT"
        assert first["source"] == "Example Times"

    def test_scholar_vertical_maps_authors_and_citations(self):
        articles = [
            {
                "title": "Attention Is All You Need",
                "link": "https://arxiv.org/abs/1706.03762",
                "description": "The dominant sequence transduction models...",
                "author": {
                    "names": "A Vaswani, N Shazeer - NeurIPS, 2017",
                    "authors": [{"name": "A Vaswani", "link": "https://openalex.org/A1"}, {"name": "N Shazeer", "link": "https://openalex.org/A2"}],
                },
                "extras": {"citations": {"count": 120000}},
                "doc": {"link": "https://arxiv.org/pdf/1706.03762", "type": "PDF"},
            },
            {"title": "No metadata", "link": "https://example.org/paper"},
        ]
        patcher, _ = _patch_config({"api_key": "k", "vertical": "scholar"})
        try:
            with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
                mock_get = _serve(mock_client, _make_response({"articles": articles}))
                result = _run("transformers")
        finally:
            patcher.stop()

        assert mock_get.call_args.args[0] == "https://api.serply.io/v1/scholar/"
        assert result["results"][0]["authors"] == ["A Vaswani", "N Shazeer"]
        assert result["results"][0]["cited_by"] == 120000
        assert result["results"][0]["pdf_url"] == "https://arxiv.org/pdf/1706.03762"
        assert result["results"][1] == {"title": "No metadata", "url": "https://example.org/paper", "content": "", "authors": [], "cited_by": 0, "pdf_url": ""}

    def test_empty_results_is_nothing_found_not_a_failure(self, mock_config_with_key):
        with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
            _serve(mock_client, _make_response({"results": []}))
            assert _run("nothing") == _nothing_found("nothing")

    def test_missing_results_key_is_treated_as_no_results(self, mock_config_with_key):
        with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
            _serve(mock_client, _make_response({"results": None}))
            assert _run("nothing") == _nothing_found("nothing")

    def test_unexpected_payload_shape_is_unreadable(self, mock_config_with_key):
        with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
            _serve(mock_client, _make_response({"results": "not-a-list"}))
            failure = _fails("q")
        assert (failure.kind, failure.status) == ("unreadable", None)

        with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
            _serve(mock_client, _make_response(["not", "a", "dict"]))
            failure = _fails("q")
        assert (failure.kind, failure.status) == ("unreadable", None)

    @pytest.mark.parametrize("rows", [["junk", "more junk"], [None, None], [1, 2], [[]], [False]])
    def test_rows_without_any_objects_are_unreadable(self, mock_config_with_key, rows, caplog):
        """A non-empty rows container holding no objects is malformed, not an empty search.

        Reading it as nothing found would tell the agent the query
        legitimately matched nothing, hiding a broken upstream payload.
        """
        with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
            _serve(mock_client, _make_response({"results": rows}))

            with caplog.at_level(logging.DEBUG):
                failure = _fails("q")

        assert (failure.kind, failure.status) == ("unreadable", None)
        # The guard writes the one line for the failure; the provider writes none.
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    def test_mixed_rows_keep_the_object_entries(self, mock_config_with_key):
        rows = ["junk", {"title": "Kept", "link": "https://example.com/kept", "description": "Body"}, 7]

        with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
            _serve(mock_client, _make_response({"results": rows}))
            result = _run("q")

        assert result["total_results"] == 1
        assert result["results"][0] == {"title": "Kept", "url": "https://example.com/kept", "content": "Body"}

    @pytest.mark.parametrize(
        ("vertical", "rows_key"),
        [("news", "entries"), ("scholar", "articles")],
    )
    def test_vertical_rows_without_any_objects_are_unreadable(self, vertical, rows_key):
        """The news and scholar verticals share the helper, so they contain malformed rows too."""
        patcher, _ = _patch_config({"api_key": "test-serply-key", "max_results": 5, "vertical": vertical})
        try:
            with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
                _serve(mock_client, _make_response({rows_key: ["junk", 3]}))
                failure = _fails("q")
        finally:
            patcher.stop()

        assert (failure.kind, failure.status) == ("unreadable", None)

    @pytest.mark.parametrize(
        ("vertical", "rows_key"),
        [("news", "entries"), ("scholar", "articles")],
    )
    def test_vertical_missing_and_empty_rows_keep_no_results(self, vertical, rows_key):
        """A missing or empty vertical container stays a legitimate empty search."""
        patcher, _ = _patch_config({"api_key": "test-serply-key", "max_results": 5, "vertical": vertical})
        try:
            with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
                _serve(mock_client, _make_response({rows_key: []}))
                assert _run("nothing") == _nothing_found("nothing")

            with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
                _serve(mock_client, _make_response({"total": 0}))
                assert _run("nothing") == _nothing_found("nothing")
        finally:
            patcher.stop()

    def test_missing_api_key_is_misconfigured_and_writes_no_log_of_its_own(self, mock_config_no_key, caplog):
        """The guard writes the one line for a failure; the provider's once-per-tool warning is gone."""
        with patch.dict("os.environ", {}, clear=True), caplog.at_level(logging.DEBUG):
            first = _fails("q")
            second = _fails("q")

        assert (first.kind, first.status) == ("misconfigured", "api_key")
        assert (second.kind, second.status) == ("misconfigured", "api_key")
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    def test_http_error_is_refused_with_its_status(self, mock_config_with_key):
        mock_resp = MagicMock()
        mock_resp.status_code = 403
        mock_resp.text = "Forbidden"
        mock_resp.raise_for_status.side_effect = httpx.HTTPStatusError("403", request=MagicMock(), response=mock_resp)
        with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
            _serve(mock_client, mock_resp)
            failure = _fails("q")

        assert (failure.kind, failure.status) == ("refused", 403)
        assert "Forbidden" not in str(failure)

    @pytest.mark.parametrize(("status", "kind"), [(401, "refused"), (429, "limit"), (500, "server"), (503, "server")])
    def test_each_status_reads_as_its_kind(self, mock_config_with_key, status, kind):
        mock_resp = MagicMock()
        mock_resp.status_code = status
        mock_resp.raise_for_status.side_effect = httpx.HTTPStatusError(str(status), request=MagicMock(), response=mock_resp)
        with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
            _serve(mock_client, mock_resp)
            failure = _fails("q")

        assert (failure.kind, failure.status) == (kind, status)

    def test_network_exception_is_no_answer_without_its_text(self, mock_config_with_key):
        with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
            _serve(mock_client, error=httpx.ConnectError("boom from private-host.invalid"))
            failure = _fails("q")

        assert (failure.kind, failure.status) == ("no_answer", None)
        assert "boom" not in str(failure) and "private-host" not in str(failure)
        assert failure.__cause__ is None

    def test_malformed_json_is_unreadable(self, mock_config_with_key):
        mock_resp = MagicMock()
        mock_resp.json.side_effect = json.JSONDecodeError("Expecting value", "doc", 0)
        with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
            _serve(mock_client, mock_resp)
            failure = _fails("q")

        assert (failure.kind, failure.status) == ("unreadable", None)

    def test_a_stray_exception_reads_the_fixed_sentence_through_the_guard(self, mock_config_with_key):
        """The tool no longer turns an exception it did not expect into text; the guard does."""
        from deerflow.community.serply.tools import web_search_tool

        guarded = guard_search_tool(web_search_tool, "deerflow.community.serply.tools:web_search_tool", {})
        with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
            _serve(mock_client, error=Exception("boom from private-host.invalid"))
            reply = asyncio.run(guarded.ainvoke({"query": "q"}))

        assert reply == UNAVAILABLE_MESSAGES["web_search"]

    def test_long_query_is_truncated(self, mock_config_with_key):
        with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
            mock_get = _serve(mock_client, _make_response({"results": _search_rows(1)}))
            _run("x" * 600)

        assert len(mock_get.call_args.kwargs["params"]["q"]) == 500

    def test_uses_env_key_when_config_absent(self):
        patcher, _ = _patch_config(None)
        try:
            with patch.dict("os.environ", {"SERPLY_API_KEY": "env-key"}):
                with patch("deerflow.community.serply.tools.httpx.AsyncClient") as mock_client:
                    mock_get = _serve(mock_client, _make_response({"results": _search_rows(1)}))
                    result = _run("q")
        finally:
            patcher.stop()

        assert result["total_results"] == 1
        assert mock_get.call_args.kwargs["headers"]["X-Api-Key"] == "env-key"
