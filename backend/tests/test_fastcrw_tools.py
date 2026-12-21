"""Unit tests for the fastCRW community tools.

The tools run the Firecrawl SDK's async client over its real HTTP stack; only
the network underneath is replaced, so the request each tool sends and the way
each failure is read are the real ones.
"""

import ipaddress
import json
import logging
from unittest.mock import MagicMock, patch

import httpx
import pytest
from support.search_standin import LEAK, failure_body

from deerflow.community.search_guard import SearchUnavailable
from deerflow.community.web_fetch_outcome import FetchRefusal, describe_refusal

pytestmark = pytest.mark.anyio

PAGE_EMPTY = FetchRefusal(scope="origin", error_type="unsupported", reason="the page had no readable text")
SITE_REFUSED = FetchRefusal(scope="origin", error_type="permission", reason="this site refuses automated readers")


class _Network:
    """The network under the SDK's HTTP client: records each request and answers as told."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.status = 200
        self.body: object = {"success": True, "data": {}}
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


@pytest.fixture(autouse=True)
def _no_provider_environment(monkeypatch):
    for name in ("CRW_API_KEY", "CRW_API_URL", "FIRECRAWL_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def app_config():
    with patch("deerflow.community.fastcrw.tools.get_app_config") as mock_get_app_config:
        yield mock_get_app_config


def _entry(**extra):
    entry = MagicMock()
    entry.model_extra = extra
    return entry


@pytest.fixture
def clients(monkeypatch):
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
def public_dns():
    """Keep tool calls offline while exercising the real URL safety check."""
    with patch(
        "deerflow.community.url_safety.resolve_host_addresses",
        return_value=[ipaddress.ip_address("93.184.216.34")],
    ):
        yield


def _found(*results):
    return {"success": True, "data": {"web": list(results)}}


def _scraped(markdown, title="Fetched Page"):
    return {"success": True, "data": {"markdown": markdown, "metadata": {"title": title}}}


class TestWebSearchTool:
    async def test_custom_service_prefix_is_kept(self, app_config, network):
        from deerflow.community.fastcrw.tools import web_search_tool

        app_config.return_value.get_tool_config.return_value = _entry(api_key="example-key", base_url="https://example.org/crawler")
        network.body = _found({"title": "Result", "url": "https://example.com"})
        await web_search_tool.ainvoke({"query": "test query"})
        assert str(network.requests[0].url) == "https://example.org/crawler/v2/search"

    async def test_search_uses_web_search_config(self, app_config, network):
        app_config.return_value.get_tool_config.return_value = _entry(api_key="fastcrw-search-key", max_results=7)
        network.body = _found({"title": "Result", "url": "https://example.com", "description": "Snippet"})

        from deerflow.community.fastcrw.tools import web_search_tool

        result = await web_search_tool.ainvoke({"query": "test query"})

        assert json.loads(result) == [
            {
                "title": "Result",
                "url": "https://example.com",
                "snippet": "Snippet",
            }
        ]
        app_config.return_value.get_tool_config.assert_called_with("web_search")
        (request,) = network.requests
        assert str(request.url) == "https://api.fastcrw.com/firecrawl/v2/search"
        assert request.headers["authorization"] == "Bearer fastcrw-search-key"
        assert network.payload()["query"] == "test query"
        assert network.payload()["limit"] == 7

    async def test_search_falls_back_to_env_and_default_max_results(self, app_config, network, monkeypatch):
        monkeypatch.setenv("CRW_API_KEY", "env-key")
        monkeypatch.setenv("CRW_API_URL", "http://self-hosted:3000")
        app_config.return_value.get_tool_config.return_value = None
        network.body = _found()

        from deerflow.community.fastcrw.tools import web_search_tool

        result = await web_search_tool.ainvoke({"query": "q"})

        assert result == "[]"
        (request,) = network.requests
        assert str(request.url) == "http://self-hosted:3000/v2/search"
        assert request.headers["authorization"] == "Bearer env-key"
        assert network.payload()["limit"] == 5

    async def test_search_nothing_found_is_the_empty_list(self, app_config, network):
        app_config.return_value.get_tool_config.return_value = None
        network.body = _found()

        from deerflow.community.fastcrw.tools import web_search_tool

        assert json.loads(await web_search_tool.ainvoke({"query": "nothing"})) == []

    @pytest.mark.parametrize(
        ("status", "kind"),
        [(401, "refused"), (403, "refused"), (402, "limit"), (429, "limit"), (408, "no_answer"), (400, "server"), (500, "server"), (503, "server")],
    )
    async def test_search_failure_is_its_status_and_nothing_the_company_wrote(self, app_config, network, caplog, status, kind):
        """A refused key, a used-up plan and a failing service read differently, by status alone."""
        app_config.return_value.get_tool_config.return_value = None
        network.status = status
        network.body = failure_body()
        caplog.set_level(logging.DEBUG)

        from deerflow.community.fastcrw.tools import web_search_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_search_tool.ainvoke({"query": "q"})

        assert (raised.value.kind, raised.value.status) == (kind, status)
        assert raised.value.__cause__ is None and raised.value.__suppress_context__
        for secret in LEAK:
            assert secret not in repr(raised.value) and secret not in caplog.text
        assert not [record for record in caplog.records if record.levelno >= logging.WARNING]

    async def test_search_that_gets_no_answer_says_so(self, app_config, network):
        app_config.return_value.get_tool_config.return_value = None
        network.error = httpx.ConnectError(f"{LEAK[0]}: connection refused")

        from deerflow.community.fastcrw.tools import web_search_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_search_tool.ainvoke({"query": "q"})

        assert (raised.value.kind, raised.value.status) == ("no_answer", None)
        assert LEAK[0] not in repr(raised.value)

    @pytest.mark.parametrize(
        "reply",
        [
            pytest.param({"raw": b"<html>not json</html>"}, id="html"),
            pytest.param({"body": [1]}, id="list"),
            pytest.param({"body": _found({"title": "no address"})}, id="result-without-url"),
        ],
    )
    async def test_search_reply_that_cannot_be_read_is_unreadable(self, app_config, network, reply):
        app_config.return_value.get_tool_config.return_value = None
        network.raw = reply.get("raw")
        network.body = reply.get("body")

        from deerflow.community.fastcrw.tools import web_search_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_search_tool.ainvoke({"query": "q"})

        assert (raised.value.kind, raised.value.status) == ("unreadable", None)

    async def test_search_the_company_calls_failed_without_a_status_is_a_server_failure(self, app_config, network):
        app_config.return_value.get_tool_config.return_value = None
        network.body = {"success": False, "error": failure_body()["error"]}

        from deerflow.community.fastcrw.tools import web_search_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_search_tool.ainvoke({"query": "q"})

        assert (raised.value.kind, raised.value.status) == ("server", None)
        assert LEAK[0] not in repr(raised.value)

    @pytest.mark.parametrize("failing", [False, True])
    async def test_search_closes_the_client_it_opened(self, app_config, network, clients, failing):
        opened, closed = clients
        app_config.return_value.get_tool_config.return_value = None
        network.status = 500 if failing else 200
        network.body = failure_body() if failing else _found()

        from deerflow.community.fastcrw.tools import web_search_tool

        if failing:
            with pytest.raises(SearchUnavailable):
                await web_search_tool.ainvoke({"query": "q"})
        else:
            await web_search_tool.ainvoke({"query": "q"})

        assert opened and set(closed) == set(opened)


class TestWebFetchTool:
    @pytest.fixture(autouse=True)
    def _backend_isolation_confirmed(self):
        """Assume the delegated backend's egress is isolated for these tests.

        These tests exercise fetch behavior, not backend isolation; the
        fail-closed backend guard is covered in TestFastcrwBackendIsolation.
        """
        with patch("deerflow.community.fastcrw.tools._validate_backend_base_url", return_value=None):
            yield

    @pytest.mark.usefixtures("public_dns")
    async def test_fetch_uses_web_fetch_config(self, app_config, network):
        fetch_config = _entry(api_key="fastcrw-fetch-key", base_url="http://localhost:3000")

        def get_tool_config(name):
            if name == "web_fetch":
                return fetch_config
            return None

        app_config.return_value.get_tool_config.side_effect = get_tool_config
        network.body = _scraped("Fetched markdown")

        from deerflow.community.fastcrw.tools import web_fetch_tool

        result = await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert result == "# Fetched Page\n\nFetched markdown"
        app_config.return_value.get_tool_config.assert_any_call("web_fetch")
        (request,) = network.requests
        assert str(request.url) == "http://localhost:3000/v2/scrape"
        assert request.headers["authorization"] == "Bearer fastcrw-fetch-key"
        assert network.payload()["url"] == "https://example.com"
        assert network.payload()["formats"] == ["markdown"]

    @pytest.mark.usefixtures("public_dns")
    @pytest.mark.parametrize("markdown", ["", None])
    async def test_fetch_of_a_page_with_no_content_says_so_in_fixed_words(self, app_config, network, markdown):
        """The page's failure is not fastCRW's: it reads as a refused address, not as an outage."""
        app_config.return_value.get_tool_config.return_value = None
        network.body = _scraped(markdown, title="Empty")

        from deerflow.community.fastcrw.tools import web_fetch_tool

        result = await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert result == describe_refusal("https://example.com", PAGE_EMPTY)

    @pytest.mark.usefixtures("public_dns")
    async def test_fetch_of_a_site_the_service_does_not_scrape_is_the_pages_refusal(self, app_config, network, caplog):
        """A 403 on a scrape is the site refusing, not an outage: the AI is told to use another source."""
        app_config.return_value.get_tool_config.return_value = None
        network.status = 403
        network.body = failure_body()
        caplog.set_level(logging.DEBUG)

        from deerflow.community.fastcrw.tools import web_fetch_tool

        result = await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert result == describe_refusal("https://example.com", SITE_REFUSED)
        for secret in LEAK:
            assert secret not in result and secret not in caplog.text

    @pytest.mark.usefixtures("public_dns")
    async def test_fetch_the_service_timing_out_is_no_answer(self, app_config, network):
        app_config.return_value.get_tool_config.return_value = None
        network.status = 408
        network.body = failure_body()

        from deerflow.community.fastcrw.tools import web_fetch_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert (raised.value.kind, raised.value.status) == ("no_answer", 408)

    @pytest.mark.usefixtures("public_dns")
    async def test_fetch_the_company_calls_failed_without_a_status_is_a_server_failure(self, app_config, network):
        app_config.return_value.get_tool_config.return_value = None
        network.body = {"success": False, "error": failure_body()["error"]}

        from deerflow.community.fastcrw.tools import web_fetch_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert (raised.value.kind, raised.value.status) == ("server", None)
        assert LEAK[0] not in repr(raised.value)

    @pytest.mark.usefixtures("public_dns")
    @pytest.mark.parametrize(("status", "kind"), [(401, "refused"), (402, "limit"), (429, "limit"), (500, "server")])
    async def test_fetch_failure_of_fastcrw_is_its_status_and_nothing_the_company_wrote(self, app_config, network, caplog, status, kind):
        app_config.return_value.get_tool_config.return_value = None
        network.status = status
        network.body = failure_body()
        caplog.set_level(logging.DEBUG)

        from deerflow.community.fastcrw.tools import web_fetch_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert (raised.value.kind, raised.value.status) == (kind, status)
        for secret in LEAK:
            assert secret not in repr(raised.value) and secret not in caplog.text
        assert not [record for record in caplog.records if record.levelno >= logging.WARNING]

    @pytest.mark.usefixtures("public_dns")
    async def test_fetch_reply_that_cannot_be_read_is_unreadable(self, app_config, network):
        app_config.return_value.get_tool_config.return_value = None
        network.raw = b"<html>not json</html>"

        from deerflow.community.fastcrw.tools import web_fetch_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert (raised.value.kind, raised.value.status) == ("unreadable", None)

    async def test_fetch_rejects_metadata_ip(self, app_config, network):
        app_config.return_value.get_tool_config.return_value = None

        from deerflow.community.fastcrw.tools import web_fetch_tool

        result = await web_fetch_tool.ainvoke({"url": "http://169.254.169.254/latest/meta-data/"})

        assert "private, loopback, or metadata" in result
        assert network.requests == []

    async def test_fetch_rejects_dns_resolving_to_private(self, app_config, network):
        app_config.return_value.get_tool_config.return_value = None

        from deerflow.community.fastcrw.tools import web_fetch_tool

        with patch(
            "deerflow.community.url_safety.resolve_host_addresses",
            return_value=[ipaddress.ip_address("10.0.0.5")],
        ):
            result = await web_fetch_tool.ainvoke({"url": "https://internal.example.com/"})

        assert "private, loopback, or metadata" in result
        assert network.requests == []

    async def test_fetch_allows_private_when_opted_in(self, app_config, network):
        app_config.return_value.get_tool_config.return_value = _entry(allow_private_addresses=True, base_url="http://localhost:3000")
        network.body = _scraped("Private markdown", title="Private Page")

        from deerflow.community.fastcrw.tools import web_fetch_tool

        result = await web_fetch_tool.ainvoke({"url": "http://10.0.0.5/dashboard"})

        assert result == "# Private Page\n\nPrivate markdown"
        assert network.payload()["url"] == "http://10.0.0.5/dashboard"
        assert network.payload()["formats"] == ["markdown"]

    @pytest.mark.usefixtures("public_dns")
    async def test_fetch_builds_client_from_the_validated_config_snapshot(self, app_config, network):
        # The endpoint screen reads the config once; a later read returning a
        # different revision must not leak its key into the screened client.
        config_a = _entry(base_url="http://192.168.0.47:3002", api_key="key-a")
        config_b = _entry(base_url="http://192.168.0.99:3002", api_key="key-b")
        app_config.return_value.get_tool_config.side_effect = [config_a, config_b]
        network.body = _scraped("Fetched markdown")

        from deerflow.community.fastcrw.tools import web_fetch_tool

        result = await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert result == "# Fetched Page\n\nFetched markdown"
        (request,) = network.requests
        assert str(request.url) == "http://192.168.0.47:3002/v2/scrape"
        assert request.headers["authorization"] == "Bearer key-a"
        assert app_config.return_value.get_tool_config.call_count == 1

    @pytest.mark.usefixtures("public_dns")
    async def test_fetch_closes_the_client_it_opened(self, app_config, network, clients):
        opened, closed = clients
        app_config.return_value.get_tool_config.return_value = None
        network.body = _scraped("Fetched markdown")

        from deerflow.community.fastcrw.tools import web_fetch_tool

        await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert opened and set(closed) == set(opened)


class TestFastcrwBackendIsolation:
    """Fail-closed delegated-backend SSRF guard (issue #5970)."""

    @pytest.mark.usefixtures("public_dns")
    async def test_fetch_fails_closed_on_self_hosted_backend(self, app_config, network):
        app_config.return_value.get_tool_config.return_value = _entry(base_url="http://localhost:3000")

        from deerflow.community.fastcrw.tools import web_fetch_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_fetch_tool.ainvoke({"url": "https://example.com"})

        # The entry's own field is what the operator reads in the one log line.
        assert (raised.value.kind, raised.value.status) == ("misconfigured", "base_url/network_isolation_confirmed")
        assert network.requests == []

    @pytest.mark.usefixtures("public_dns")
    async def test_fetch_fails_closed_on_env_backend(self, app_config, network, monkeypatch):
        monkeypatch.setenv("CRW_API_URL", "http://localhost:3000")
        app_config.return_value.get_tool_config.return_value = None

        from deerflow.community.fastcrw.tools import web_fetch_tool

        with pytest.raises(SearchUnavailable) as raised:
            await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert (raised.value.kind, raised.value.status) == ("misconfigured", "base_url/network_isolation_confirmed")
        assert network.requests == []

    @pytest.mark.usefixtures("public_dns")
    async def test_fetch_allows_self_hosted_backend_when_confirmed(self, app_config, network):
        app_config.return_value.get_tool_config.return_value = _entry(base_url="http://localhost:3000", network_isolation_confirmed=True)
        network.body = _scraped("ok", title="T")

        from deerflow.community.fastcrw.tools import web_fetch_tool

        result = await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert result == "# T\n\nok"
        assert network.payload()["url"] == "https://example.com"
        assert network.payload()["formats"] == ["markdown"]

    @pytest.mark.usefixtures("public_dns")
    async def test_fetch_allows_public_backend(self, app_config, network):
        app_config.return_value.get_tool_config.return_value = None
        network.body = _scraped("ok", title="T")

        from deerflow.community.fastcrw.tools import web_fetch_tool

        result = await web_fetch_tool.ainvoke({"url": "https://example.com"})

        assert result == "# T\n\nok"
        assert str(network.requests[0].url) == "https://api.fastcrw.com/firecrawl/v2/scrape"


# `None` is itself a configured value (`max_results:` with nothing after it in YAML), so an absent key
# needs its own sentinel — otherwise the key-present case is never built and never tested.
_OMITTED = object()


@pytest.mark.parametrize(
    ("configured", "expected_limit", "warns"),
    [
        pytest.param(True, 5, True, id="bool"),
        pytest.param(0, 5, True, id="zero"),
        pytest.param(-3, 5, True, id="negative"),
        pytest.param(3.5, 5, True, id="fractional"),
        pytest.param("many", 5, True, id="non-numeric-string"),
        pytest.param("8", 8, False, id="integer-string"),
        pytest.param(7, 7, False, id="plain-int"),
        pytest.param(None, 5, True, id="explicit-null"),
        pytest.param(_OMITTED, 5, False, id="omitted"),
    ],
)
async def test_search_normalizes_max_results_before_calling_the_client(app_config, network, caplog, configured, expected_limit, warns):
    extra: dict[str, object] = {"api_key": "fastcrw-search-key"}
    if configured is not _OMITTED:
        extra["max_results"] = configured
    app_config.return_value.get_tool_config.return_value = _entry(**extra)
    network.body = _found()

    from deerflow.community.fastcrw.tools import web_search_tool

    with caplog.at_level(logging.WARNING, logger="deerflow.community.fastcrw.tools"):
        result = await web_search_tool.ainvoke({"query": "q"})

    assert result == "[]"
    assert network.payload()["limit"] == expected_limit
    assert ("Invalid fastCRW max_results" in caplog.text) is warns
