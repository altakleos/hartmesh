"""Unit tests for the Brave Search community web search tool."""

import json
import logging
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from deerflow.community.search_guard import SearchUnavailable

_SEARCH_URL = "https://api.search.brave.com/res/v1/web/search?q=private-question"


@pytest.fixture
def mock_config_with_key():
    with patch("deerflow.community.brave.tools.get_app_config") as mock:
        tool_config = MagicMock()
        tool_config.model_extra = {"api_key": "test-brave-key", "max_results": 5}
        mock.return_value.get_tool_config.return_value = tool_config
        yield mock


@pytest.fixture
def mock_config_no_key():
    with patch("deerflow.community.brave.tools.get_app_config") as mock:
        tool_config = MagicMock()
        tool_config.model_extra = {}
        mock.return_value.get_tool_config.return_value = tool_config
        yield mock


@contextmanager
def _brave_get(*, response=None, side_effect=None):
    """Patch the provider's AsyncClient so the context-managed ``get`` is an AsyncMock; yield that mock."""
    with patch("deerflow.community.brave.tools.httpx.AsyncClient") as client_cls:
        get = AsyncMock(return_value=response, side_effect=side_effect)
        client_cls.return_value.__aenter__.return_value.get = get
        yield get


def _make_brave_response(results: list) -> MagicMock:
    mock_resp = MagicMock()
    mock_resp.json.return_value = {"web": {"results": results}}
    mock_resp.raise_for_status = MagicMock()
    return mock_resp


def _make_brave_images_response(results: list | object) -> MagicMock:
    mock_resp = MagicMock()
    mock_resp.json.return_value = {"results": results}
    mock_resp.raise_for_status = MagicMock()
    return mock_resp


def _failed_response(status_code: int) -> httpx.Response:
    """A real response whose ``raise_for_status`` raises the real error, text and URL included."""
    return httpx.Response(status_code, json={"error": "company-private-text"}, request=httpx.Request("GET", _SEARCH_URL))


def _count_aware_get(results: list):
    """Mimic Brave returning at most `count` results for the request."""

    async def _get(url, **kwargs):
        count = kwargs["params"]["count"]
        return _make_brave_response(results[:count])

    return _get


def _image_count_aware_get(results: list):
    """Mimic Brave Image Search returning at most `count` results for the request."""

    async def _get(url, **kwargs):
        count = kwargs["params"]["count"]
        return _make_brave_images_response(results[:count])

    return _get


NOTHING_FOUND = {"total_results": 0, "results": []}


class TestGetApiKey:
    def test_returns_config_key_when_present(self):
        with patch("deerflow.community.brave.tools.get_app_config") as mock:
            tool_config = MagicMock()
            tool_config.model_extra = {"api_key": "from-config"}
            mock.return_value.get_tool_config.return_value = tool_config

            from deerflow.community.brave.tools import _get_api_key

            assert _get_api_key() == "from-config"

    def test_reads_config_for_requested_tool_name(self):
        with patch("deerflow.community.brave.tools.get_app_config") as mock:
            tool_config = MagicMock()
            tool_config.model_extra = {"api_key": "image-key"}
            mock.return_value.get_tool_config.return_value = tool_config

            from deerflow.community.brave.tools import _get_api_key

            assert _get_api_key("image_search") == "image-key"
            mock.return_value.get_tool_config.assert_called_with("image_search")

    def test_falls_back_to_env_when_config_key_empty(self):
        with patch("deerflow.community.brave.tools.get_app_config") as mock:
            tool_config = MagicMock()
            tool_config.model_extra = {"api_key": "   "}
            mock.return_value.get_tool_config.return_value = tool_config
            with patch.dict("os.environ", {"BRAVE_SEARCH_API_KEY": "env-key"}, clear=True):
                from deerflow.community.brave.tools import _get_api_key

                assert _get_api_key() == "env-key"

    def test_falls_back_to_env_when_no_config(self):
        with patch("deerflow.community.brave.tools.get_app_config") as mock:
            mock.return_value.get_tool_config.return_value = None
            with patch.dict("os.environ", {"BRAVE_SEARCH_API_KEY": "env-only"}, clear=True):
                from deerflow.community.brave.tools import _get_api_key

                assert _get_api_key() == "env-only"

    def test_ignores_legacy_brave_api_key(self):
        with patch("deerflow.community.brave.tools.get_app_config") as mock:
            mock.return_value.get_tool_config.return_value = None
            with patch.dict("os.environ", {"BRAVE_API_KEY": "legacy"}, clear=True):
                from deerflow.community.brave.tools import _get_api_key

                assert _get_api_key() is None

    def test_returns_none_when_no_key_anywhere(self):
        with patch("deerflow.community.brave.tools.get_app_config") as mock:
            mock.return_value.get_tool_config.return_value = None
            with patch.dict("os.environ", {}, clear=True):
                from deerflow.community.brave.tools import _get_api_key

                assert _get_api_key() is None

    def test_model_extra_none_does_not_crash(self):
        with patch("deerflow.community.brave.tools.get_app_config") as mock:
            tool_config = MagicMock()
            tool_config.model_extra = None
            mock.return_value.get_tool_config.return_value = tool_config
            with patch.dict("os.environ", {"BRAVE_SEARCH_API_KEY": "env-key"}, clear=True):
                from deerflow.community.brave.tools import _get_api_key

                assert _get_api_key() == "env-key"

    def test_captured_settings_are_used_without_a_second_config_read(self):
        with patch("deerflow.community.brave.tools.get_app_config") as mock:
            from deerflow.community.brave.tools import _get_api_key

            assert _get_api_key("web_search", extras={"api_key": "captured"}) == "captured"
            mock.assert_not_called()


class TestWebSearchTool:
    pytestmark = pytest.mark.anyio

    async def test_basic_search_returns_normalized_results(self, mock_config_with_key):
        results = [
            {"title": "Result 1", "url": "https://example.com/1", "description": "Desc 1"},
            {"title": "Result 2", "url": "https://example.com/2", "description": "Desc 2"},
        ]
        mock_resp = _make_brave_response(results)

        with _brave_get(response=mock_resp):
            from deerflow.community.brave.tools import web_search_tool

            result = await web_search_tool.ainvoke({"query": "python tutorial"})
            parsed = json.loads(result)

        assert parsed["query"] == "python tutorial"
        assert parsed["total_results"] == 2
        assert parsed["results"][0]["title"] == "Result 1"
        assert parsed["results"][0]["url"] == "https://example.com/1"
        assert parsed["results"][0]["content"] == "Desc 1"

    async def test_respects_max_results_from_config(self, mock_config_with_key):
        mock_config_with_key.return_value.get_tool_config.return_value.model_extra = {
            "api_key": "test-key",
            "max_results": 3,
        }
        results = [{"title": f"R{i}", "url": f"https://x.com/{i}", "description": f"D{i}"} for i in range(10)]

        with _brave_get(side_effect=_count_aware_get(results)):
            from deerflow.community.brave.tools import web_search_tool

            result = await web_search_tool.ainvoke({"query": "test"})
            parsed = json.loads(result)

        assert parsed["total_results"] == 3
        assert len(parsed["results"]) == 3

    async def test_max_results_parameter_accepted(self, mock_config_no_key):
        """Tool accepts max_results as a call parameter when config does not override it."""
        results = [{"title": f"R{i}", "url": f"https://x.com/{i}", "description": f"D{i}"} for i in range(10)]

        with patch.dict("os.environ", {"BRAVE_SEARCH_API_KEY": "env-key"}, clear=True):
            with _brave_get(side_effect=_count_aware_get(results)):
                from deerflow.community.brave.tools import web_search_tool

                result = await web_search_tool.ainvoke({"query": "test", "max_results": 2})
                parsed = json.loads(result)

        assert parsed["total_results"] == 2

    async def test_config_max_results_overrides_parameter(self):
        with patch("deerflow.community.brave.tools.get_app_config") as mock:
            tool_config = MagicMock()
            tool_config.model_extra = {"api_key": "test-key", "max_results": 3}
            mock.return_value.get_tool_config.return_value = tool_config

            results = [{"title": f"R{i}", "url": f"https://x.com/{i}", "description": f"D{i}"} for i in range(10)]

            with _brave_get(side_effect=_count_aware_get(results)):
                from deerflow.community.brave.tools import web_search_tool

                result = await web_search_tool.ainvoke({"query": "test", "max_results": 8})
                parsed = json.loads(result)

        assert parsed["total_results"] == 3

    async def test_max_results_string_from_env_is_coerced_and_clamped(self):
        """Env-sourced max_results is a string and must be coerced and clamped to 20."""
        with patch("deerflow.community.brave.tools.get_app_config") as mock:
            tool_config = MagicMock()
            tool_config.model_extra = {"api_key": "test-key", "max_results": "50"}
            mock.return_value.get_tool_config.return_value = tool_config

            results = [{"title": f"R{i}", "url": f"https://x.com/{i}", "description": f"D{i}"} for i in range(30)]

            with _brave_get(side_effect=_count_aware_get(results)) as mock_get:
                from deerflow.community.brave.tools import web_search_tool

                result = await web_search_tool.ainvoke({"query": "test"})
                parsed = json.loads(result)
                params = mock_get.call_args.kwargs["params"]

        assert params["count"] == 20
        assert parsed["total_results"] == 20

    async def test_invalid_max_results_falls_back_to_default(self, caplog):
        with patch("deerflow.community.brave.tools.get_app_config") as mock:
            tool_config = MagicMock()
            tool_config.model_extra = {"api_key": "test-key", "max_results": "abc"}
            mock.return_value.get_tool_config.return_value = tool_config

            results = [{"title": f"R{i}", "url": f"https://x.com/{i}", "description": f"D{i}"} for i in range(10)]

            with _brave_get(side_effect=_count_aware_get(results)) as mock_get:
                from deerflow.community.brave.tools import web_search_tool

                with caplog.at_level("WARNING", logger="deerflow.community.brave.tools"):
                    result = await web_search_tool.ainvoke({"query": "test"})
                parsed = json.loads(result)
                params = mock_get.call_args.kwargs["params"]

        assert params["count"] == 5
        assert parsed["total_results"] == 5
        assert any("Invalid Brave Search max_results" in record.message for record in caplog.records)

    async def test_empty_results_is_nothing_found(self, mock_config_with_key):
        mock_resp = _make_brave_response([])

        with _brave_get(response=mock_resp):
            from deerflow.community.brave.tools import web_search_tool

            result = await web_search_tool.ainvoke({"query": "no results"})
            parsed = json.loads(result)

        assert parsed == {"query": "no results", **NOTHING_FOUND}

    async def test_missing_web_key_is_nothing_found(self, mock_config_with_key):
        """A response without a `web` block should be treated as no results."""
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"query": {"original": "test"}}
        mock_resp.raise_for_status = MagicMock()

        with _brave_get(response=mock_resp):
            from deerflow.community.brave.tools import web_search_tool

            result = await web_search_tool.ainvoke({"query": "test"})
            parsed = json.loads(result)

        assert parsed == {"query": "test", **NOTHING_FOUND}

    async def test_missing_api_key_is_misconfigured(self, mock_config_no_key):
        with patch.dict("os.environ", {}, clear=True):
            from deerflow.community.brave.tools import web_search_tool

            with pytest.raises(SearchUnavailable) as caught:
                await web_search_tool.ainvoke({"query": "test"})

        assert (caught.value.kind, caught.value.status) == ("misconfigured", "api_key")

    async def test_missing_api_key_logs_nothing_itself(self, mock_config_no_key, caplog):
        """The search guard writes the one line for a failure; the provider adds none."""
        with patch.dict("os.environ", {}, clear=True):
            from deerflow.community.brave.tools import web_search_tool

            with caplog.at_level(logging.DEBUG):
                for query in ("q1", "q2"):
                    with pytest.raises(SearchUnavailable):
                        await web_search_tool.ainvoke({"query": query})

        assert not [r for r in caplog.records if r.name.startswith("deerflow")]

    @pytest.mark.parametrize(
        ("status_code", "kind"),
        [(401, "refused"), (403, "refused"), (402, "limit"), (429, "limit"), (500, "server"), (503, "server")],
    )
    async def test_http_error_is_unavailable_with_its_status_only(self, mock_config_with_key, status_code, kind):
        with _brave_get(response=_failed_response(status_code)):
            from deerflow.community.brave.tools import web_search_tool

            with pytest.raises(SearchUnavailable) as caught:
                await web_search_tool.ainvoke({"query": "test"})

        error = caught.value
        assert (error.kind, error.status) == (kind, status_code)
        assert "company-private-text" not in str(error) and "private-question" not in str(error)
        assert error.__cause__ is None and error.__suppress_context__

    @pytest.mark.parametrize("failure", [httpx.ConnectTimeout("timeout"), httpx.ReadTimeout("timeout"), httpx.ConnectError(f"refused {_SEARCH_URL}")])
    async def test_network_failure_is_no_answer_without_its_text(self, mock_config_with_key, failure):
        with _brave_get(side_effect=failure):
            from deerflow.community.brave.tools import web_search_tool

            with pytest.raises(SearchUnavailable) as caught:
                await web_search_tool.ainvoke({"query": "test"})

        error = caught.value
        assert (error.kind, error.status) == ("no_answer", None)
        assert "private-question" not in str(error)
        assert error.__cause__ is None and error.__suppress_context__

    async def test_a_reply_that_is_not_json_is_unreadable(self, mock_config_with_key):
        mock_resp = MagicMock()
        mock_resp.raise_for_status = MagicMock()
        mock_resp.json.side_effect = json.JSONDecodeError("company-private-text", "", 0)

        with _brave_get(response=mock_resp):
            from deerflow.community.brave.tools import web_search_tool

            with pytest.raises(SearchUnavailable) as caught:
                await web_search_tool.ainvoke({"query": "test"})

        assert (caught.value.kind, caught.value.status) == ("unreadable", None)
        assert "company-private-text" not in str(caught.value)

    async def test_sends_correct_headers_and_params(self, mock_config_with_key):
        results = [{"title": "T", "url": "https://x.com", "description": "D"}]
        mock_resp = _make_brave_response(results)

        with _brave_get(response=mock_resp) as mock_get:
            from deerflow.community.brave.tools import web_search_tool

            await web_search_tool.ainvoke({"query": "hello world"})

            call_kwargs = mock_get.call_args
            headers = call_kwargs.kwargs["headers"]
            params = call_kwargs.kwargs["params"]

        assert headers["X-Subscription-Token"] == "test-brave-key"
        assert params["q"] == "hello world"
        assert params["count"] == 5

    @pytest.mark.parametrize(
        ("time_range", "expected_freshness"),
        [
            ("day", "pd"),
            ("week", "pw"),
            ("month", "pm"),
            ("year", "py"),
        ],
    )
    async def test_maps_time_range_to_freshness(self, mock_config_with_key, time_range: str, expected_freshness: str):
        results = [{"title": "T", "url": "https://x.com", "description": "D"}]
        mock_resp = _make_brave_response(results)

        with _brave_get(response=mock_resp) as mock_get:
            from deerflow.community.brave.tools import web_search_tool

            await web_search_tool.ainvoke({"query": "latest releases", "time_range": time_range})

            params = mock_get.call_args.kwargs["params"]

        assert params["freshness"] == expected_freshness

    async def test_omits_freshness_without_time_range(self, mock_config_with_key):
        results = [{"title": "T", "url": "https://x.com", "description": "D"}]
        mock_resp = _make_brave_response(results)

        with _brave_get(response=mock_resp) as mock_get:
            from deerflow.community.brave.tools import web_search_tool

            await web_search_tool.ainvoke({"query": "stable documentation"})

            params = mock_get.call_args.kwargs["params"]

        assert "freshness" not in params

    async def test_long_query_is_truncated_to_brave_limit(self, mock_config_with_key):
        results = [{"title": "T", "url": "https://x.com", "description": "D"}]
        mock_resp = _make_brave_response(results)

        with _brave_get(response=mock_resp) as mock_get:
            from deerflow.community.brave.tools import web_search_tool

            result = await web_search_tool.ainvoke({"query": "a" * 500})
            parsed = json.loads(result)
            params = mock_get.call_args.kwargs["params"]

        assert len(params["q"]) == 400
        assert parsed["query"] == "a" * 400

    async def test_uses_env_key_when_config_absent(self):
        with patch("deerflow.community.brave.tools.get_app_config") as mock:
            mock.return_value.get_tool_config.return_value = None
            with patch.dict("os.environ", {"BRAVE_SEARCH_API_KEY": "env-only-key"}, clear=True):
                results = [{"title": "T", "url": "https://x.com", "description": "D"}]
                mock_resp = _make_brave_response(results)

                with _brave_get(response=mock_resp) as mock_get:
                    from deerflow.community.brave.tools import web_search_tool

                    await web_search_tool.ainvoke({"query": "env key test"})
                    headers = mock_get.call_args.kwargs["headers"]

                assert headers["X-Subscription-Token"] == "env-only-key"

    async def test_partial_fields_in_result(self, mock_config_with_key):
        """Missing title/url/description should default to empty string."""
        results = [{}]
        mock_resp = _make_brave_response(results)

        with _brave_get(response=mock_resp):
            from deerflow.community.brave.tools import web_search_tool

            result = await web_search_tool.ainvoke({"query": "test"})
            parsed = json.loads(result)

        assert parsed["results"][0] == {"title": "", "url": "", "content": ""}


class TestSafePublicUrl:
    def test_https_public_hostname_passes(self):
        from deerflow.community.brave.tools import _safe_public_url

        assert _safe_public_url("https://example.com/i.jpg") == "https://example.com/i.jpg"

    def test_non_http_scheme_is_filtered(self):
        from deerflow.community.brave.tools import _safe_public_url

        assert _safe_public_url("file:///etc/passwd") == ""

    def test_localhost_is_filtered(self):
        from deerflow.community.brave.tools import _safe_public_url

        assert _safe_public_url("http://localhost/i.jpg") == ""

    def test_private_ip_is_filtered(self):
        from deerflow.community.brave.tools import _safe_public_url

        assert _safe_public_url("http://10.0.0.1/i.jpg") == ""

    def test_obfuscated_loopback_ip_is_filtered(self):
        from deerflow.community.brave.tools import _safe_public_url

        assert _safe_public_url("http://2130706433/i.jpg") == ""

    def test_malformed_ipv6_url_does_not_raise(self):
        from deerflow.community.brave.tools import _safe_public_url

        assert _safe_public_url("http://[::1/i.jpg") == ""

    def test_nat64_embedded_loopback_is_filtered(self):
        from deerflow.community.brave.tools import _safe_public_url

        assert _safe_public_url("http://[64:ff9b::127.0.0.1]/i.jpg") == ""

    def test_ipv4_compatible_embedded_private_is_filtered(self):
        from deerflow.community.brave.tools import _safe_public_url

        assert _safe_public_url("http://[::10.0.0.1]/i.jpg") == ""

    def test_ipv4_mapped_loopback_is_filtered(self):
        from deerflow.community.brave.tools import _safe_public_url

        assert _safe_public_url("http://[::ffff:127.0.0.1]/i.jpg") == ""

    def test_sixtofour_loopback_is_filtered(self):
        from deerflow.community.brave.tools import _safe_public_url

        assert _safe_public_url("http://[2002:7f00:1::]/i.jpg") == ""

    def test_global_ipv6_passes(self):
        from deerflow.community.brave.tools import _safe_public_url

        assert _safe_public_url("http://[2001:4860:4860::8888]/i.jpg") == "http://[2001:4860:4860::8888]/i.jpg"


class TestImageSearchTool:
    pytestmark = pytest.mark.anyio

    async def test_basic_image_search_returns_normalized_results(self, mock_config_with_key):
        results = [
            {
                "title": "Mountain",
                "url": "https://example.com/mountain-page",
                "source": "example.com",
                "thumbnail": {"src": "https://imgs.search.brave.com/thumb.jpg", "width": 500, "height": 320},
                "properties": {"url": "https://cdn.example.com/mountain.jpg", "width": 1920, "height": 1080},
            },
            {
                "title": "Forest",
                "url": "https://example.org/forest-page",
                "thumbnail": {"src": "https://imgs.search.brave.com/forest.jpg"},
                "properties": {"url": "https://cdn.example.org/forest.jpg"},
            },
        ]
        mock_resp = _make_brave_images_response(results)

        with _brave_get(response=mock_resp):
            from deerflow.community.brave.tools import image_search_tool

            result = await image_search_tool.ainvoke({"query": "mountain landscape"})
            parsed = json.loads(result)

        assert parsed["query"] == "mountain landscape"
        assert parsed["total_results"] == 2
        assert parsed["results"][0] == {
            "title": "Mountain",
            "image_url": "https://cdn.example.com/mountain.jpg",
            "thumbnail_url": "https://imgs.search.brave.com/thumb.jpg",
            "source_url": "https://example.com/mountain-page",
            "source": "example.com",
            "width": 1920,
            "height": 1080,
        }
        assert "usage_hint" in parsed

    async def test_image_search_sends_brave_image_params_from_config(self):
        with patch("deerflow.community.brave.tools.get_app_config") as mock:
            tool_config = MagicMock()
            tool_config.model_extra = {
                "api_key": "test-key",
                "max_results": "250",
                "country": "JP",
                "search_lang": "ja",
                "safesearch": "off",
                "spellcheck": False,
            }
            mock.return_value.get_tool_config.return_value = tool_config

            results = [
                {
                    "title": f"R{i}",
                    "url": f"https://example.com/{i}",
                    "thumbnail": {"src": f"https://imgs.search.brave.com/{i}.jpg"},
                    "properties": {"url": f"https://cdn.example.com/{i}.jpg"},
                }
                for i in range(250)
            ]

            with _brave_get(side_effect=_image_count_aware_get(results)) as mock_get:
                from deerflow.community.brave.tools import image_search_tool

                result = await image_search_tool.ainvoke({"query": "sakura", "max_results": 5})
                parsed = json.loads(result)
                call = mock_get.call_args
                params = call.kwargs["params"]

        assert call.args[0] == "https://api.search.brave.com/res/v1/images/search"
        assert params["q"] == "sakura"
        assert params["count"] == 200
        assert params["country"] == "JP"
        assert params["search_lang"] == "ja"
        assert params["safesearch"] == "off"
        assert params["spellcheck"] is False
        assert mock_get.call_count == 1
        assert parsed["total_results"] == 200

    async def test_image_search_filters_unsafe_image_urls_but_keeps_safe_thumbnail(self, mock_config_with_key):
        results = [
            {
                "title": "Unsafe original",
                "url": "http://localhost/page",
                "thumbnail": {"src": "https://imgs.search.brave.com/thumb.jpg"},
                "properties": {"url": "http://127.0.0.1/image.jpg"},
            },
            {
                "title": "Fully unsafe",
                "url": "http://10.0.0.1/page",
                "thumbnail": {"src": "http://0177.0.0.1/thumb.jpg"},
                "properties": {"url": "http://2130706433/image.jpg"},
            },
        ]

        with _brave_get(response=_make_brave_images_response(results)):
            from deerflow.community.brave.tools import image_search_tool

            result = await image_search_tool.ainvoke({"query": "unsafe"})
            parsed = json.loads(result)

        assert parsed["total_results"] == 1
        assert parsed["results"][0]["title"] == "Unsafe original"
        assert parsed["results"][0]["image_url"] == ""
        assert parsed["results"][0]["thumbnail_url"] == "https://imgs.search.brave.com/thumb.jpg"
        assert parsed["results"][0]["source_url"] == ""

    async def test_image_search_falls_back_when_only_one_image_url_is_present(self, mock_config_with_key):
        results = [
            {
                "title": "Only thumbnail",
                "thumbnail": {"src": "https://imgs.search.brave.com/only-thumb.jpg"},
                "properties": {},
            },
            {
                "title": "Only original",
                "thumbnail": {},
                "properties": {"url": "https://cdn.example.com/original.jpg"},
            },
        ]

        with _brave_get(response=_make_brave_images_response(results)):
            from deerflow.community.brave.tools import image_search_tool

            result = await image_search_tool.ainvoke({"query": "fallback"})
            parsed = json.loads(result)

        assert parsed["total_results"] == 2
        assert parsed["results"][0]["image_url"] == "https://imgs.search.brave.com/only-thumb.jpg"
        assert parsed["results"][0]["thumbnail_url"] == "https://imgs.search.brave.com/only-thumb.jpg"
        assert parsed["results"][1]["image_url"] == "https://cdn.example.com/original.jpg"
        assert parsed["results"][1]["thumbnail_url"] == "https://cdn.example.com/original.jpg"

    async def test_image_search_reports_thumbnail_dimensions_when_original_dropped(self, mock_config_with_key):
        """When only the thumbnail URL survives, width/height must describe it, not the dropped original."""
        results = [
            {
                "title": "Unsafe original with dims",
                "url": "https://example.com/page",
                "thumbnail": {"src": "https://imgs.search.brave.com/thumb.jpg", "width": 300, "height": 200},
                "properties": {"url": "http://127.0.0.1/image.jpg", "width": 1920, "height": 1080},
            },
        ]

        with _brave_get(response=_make_brave_images_response(results)):
            from deerflow.community.brave.tools import image_search_tool

            result = await image_search_tool.ainvoke({"query": "dims"})
            parsed = json.loads(result)

        assert parsed["total_results"] == 1
        entry = parsed["results"][0]
        assert entry["image_url"] == ""
        assert entry["thumbnail_url"] == "https://imgs.search.brave.com/thumb.jpg"
        assert entry["width"] == 300
        assert entry["height"] == 200

    async def test_image_search_empty_results_is_nothing_found(self, mock_config_with_key):
        with _brave_get(response=_make_brave_images_response([])):
            from deerflow.community.brave.tools import image_search_tool

            parsed = json.loads(await image_search_tool.ainvoke({"query": "nothing"}))

        assert parsed == {"query": "nothing", **NOTHING_FOUND}

    async def test_image_search_with_no_safe_url_is_nothing_found(self, mock_config_with_key):
        """Results whose every URL was screened out are an empty search, not a failure."""
        results = [{"title": "Unsafe", "thumbnail": {"src": "http://127.0.0.1/a.jpg"}, "properties": {"url": "http://10.0.0.1/b.jpg"}}]

        with _brave_get(response=_make_brave_images_response(results)):
            from deerflow.community.brave.tools import image_search_tool

            parsed = json.loads(await image_search_tool.ainvoke({"query": "unsafe"}))

        assert parsed == {"query": "unsafe", **NOTHING_FOUND}

    async def test_image_search_missing_api_key_is_misconfigured(self, mock_config_no_key):
        with patch.dict("os.environ", {}, clear=True):
            from deerflow.community.brave.tools import image_search_tool

            with pytest.raises(SearchUnavailable) as caught:
                await image_search_tool.ainvoke({"query": "test"})

        assert (caught.value.kind, caught.value.status) == ("misconfigured", "api_key")

    async def test_image_search_missing_api_key_logs_nothing_itself(self, mock_config_no_key, caplog):
        """The search guard writes the one line for a failure; the provider adds none, whichever tool it is."""
        with patch.dict("os.environ", {}, clear=True):
            from deerflow.community.brave.tools import image_search_tool, web_search_tool

            with caplog.at_level(logging.DEBUG):
                for search in (web_search_tool, image_search_tool, image_search_tool):
                    with pytest.raises(SearchUnavailable):
                        await search.ainvoke({"query": "q"})

        assert not [r for r in caplog.records if r.name.startswith("deerflow")]

    @pytest.mark.parametrize(("status_code", "kind"), [(403, "refused"), (429, "limit"), (502, "server")])
    async def test_image_search_http_error_is_unavailable_with_its_status_only(self, mock_config_with_key, status_code, kind):
        with _brave_get(response=_failed_response(status_code)):
            from deerflow.community.brave.tools import image_search_tool

            with pytest.raises(SearchUnavailable) as caught:
                await image_search_tool.ainvoke({"query": "test"})

        assert (caught.value.kind, caught.value.status) == (kind, status_code)
        assert "company-private-text" not in str(caught.value)

    async def test_image_search_network_failure_is_no_answer(self, mock_config_with_key):
        with _brave_get(side_effect=httpx.ConnectError(f"refused {_SEARCH_URL}")):
            from deerflow.community.brave.tools import image_search_tool

            with pytest.raises(SearchUnavailable) as caught:
                await image_search_tool.ainvoke({"query": "test"})

        assert (caught.value.kind, caught.value.status) == ("no_answer", None)
        assert "private-question" not in str(caught.value)

    async def test_image_search_unexpected_results_format_is_unreadable(self, mock_config_with_key):
        with _brave_get(response=_make_brave_images_response({"not": "a list"})):
            from deerflow.community.brave.tools import image_search_tool

            with pytest.raises(SearchUnavailable) as caught:
                await image_search_tool.ainvoke({"query": "test"})

        assert (caught.value.kind, caught.value.status) == ("unreadable", None)

    async def test_image_search_entries_without_objects_are_unreadable(self, mock_config_with_key):
        """A populated list holding no objects is malformed, not an empty search."""
        with _brave_get(response=_make_brave_images_response([None, "company-private-text", 7])):
            from deerflow.community.brave.tools import image_search_tool

            with pytest.raises(SearchUnavailable) as caught:
                await image_search_tool.ainvoke({"query": "test"})

        assert (caught.value.kind, caught.value.status) == ("unreadable", None)


@pytest.mark.anyio
@pytest.mark.parametrize("tool_name", ["web_search", "image_search"])
async def test_client_and_config_are_prepared_off_the_event_loop(tool_name):
    """Both tools run on the loop: the TLS-setting client and the config read must not."""
    from deerflow.community.brave import tools

    loop_thread = threading.get_ident()
    config_threads: list[int] = []
    client_threads: list[int] = []

    def load_config():
        config_threads.append(threading.get_ident())
        return SimpleNamespace(get_tool_config=lambda _: SimpleNamespace(model_extra={"api_key": "k"}))

    response = _make_brave_images_response([]) if tool_name == "image_search" else _make_brave_response([])
    client = MagicMock()
    client.__aenter__.return_value.get = AsyncMock(return_value=response)

    def build_client(**kwargs):
        client_threads.append(threading.get_ident())
        return client

    with patch.object(tools, "get_app_config", load_config), patch.object(tools.httpx, "AsyncClient", build_client):
        await getattr(tools, f"{tool_name}_tool").ainvoke({"query": "q"})

    assert len(config_threads) == 1 and config_threads[0] != loop_thread
    assert len(client_threads) == 1 and client_threads[0] != loop_thread


def test_package_exports_image_search_tool():
    from deerflow.community.brave import image_search_tool
    from deerflow.community.brave.tools import image_search_tool as direct_image_search_tool

    assert image_search_tool is direct_image_search_tool


def test_coerce_max_results_inf_falls_back_to_default():
    """A YAML `.inf` max_results must fall back to the default, not crash."""
    import deerflow.community.brave.tools as brave_mod

    assert brave_mod._coerce_max_results(float("inf")) == brave_mod._DEFAULT_MAX_RESULTS
