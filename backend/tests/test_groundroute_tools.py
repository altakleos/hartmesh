"""Unit tests for the GroundRoute community web search + fetch tools."""

import json
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from deerflow.community.search_guard import SearchUnavailable
from deerflow.community.web_fetch_outcome import FetchRefusal, describe_refusal


def _page_failure(url: str) -> str:
    return describe_refusal(url, FetchRefusal(scope="origin", error_type="no_results", reason="the page could not be read"))


def _status_error(status_code: int) -> MagicMock:
    """A reply whose ``raise_for_status`` raises, carrying the company's own text."""
    mock_resp = MagicMock()
    mock_resp.raise_for_status.side_effect = httpx.HTTPStatusError(
        f"{status_code} company-private-text",
        request=MagicMock(),
        response=MagicMock(status_code=status_code, text="company-private-text"),
    )
    return mock_resp


_STATUS_KINDS = [(401, "refused"), (403, "refused"), (402, "limit"), (429, "limit"), (500, "server"), (503, "server")]


@pytest.fixture
def mock_config_with_key():
    with patch("deerflow.community.groundroute.tools.get_app_config") as mock:
        tool_config = MagicMock()
        tool_config.model_extra = {"api_key": "test-gr-key", "max_results": 5}
        mock.return_value.get_tool_config.return_value = tool_config
        yield mock


@pytest.fixture
def mock_config_no_key():
    with patch("deerflow.community.groundroute.tools.get_app_config") as mock:
        tool_config = MagicMock()
        tool_config.model_extra = {}
        mock.return_value.get_tool_config.return_value = tool_config
        yield mock


def _make_search_response(payload: dict) -> MagicMock:
    mock_resp = MagicMock()
    mock_resp.json.return_value = payload
    mock_resp.raise_for_status = MagicMock()
    return mock_resp


def _patch_post(mock_resp: MagicMock):
    """Patch httpx.AsyncClient so the context-managed .post returns mock_resp."""
    patcher = patch("deerflow.community.groundroute.tools.httpx.AsyncClient")
    mock_client_cls = patcher.start()
    mock_client_cls.return_value.__aenter__.return_value.post = AsyncMock(return_value=mock_resp)
    return patcher, mock_client_cls


def _per_tool_config(**by_tool):
    """Build a get_app_config mock whose get_tool_config returns a distinct config per tool name."""
    configs = {}
    for tool_name, extra in by_tool.items():
        cfg = MagicMock()
        cfg.model_extra = extra
        configs[tool_name] = cfg
    app = MagicMock()
    app.get_tool_config.side_effect = lambda name: configs.get(name)
    return app


class TestResolveToolSettings:
    def test_returns_config_key_when_present(self):
        with patch("deerflow.community.groundroute.tools.get_app_config") as mock:
            tool_config = MagicMock()
            tool_config.model_extra = {"api_key": "from-config"}
            mock.return_value.get_tool_config.return_value = tool_config

            from deerflow.community.groundroute.tools import _resolve_tool_settings

            assert _resolve_tool_settings("web_search")[0] == "from-config"

    def test_falls_back_to_env_when_config_key_empty(self):
        with patch("deerflow.community.groundroute.tools.get_app_config") as mock:
            tool_config = MagicMock()
            tool_config.model_extra = {"api_key": "   "}
            mock.return_value.get_tool_config.return_value = tool_config
            with patch.dict("os.environ", {"GROUNDROUTE_API_KEY": "env-key"}, clear=True):
                from deerflow.community.groundroute.tools import _resolve_tool_settings

                assert _resolve_tool_settings("web_search")[0] == "env-key"

    def test_returns_none_when_no_key_anywhere(self):
        with patch("deerflow.community.groundroute.tools.get_app_config") as mock:
            mock.return_value.get_tool_config.return_value = None
            with patch.dict("os.environ", {}, clear=True):
                from deerflow.community.groundroute.tools import _resolve_tool_settings

                assert _resolve_tool_settings("web_search")[0] is None

    def test_reads_the_named_tools_config_block(self):
        """web_fetch must read the web_fetch block, not web_search (multi-engine flows)."""
        with patch("deerflow.community.groundroute.tools.get_app_config") as mock:
            mock.return_value = _per_tool_config(
                web_search={"api_key": "search-key"},
                web_fetch={"api_key": "fetch-key"},
            )
            from deerflow.community.groundroute.tools import _resolve_tool_settings

            assert _resolve_tool_settings("web_search")[0] == "search-key"
            assert _resolve_tool_settings("web_fetch")[0] == "fetch-key"


class TestWebSearchTool:
    @pytest.mark.anyio
    async def test_basic_search_returns_normalized_list_with_source_engine(self, mock_config_with_key):
        payload = {
            "request_id": "r1",
            "results": [
                {"url": "https://ex.com/a", "title": "A", "snippet": "s1", "source_engine": "serper"},
                {"url": "https://ex.com/b", "title": "B", "snippet": "s2", "source_engine": "exa"},
            ],
        }
        patcher, _ = _patch_post(_make_search_response(payload))
        try:
            from deerflow.community.groundroute.tools import web_search_tool

            result = await web_search_tool.ainvoke({"query": "vector databases"})
            parsed = json.loads(result)
        finally:
            patcher.stop()

        assert isinstance(parsed, list)
        assert len(parsed) == 2
        assert parsed[0] == {
            "title": "A",
            "url": "https://ex.com/a",
            "snippet": "s1",
            "source_engine": "serper",
        }
        assert {r["source_engine"] for r in parsed} == {"serper", "exa"}

    @pytest.mark.anyio
    async def test_uses_web_search_config_key(self):
        """web_search authenticates with the web_search config block's key."""
        with patch("deerflow.community.groundroute.tools.get_app_config") as mock:
            mock.return_value = _per_tool_config(
                web_search={"api_key": "search-key"},
                web_fetch={"api_key": "fetch-key"},
            )
            payload = {"results": [{"url": "u", "title": "t", "snippet": "s", "source_engine": "exa"}]}
            patcher, mock_client_cls = _patch_post(_make_search_response(payload))
            try:
                from deerflow.community.groundroute.tools import web_search_tool

                await web_search_tool.ainvoke({"query": "hello world"})
                call = mock_client_cls.return_value.__aenter__.return_value.post.call_args
            finally:
                patcher.stop()

        assert call.kwargs["headers"]["Authorization"] == "Bearer search-key"
        assert call.kwargs["json"]["query"] == "hello world"

    @pytest.mark.anyio
    async def test_agent_max_results_is_honored_over_config(self):
        """A caller-supplied max_results wins over the config value (not silently discarded)."""
        with patch("deerflow.community.groundroute.tools.get_app_config") as mock:
            tool_config = MagicMock()
            tool_config.model_extra = {"api_key": "k", "max_results": 5}
            mock.return_value.get_tool_config.return_value = tool_config
            payload = {"results": [{"url": "u", "title": "t", "snippet": "s", "source_engine": "exa"}]}
            patcher, mock_client_cls = _patch_post(_make_search_response(payload))
            try:
                from deerflow.community.groundroute.tools import web_search_tool

                await web_search_tool.ainvoke({"query": "test", "max_results": 20})
                body = mock_client_cls.return_value.__aenter__.return_value.post.call_args.kwargs["json"]
            finally:
                patcher.stop()

        assert body["max_results"] == 20

    @pytest.mark.anyio
    async def test_config_max_results_used_when_caller_omits(self, mock_config_with_key):
        """When the caller omits max_results, the configured value is used."""
        payload = {"results": [{"url": "u", "title": "t", "snippet": "s", "source_engine": "exa"}]}
        patcher, mock_client_cls = _patch_post(_make_search_response(payload))
        try:
            from deerflow.community.groundroute.tools import web_search_tool

            await web_search_tool.ainvoke({"query": "test"})
            body = mock_client_cls.return_value.__aenter__.return_value.post.call_args.kwargs["json"]
        finally:
            patcher.stop()

        assert body["max_results"] == 5

    @pytest.mark.anyio
    async def test_max_results_clamped_to_cap(self):
        with patch("deerflow.community.groundroute.tools.get_app_config") as mock:
            tool_config = MagicMock()
            tool_config.model_extra = {"api_key": "k", "max_results": "500"}
            mock.return_value.get_tool_config.return_value = tool_config
            payload = {"results": [{"url": "u", "title": "t", "snippet": "s", "source_engine": "exa"}]}
            patcher, mock_client_cls = _patch_post(_make_search_response(payload))
            try:
                from deerflow.community.groundroute.tools import web_search_tool

                await web_search_tool.ainvoke({"query": "test"})
                body = mock_client_cls.return_value.__aenter__.return_value.post.call_args.kwargs["json"]
            finally:
                patcher.stop()

        assert body["max_results"] == 50

    @pytest.mark.anyio
    async def test_empty_results_is_nothing_found(self, mock_config_with_key):
        patcher, _ = _patch_post(_make_search_response({"results": []}))
        try:
            from deerflow.community.groundroute.tools import web_search_tool

            parsed = json.loads(await web_search_tool.ainvoke({"query": "no results"}))
        finally:
            patcher.stop()

        assert parsed == []

    @pytest.mark.anyio
    async def test_missing_api_key_is_misconfigured(self, mock_config_no_key):
        with patch.dict("os.environ", {}, clear=True):
            from deerflow.community.groundroute.tools import web_search_tool

            with pytest.raises(SearchUnavailable) as caught:
                await web_search_tool.ainvoke({"query": "test"})

        assert (caught.value.kind, caught.value.status) == ("misconfigured", "api_key")

    @pytest.mark.anyio
    async def test_missing_api_key_logs_nothing_itself(self, mock_config_no_key, caplog):
        """The search guard writes the one line for a failure; the provider adds none."""
        with patch.dict("os.environ", {}, clear=True):
            from deerflow.community.groundroute.tools import web_fetch_tool, web_search_tool

            with caplog.at_level(logging.DEBUG):
                for call in (
                    web_search_tool.ainvoke({"query": "q1"}),
                    web_search_tool.ainvoke({"query": "q2"}),
                    web_fetch_tool.ainvoke({"url": "https://example.com"}),
                ):
                    with pytest.raises(SearchUnavailable):
                        await call

        assert not [r for r in caplog.records if r.name.startswith("deerflow")]

    @pytest.mark.anyio
    @pytest.mark.parametrize(("status_code", "kind"), _STATUS_KINDS)
    async def test_http_error_is_unavailable_with_its_status_only(self, mock_config_with_key, status_code, kind):
        patcher, _ = _patch_post(_status_error(status_code))
        try:
            from deerflow.community.groundroute.tools import web_search_tool

            with pytest.raises(SearchUnavailable) as caught:
                await web_search_tool.ainvoke({"query": "test"})
        finally:
            patcher.stop()

        error = caught.value
        assert (error.kind, error.status) == (kind, status_code)
        assert "company-private-text" not in str(error)
        assert error.__cause__ is None and error.__suppress_context__

    @pytest.mark.anyio
    @pytest.mark.parametrize("failure", [httpx.ConnectTimeout("timeout"), httpx.ReadTimeout("timeout"), httpx.ConnectError("refused company-private-text")])
    async def test_network_failure_is_no_answer_without_its_text(self, mock_config_with_key, failure):
        patcher, mock_client_cls = _patch_post(MagicMock())
        mock_client_cls.return_value.__aenter__.return_value.post.side_effect = failure
        try:
            from deerflow.community.groundroute.tools import web_search_tool

            with pytest.raises(SearchUnavailable) as caught:
                await web_search_tool.ainvoke({"query": "test"})
        finally:
            patcher.stop()

        error = caught.value
        assert (error.kind, error.status) == ("no_answer", None)
        assert "company-private-text" not in str(error)
        assert error.__cause__ is None and error.__suppress_context__

    @pytest.mark.anyio
    async def test_a_reply_that_is_not_json_is_unreadable(self, mock_config_with_key):
        mock_resp = MagicMock()
        mock_resp.json.side_effect = json.JSONDecodeError("company-private-text", "", 0)
        patcher, _ = _patch_post(mock_resp)
        try:
            from deerflow.community.groundroute.tools import web_search_tool

            with pytest.raises(SearchUnavailable) as caught:
                await web_search_tool.ainvoke({"query": "test"})
        finally:
            patcher.stop()

        assert (caught.value.kind, caught.value.status) == ("unreadable", None)
        assert "company-private-text" not in str(caught.value)

    @pytest.mark.anyio
    async def test_partial_fields_default_to_empty_string(self, mock_config_with_key):
        patcher, _ = _patch_post(_make_search_response({"results": [{}]}))
        try:
            from deerflow.community.groundroute.tools import web_search_tool

            parsed = json.loads(await web_search_tool.ainvoke({"query": "test"}))
        finally:
            patcher.stop()

        assert parsed[0] == {"title": "", "url": "", "snippet": "", "source_engine": ""}


class TestWebFetchTool:
    @pytest.mark.anyio
    async def test_fetch_returns_titled_content(self, mock_config_with_key):
        payload = {"results": [{"title": "Page", "content": "Body text", "url": "https://ex.com"}]}
        patcher, mock_client_cls = _patch_post(_make_search_response(payload))
        try:
            from deerflow.community.groundroute.tools import web_fetch_tool

            result = await web_fetch_tool.ainvoke({"url": "https://ex.com"})
            body = mock_client_cls.return_value.__aenter__.return_value.post.call_args.kwargs["json"]
        finally:
            patcher.stop()

        assert result == "# Page\n\nBody text"
        # web_fetch uses mode=page with the URL as the query.
        assert body["mode"] == "page"
        assert body["query"] == "https://ex.com"

    @pytest.mark.anyio
    async def test_fetch_uses_web_fetch_config_key(self):
        """web_fetch must authenticate with the web_fetch config block's key, not web_search's."""
        with patch("deerflow.community.groundroute.tools.get_app_config") as mock:
            mock.return_value = _per_tool_config(
                web_search={"api_key": "search-key"},
                web_fetch={"api_key": "fetch-key"},
            )
            payload = {"results": [{"title": "P", "content": "b", "url": "https://ex.com"}]}
            patcher, mock_client_cls = _patch_post(_make_search_response(payload))
            try:
                from deerflow.community.groundroute.tools import web_fetch_tool

                await web_fetch_tool.ainvoke({"url": "https://ex.com"})
                call = mock_client_cls.return_value.__aenter__.return_value.post.call_args
            finally:
                patcher.stop()

        assert call.kwargs["headers"]["Authorization"] == "Bearer fetch-key"

    @pytest.mark.anyio
    async def test_fetch_missing_key_is_misconfigured(self, mock_config_no_key):
        with patch.dict("os.environ", {}, clear=True):
            from deerflow.community.groundroute.tools import web_fetch_tool

            with pytest.raises(SearchUnavailable) as caught:
                await web_fetch_tool.ainvoke({"url": "https://ex.com"})

        assert (caught.value.kind, caught.value.status) == ("misconfigured", "api_key")

    @pytest.mark.anyio
    async def test_fetch_no_results_is_the_pages_failure(self, mock_config_with_key):
        patcher, _ = _patch_post(_make_search_response({"results": []}))
        try:
            from deerflow.community.groundroute.tools import web_fetch_tool

            result = await web_fetch_tool.ainvoke({"url": "https://ex.com"})
        finally:
            patcher.stop()

        assert result == _page_failure("https://ex.com")
        assert result.startswith("Error: could not fetch https://ex.com")

    @pytest.mark.anyio
    @pytest.mark.parametrize("entry", [{"title": "Page"}, {"title": "Page", "content": "", "snippet": ""}, {"title": "Page", "content": "   "}])
    async def test_fetch_a_page_with_no_readable_text_is_the_pages_failure(self, mock_config_with_key, entry):
        patcher, _ = _patch_post(_make_search_response({"results": [entry]}))
        try:
            from deerflow.community.groundroute.tools import web_fetch_tool

            result = await web_fetch_tool.ainvoke({"url": "https://ex.com"})
        finally:
            patcher.stop()

        assert result == _page_failure("https://ex.com")

    @pytest.mark.anyio
    @pytest.mark.parametrize(("status_code", "kind"), _STATUS_KINDS)
    async def test_fetch_http_error_is_unavailable_with_its_status_only(self, mock_config_with_key, status_code, kind):
        patcher, _ = _patch_post(_status_error(status_code))
        try:
            from deerflow.community.groundroute.tools import web_fetch_tool

            with pytest.raises(SearchUnavailable) as caught:
                await web_fetch_tool.ainvoke({"url": "https://ex.com"})
        finally:
            patcher.stop()

        assert (caught.value.kind, caught.value.status) == (kind, status_code)
        assert "company-private-text" not in str(caught.value)

    @pytest.mark.anyio
    async def test_fetch_network_failure_is_no_answer_without_its_text(self, mock_config_with_key):
        patcher, mock_client_cls = _patch_post(MagicMock())
        mock_client_cls.return_value.__aenter__.return_value.post.side_effect = httpx.ConnectError("refused company-private-text")
        try:
            from deerflow.community.groundroute.tools import web_fetch_tool

            with pytest.raises(SearchUnavailable) as caught:
                await web_fetch_tool.ainvoke({"url": "https://ex.com"})
        finally:
            patcher.stop()

        assert (caught.value.kind, caught.value.status) == ("no_answer", None)
        assert "company-private-text" not in str(caught.value)


def test_coerce_max_results_inf_falls_back_to_default():
    """A YAML `.inf` max_results must fall back to the default, not crash."""
    import deerflow.community.groundroute.tools as groundroute_mod

    assert groundroute_mod._coerce_max_results(float("inf")) == groundroute_mod._DEFAULT_MAX_RESULTS
