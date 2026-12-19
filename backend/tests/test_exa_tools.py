"""Unit tests for the Exa community tools.

The tools run Exa's own async SDK client over its real HTTP stack; only the
network underneath is replaced, so the request each tool sends and the way each
failure is read are the real ones.
"""

import json
import logging
from unittest.mock import MagicMock, patch

import httpx
import pytest
from support.search_standin import LEAK, failure_body

from deerflow.community.search_guard import SearchUnavailable
from deerflow.community.web_fetch_outcome import FetchRefusal, describe_refusal

pytestmark = pytest.mark.anyio

PAGE_UNREADABLE = FetchRefusal(scope="origin", error_type="unsupported", reason="the page could not be read")


class _Network:
    """The network under Exa's HTTP client: records each request and answers as told."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.body: object = {"results": [], "requestId": "req"}
        self.raw: bytes | None = None
        self.error: Exception | None = None

    def payload(self, index: int = -1) -> dict:
        return json.loads(self.requests[index].content)

    def answer(self, request: httpx.Request) -> httpx.Response:
        if self.error is not None:
            raise self.error
        if self.raw is not None:
            return httpx.Response(self.status, content=self.raw, headers={"content-type": "text/html"}, request=request)
        return httpx.Response(self.status, json=self.body, request=request)


@pytest.fixture
def network(monkeypatch):
    net = _Network()

    async def handle_async_request(self, request):
        net.requests.append(request)
        return net.answer(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async_request)
    return net


@pytest.fixture
def closed_clients(monkeypatch):
    """The HTTP clients that were opened and the ones that were closed."""
    opened: list[httpx.AsyncClient] = []
    closed: list[httpx.AsyncClient] = []
    original_init = httpx.AsyncClient.__init__
    original_aclose = httpx.AsyncClient.aclose

    def init(self, *args, **kwargs):
        opened.append(self)
        original_init(self, *args, **kwargs)

    async def aclose(self):
        closed.append(self)
        await original_aclose(self)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", init)
    monkeypatch.setattr(httpx.AsyncClient, "aclose", aclose)
    return opened, closed


@pytest.fixture
def mock_app_config():
    """Mock the app config to return tool configurations."""
    with patch("deerflow.community.exa.tools.get_app_config") as mock_config:
        tool_config = MagicMock()
        tool_config.model_extra = {
            "max_results": 5,
            "search_type": "auto",
            "contents_max_characters": 1000,
            "api_key": "test-api-key",
        }
        mock_config.return_value.get_tool_config.return_value = tool_config
        yield mock_config


def _hit(title, url, highlights):
    return {"id": url, "title": title, "url": url, "highlights": highlights}


class TestWebSearchTool:
    async def test_basic_search(self, mock_app_config, network):
        """Test basic web search returns normalized results."""
        network.body = {
            "requestId": "req",
            "results": [
                _hit("Test Title 1", "https://example.com/1", ["This is a highlight about the topic."]),
                _hit("Test Title 2", "https://example.com/2", ["First highlight.", "Second highlight."]),
            ],
        }

        from deerflow.community.exa.tools import web_search_tool

        result = await web_search_tool.ainvoke({"query": "test query"})
        parsed = json.loads(result)

        assert len(parsed) == 2
        assert parsed[0]["title"] == "Test Title 1"
        assert parsed[0]["url"] == "https://example.com/1"
        assert parsed[0]["snippet"] == "This is a highlight about the topic."
        assert parsed[1]["snippet"] == "First highlight.\nSecond highlight."

        (request,) = network.requests
        assert str(request.url) == "https://api.exa.ai/search"
        assert request.headers["x-api-key"] == "test-api-key"
        assert network.payload() == {
            "query": "test query",
            "type": "auto",
            "numResults": 5,
            "contents": {"highlights": {"maxCharacters": 1000}},
        }

    async def test_search_with_custom_config(self, network):
        """Test search respects custom configuration values."""
        with patch("deerflow.community.exa.tools.get_app_config") as mock_config:
            tool_config = MagicMock()
            tool_config.model_extra = {
                "max_results": 10,
                "search_type": "neural",
                "contents_max_characters": 2000,
                "api_key": "test-key",
            }
            mock_config.return_value.get_tool_config.return_value = tool_config

            from deerflow.community.exa.tools import web_search_tool

            await web_search_tool.ainvoke({"query": "neural search"})

        assert network.payload() == {
            "query": "neural search",
            "type": "neural",
            "numResults": 10,
            "contents": {"highlights": {"maxCharacters": 2000}},
        }

    async def test_search_with_no_highlights(self, mock_app_config, network):
        """Test search handles results with no highlights."""
        network.body = {"requestId": "req", "results": [{"title": "No Highlights", "url": "https://example.com/empty", "id": "x"}]}

        from deerflow.community.exa.tools import web_search_tool

        result = await web_search_tool.ainvoke({"query": "test"})
        parsed = json.loads(result)

        assert parsed[0]["snippet"] == ""

    async def test_search_empty_results(self, mock_app_config, network):
        """Nothing found is Exa's own empty list, not a failure."""
        from deerflow.community.exa.tools import web_search_tool

        result = await web_search_tool.ainvoke({"query": "nothing"})

        assert json.loads(result) == []

    @pytest.mark.parametrize(
        ("status", "kind"),
        [(401, "refused"), (403, "refused"), (402, "limit"), (429, "limit"), (400, "server"), (500, "server"), (503, "server")],
    )
    async def test_search_failure_is_its_status_and_nothing_the_company_wrote(self, mock_app_config, network, caplog, status, kind):
        """A refused key, a used-up budget and a failing service read differently, by status alone."""
        network.status = status
        network.body = failure_body()
        caplog.set_level(logging.DEBUG)

        from deerflow.community.exa.tools import web_search_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_search_tool.ainvoke({"query": "error"})

        assert (raised.value.kind, raised.value.status) == (kind, status)
        assert raised.value.__cause__ is None and (raised.value.__context__ is None or raised.value.__suppress_context__)
        for secret in LEAK:
            assert secret not in repr(raised.value) and secret not in caplog.text
        assert not [record for record in caplog.records if record.levelno >= logging.WARNING]

    async def test_search_that_gets_no_answer_says_so(self, mock_app_config, network):
        network.error = httpx.ConnectError(f"{LEAK[0]}: connection refused")

        from deerflow.community.exa.tools import web_search_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_search_tool.ainvoke({"query": "q"})

        assert (raised.value.kind, raised.value.status) == ("no_answer", None)
        assert LEAK[0] not in repr(raised.value)

    @pytest.mark.parametrize(
        "reply",
        [
            pytest.param({"raw": b"<html>not json</html>"}, id="html"),
            pytest.param({"body": []}, id="list"),
            pytest.param({"body": {}}, id="no-results-field"),
            pytest.param({"body": {"results": None}}, id="null-results"),
            pytest.param({"body": {"results": ["not an object"]}}, id="results-not-objects"),
        ],
    )
    async def test_search_reply_that_cannot_be_read_is_unreadable(self, mock_app_config, network, reply):
        network.raw = reply.get("raw")
        network.body = reply.get("body")

        from deerflow.community.exa.tools import web_search_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_search_tool.ainvoke({"query": "q"})

        assert (raised.value.kind, raised.value.status) == ("unreadable", None)

    async def test_search_without_a_key_is_misconfigured_and_sends_nothing(self, network, monkeypatch):
        monkeypatch.delenv("EXA_API_KEY", raising=False)
        with patch("deerflow.community.exa.tools.get_app_config") as mock_config:
            mock_config.return_value.get_tool_config.return_value = MagicMock(model_extra={})

            from deerflow.community.exa.tools import web_search_tool

            with pytest.raises(SearchUnavailable) as raised:
                await web_search_tool.ainvoke({"query": "q"})

        assert (raised.value.kind, raised.value.status) == ("misconfigured", "api_key")
        assert network.requests == []

    async def test_search_with_a_search_type_that_is_not_text_is_misconfigured_and_sends_nothing(self, mock_app_config, network):
        mock_app_config.return_value.get_tool_config.return_value.model_extra["search_type"] = 5

        from deerflow.community.exa.tools import web_search_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_search_tool.ainvoke({"query": "q"})

        assert (raised.value.kind, raised.value.status) == ("misconfigured", "search_type")
        assert network.requests == []

    @pytest.mark.parametrize(("configured", "sent"), [("keyword", "keyword"), ("deep", "deep"), (None, None)])
    async def test_search_type_reaches_exa_as_configured_and_a_blank_one_is_left_out(self, mock_app_config, network, configured, sent):
        """Exa decides which types it knows (the example config also names ``keyword``); a blank entry uses its default."""
        mock_app_config.return_value.get_tool_config.return_value.model_extra["search_type"] = configured

        from deerflow.community.exa.tools import web_search_tool

        await web_search_tool.ainvoke({"query": "q"})

        assert network.payload().get("type") == sent

    @pytest.mark.parametrize("failing", [False, True])
    async def test_search_closes_the_client_it_opened(self, mock_app_config, network, closed_clients, failing):
        opened, closed = closed_clients
        network.status = 500 if failing else 200

        from deerflow.community.exa.tools import web_search_tool

        if failing:
            with pytest.raises(SearchUnavailable):
                await web_search_tool.ainvoke({"query": "q"})
        else:
            await web_search_tool.ainvoke({"query": "q"})

        assert len(opened) == 1 and closed == opened

    async def test_search_accepts_env_var_string_limits(self, network):
        """``$VAR`` config references resolve to strings; exa-py rejects a string num_results."""
        with patch("deerflow.community.exa.tools.get_app_config") as mock_config:
            tool_config = MagicMock()
            tool_config.model_extra = {"max_results": "10", "contents_max_characters": "2000", "api_key": "test-key"}
            mock_config.return_value.get_tool_config.return_value = tool_config

            from deerflow.community.exa.tools import web_search_tool

            result = await web_search_tool.ainvoke({"query": "test query"})

        assert json.loads(result) == []
        assert network.payload()["numResults"] == 10
        assert network.payload()["contents"] == {"highlights": {"maxCharacters": 2000}}

    @pytest.mark.parametrize("raw", [None, "", "many", "3.5", 3.5, 10.0, True, False, 0, -2, "-2"])
    async def test_search_invalid_limits_fall_back_to_defaults(self, network, raw):
        """An unusable value warns and keeps the default instead of failing the search."""
        with patch("deerflow.community.exa.tools.get_app_config") as mock_config:
            tool_config = MagicMock()
            tool_config.model_extra = {"max_results": raw, "contents_max_characters": raw, "api_key": "test-key"}
            mock_config.return_value.get_tool_config.return_value = tool_config

            from deerflow.community.exa.tools import web_search_tool

            result = await web_search_tool.ainvoke({"query": "test query"})

        assert json.loads(result) == []
        assert network.payload() == {
            "query": "test query",
            "type": "auto",
            "numResults": 5,
            "contents": {"highlights": {"maxCharacters": 1000}},
        }


def _contents(title, text, url="https://example.com"):
    return {"requestId": "req", "results": [{"id": url, "url": url, "title": title, "text": text}], "statuses": [{"id": url, "status": "success", "source": "cached"}]}


class TestWebFetchTool:
    @pytest.mark.parametrize("base_url", [None, "https://api.exa.ai", "https://API.EXA.AI:443/", "https://api.exa.ai/v1"])
    async def test_hosted_fetch_refuses_private_target_before_delegation(self, mock_app_config, network, caplog, monkeypatch, base_url):
        from deerflow.community.exa.tools import web_fetch_tool

        mock_app_config.return_value.get_tool_config.return_value.model_extra["base_url"] = base_url
        monkeypatch.delenv("EXA_BASE_URL", raising=False)
        caplog.set_level(logging.DEBUG, logger="deerflow.community.exa")
        marker = "private-fetch-marker"
        with patch("socket.getaddrinfo") as lookup:
            output = await web_fetch_tool.ainvoke({"url": f"https://127.0.0.1/{marker}"})

        assert network.requests == []
        lookup.assert_not_called()
        assert output.startswith("Error:")
        assert marker not in output and marker not in caplog.text

    async def test_hosted_fetch_delegates_public_target_unchanged_without_dns(self, mock_app_config, network, monkeypatch):
        from deerflow.community.exa.tools import web_fetch_tool

        target = "https://docs.example/articles%2Freport?lang=en&a=1&a=2"
        monkeypatch.delenv("EXA_BASE_URL", raising=False)
        with patch("socket.getaddrinfo") as lookup:
            output = await web_fetch_tool.ainvoke({"url": target})

        # Exa answered and had no page: the page's failure, in fixed words.
        assert output == describe_refusal(target, PAGE_UNREADABLE)
        (request,) = network.requests
        assert str(request.url) == "https://api.exa.ai/contents"
        assert network.payload()["urls"] == [target]
        lookup.assert_not_called()

    async def test_basic_fetch(self, mock_app_config, network):
        """Test basic web fetch returns formatted content."""
        network.body = _contents("Fetched Page", "This is the page content.")

        from deerflow.community.exa.tools import web_fetch_tool

        result = await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert result == "# Fetched Page\n\nThis is the page content."
        assert network.payload() == {"urls": ["https://example.com"], "text": {"maxCharacters": 4096}}

    async def test_fetch_no_title(self, mock_app_config, network):
        """Test fetch with missing title uses 'Untitled'."""
        network.body = _contents(None, "Content without title.")

        from deerflow.community.exa.tools import web_fetch_tool

        result = await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert result.startswith("# Untitled\n\n")

    @pytest.mark.parametrize(
        "body",
        [
            pytest.param({"requestId": "req", "results": [], "statuses": [{"id": "https://example.com/404", "status": "error", "source": "cached"}]}, id="status-error"),
            pytest.param({"requestId": "req", "results": []}, id="no-results"),
            pytest.param(_contents("Empty", ""), id="no-text"),
            pytest.param(_contents("Blank", "  \n "), id="blank-text"),
        ],
    )
    async def test_fetch_of_a_page_exa_could_not_read_says_so_in_fixed_words(self, mock_app_config, network, body):
        """The page's failure is not Exa's: it reads as a refused address, not as an outage."""
        network.body = body

        from deerflow.community.exa.tools import web_fetch_tool

        result = await web_fetch_tool.ainvoke({"url": "https://example.com/404"})

        assert result == describe_refusal("https://example.com/404", PAGE_UNREADABLE)

    @pytest.mark.parametrize(("status", "kind"), [(401, "refused"), (402, "limit"), (429, "limit"), (500, "server")])
    async def test_fetch_failure_of_exa_is_its_status_and_nothing_the_company_wrote(self, mock_app_config, network, caplog, status, kind):
        network.status = status
        network.body = failure_body()
        caplog.set_level(logging.DEBUG)

        from deerflow.community.exa.tools import web_fetch_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert (raised.value.kind, raised.value.status) == (kind, status)
        for secret in LEAK:
            assert secret not in repr(raised.value) and secret not in caplog.text
        assert not [record for record in caplog.records if record.levelno >= logging.WARNING]

    async def test_fetch_reply_that_cannot_be_read_is_unreadable(self, mock_app_config, network):
        network.raw = b"<html>not json</html>"

        from deerflow.community.exa.tools import web_fetch_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert (raised.value.kind, raised.value.status) == ("unreadable", None)

    async def test_fetch_reads_web_fetch_config(self, network):
        """Test that web_fetch_tool reads 'web_fetch' config, not 'web_search'."""
        with patch("deerflow.community.exa.tools.get_app_config") as mock_config:
            tool_config = MagicMock()
            tool_config.model_extra = {"api_key": "exa-fetch-key"}
            mock_config.return_value.get_tool_config.return_value = tool_config
            network.body = _contents("Page", "Content.")

            from deerflow.community.exa.tools import web_fetch_tool

            await web_fetch_tool.ainvoke({"url": "https://example.com"})

            mock_config.return_value.get_tool_config.assert_any_call("web_fetch")

    async def test_fetch_uses_independent_api_key(self, network):
        """Test mixed-provider config: web_fetch uses its own api_key, not web_search's."""
        with patch("deerflow.community.exa.tools.get_app_config") as mock_config:
            fetch_config = MagicMock()
            fetch_config.model_extra = {"api_key": "exa-fetch-key"}

            def get_tool_config(name):
                if name == "web_fetch":
                    return fetch_config
                return None

            mock_config.return_value.get_tool_config.side_effect = get_tool_config
            network.body = _contents("Page", "Content.")

            from deerflow.community.exa.tools import web_fetch_tool

            await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert [request.headers["x-api-key"] for request in network.requests] == ["exa-fetch-key"]

    async def test_fetch_truncates_long_content(self, mock_app_config, network):
        """Test fetch truncates content to 4096 characters."""
        network.body = _contents("Long Page", "x" * 5000)

        from deerflow.community.exa.tools import web_fetch_tool

        result = await web_fetch_tool.ainvoke({"url": "https://example.com"})

        # "# Long Page\n\n" is 14 chars, content truncated to 4096
        content_after_header = result.split("\n\n", 1)[1]
        assert len(content_after_header) == 4096

    async def test_fetch_closes_the_client_it_opened(self, mock_app_config, network, closed_clients):
        opened, closed = closed_clients
        network.body = _contents("Page", "Content.")

        from deerflow.community.exa.tools import web_fetch_tool

        await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert len(opened) == 1 and closed == opened


@pytest.fixture(autouse=True)
def _no_exa_base_url_env(monkeypatch):
    monkeypatch.delenv("EXA_BASE_URL", raising=False)


def _patch_tool_config(extra):
    patcher = patch("deerflow.community.exa.tools.get_app_config")
    mock_config = patcher.start()
    tool_config = MagicMock()
    tool_config.model_extra = extra
    mock_config.return_value.get_tool_config.return_value = tool_config
    return patcher


class TestBaseUrl:
    async def _search(self, extra):
        patcher = _patch_tool_config(extra)
        try:
            from deerflow.community.exa.tools import web_search_tool

            return await web_search_tool.ainvoke({"query": "q"})
        finally:
            patcher.stop()

    async def test_default_endpoint_when_unset(self, network):
        result = await self._search({"api_key": "k"})
        assert result == "[]"
        assert [str(request.url) for request in network.requests] == ["https://api.exa.ai/search"]
        assert network.requests[0].headers["x-api-key"] == "k"

    async def test_tool_base_url_is_passed_to_sdk_without_trailing_slash(self, network, monkeypatch):
        monkeypatch.setenv("EXA_BASE_URL", "https://env.example")
        result = await self._search({"api_key": "k", "base_url": "  https://exa-compatible.example/api/  "})
        assert result == "[]"
        assert [str(request.url) for request in network.requests] == ["https://exa-compatible.example/api/search"]

    @pytest.mark.parametrize("raw", [None, "", "   ", 123])
    async def test_env_base_url_is_used_when_tool_value_missing(self, network, monkeypatch, raw):
        monkeypatch.setenv("EXA_BASE_URL", "https://env.example/")
        extra = {"api_key": "k"} if raw is None else {"api_key": "k", "base_url": raw}
        result = await self._search(extra)
        assert result == "[]"
        assert [str(request.url) for request in network.requests] == ["https://env.example/search"]

    @pytest.mark.parametrize(
        "raw",
        ["api.example.com", "ftp://api.example.com", "https://", "https://api.example.com?x=1", "https://api.example.com/#", "https://api.example.com:99999"],
    )
    async def test_invalid_base_url_is_misconfigured_without_the_value(self, network, raw):
        with pytest.raises(SearchUnavailable) as raised:
            await self._search({"api_key": "k", "base_url": raw})
        assert (raised.value.kind, raised.value.status) == ("misconfigured", "base_url")
        assert raw not in repr(raised.value)
        assert network.requests == []

    async def _fetch(self, extra, *, target="https://example.com"):
        patcher = _patch_tool_config(extra)
        try:
            from deerflow.community.exa.tools import web_fetch_tool

            return await web_fetch_tool.ainvoke({"url": target})
        finally:
            patcher.stop()

    async def test_fetch_refuses_private_backend_without_isolation_confirmation(self, network):
        with pytest.raises(SearchUnavailable) as raised:
            await self._fetch({"api_key": "k", "base_url": "http://127.0.0.1:8080"})
        assert (raised.value.kind, raised.value.status) == ("misconfigured", "base_url/network_isolation_confirmed")
        assert network.requests == []

    async def test_fetch_allows_private_backend_with_isolation_confirmed(self, network):
        network.body = _contents("Page", "Body", url="https://192.0.2.7/manual")
        target = "https://192.0.2.7/manual"
        result = await self._fetch({"api_key": "k", "base_url": "http://127.0.0.1:8080", "network_isolation_confirmed": "true"}, target=target)
        assert result == "# Page\n\nBody"
        assert [str(request.url) for request in network.requests] == ["http://127.0.0.1:8080/contents"]
        assert network.payload()["urls"] == [target]

    async def test_fetch_allows_public_backend(self, network):
        network.body = _contents("Page", "Body")
        result = await self._fetch({"api_key": "k", "base_url": "https://93.184.216.34"})
        assert result == "# Page\n\nBody"
        assert [str(request.url) for request in network.requests] == ["https://93.184.216.34/contents"]
