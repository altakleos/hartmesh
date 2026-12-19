"""Offline source-selection contract; no real Serper requests."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from deerflow.community.search_guard import SearchUnavailable
from deerflow.community.serper import tools


@pytest.fixture
def search(monkeypatch):
    response = MagicMock()
    response.json.return_value = {"organic": []}
    post = AsyncMock(return_value=response)
    client = MagicMock()
    client.return_value.__aenter__.return_value.post = post
    monkeypatch.setattr(tools.httpx, "AsyncClient", client)

    def call(config, urls, query, arguments):
        extra = {"api_key": "dummy", **(config or {})}
        monkeypatch.setattr(tools, "get_app_config", lambda: SimpleNamespace(get_tool_config=lambda _: SimpleNamespace(model_extra=extra)))
        response.json.return_value = {"organic": [{"link": url} for url in urls]}
        return asyncio.run(tools.web_search_tool.ainvoke({"query": query, **arguments}))

    def run(config=None, urls=(), query="news", **arguments):
        return json.loads(call(config, urls, query, arguments))

    def failure(config=None, urls=(), query="news", **arguments):
        """The failure a call raises: the guard around the tool turns it into the one fixed sentence."""
        with pytest.raises(SearchUnavailable) as caught:
            call(config, urls, query, arguments)
        return caught.value

    run.post = post
    run.client = client
    run.failure = failure
    return run


@pytest.mark.parametrize("config", [{}, {"include_domains": [], "exclude_domains": []}])
def test_empty_preserves_behavior(search, config):
    result = search(config, ["not a URL"], query=" news ")
    # No domain filter ran, so the row is kept; result-URL screening blanks its URL (#7036).
    assert [row["url"] for row in result["results"]] == [""]
    assert search.post.call_args.kwargs["json"] == {"q": "news", "num": 5}


@pytest.mark.parametrize("field", ["include_domains", "exclude_domains"])
@pytest.mark.parametrize(
    "value",
    [
        None,
        "example.com",
        {},
        True,
        [None],
        [1],
        [""],
        [" example.com"],
        ["https://example.com"],
        ["*.example.com"],
        ["example.com/path"],
        ["example.com:443"],
        ["a@b.com"],
        ["a..com"],
        ["-a.com"],
        ["a_.com"],
        ["localhost"],
        ["127.0.0.1"],
        ["example.com OR site:evil.com"],
        ["a" * 64 + ".com"],
        ["a.com"] * 11,
    ],
)
def test_invalid_fails_before_transport(search, field, value):
    failure = search.failure({field: value}, ["https://example.com"])
    # Both filters share one status: it names the fields, never the value.
    assert (failure.kind, failure.status) == ("misconfigured", "include_domains/exclude_domains")
    assert field in failure.status
    search.client.assert_not_called()


def test_scope_normalization_boundary_and_precedence(search):
    urls = ["https://EXAMPLE.com./a", "https://sub.example.com/a", "https://bad.example.com/a", "https://deep.bad.example.com", "https://notexample.com", "https://example.com.evil.com", "https://bücher.de/a", "https://xn--bcher-kva.de/b"]
    result = search({"include_domains": ["Example.COM.", "bücher.de", "example.com"], "exclude_domains": ["bad.example.com"]}, urls, max_results=10, time_range="week")
    assert [r["url"] for r in result["results"]] == [urls[i] for i in [0, 1, 6, 7]]
    assert result["total_results"] == 4
    assert result["query"] == "news"
    assert search.post.call_args.kwargs["json"] == {"q": "(news) (site:example.com OR site:xn--bcher-kva.de) -site:bad.example.com", "num": 10, "tbs": "qdr:w"}
    search.post.assert_called_once()


@pytest.mark.parametrize(
    "url",
    [
        None,
        42,
        "",
        "example.com",
        "//example.com",
        "ftp://example.com",
        "https://[broken",
        "https://example.com:bad",
        "https://example.com:99999",
        "https://user@example.com",
        "https://example.com\\@evil.com",
        "https://exa\nmple.com",
        "https://example.com..",
        "https://%65xample.com",
        "https://a_.com",
    ],
)
def test_malformed_urls_removed_even_with_deny_only(search, url):
    result = search({"exclude_domains": ["blocked.com"]}, [url])
    assert result == {"query": "news", "total_results": 0, "results": []}


def test_deny_only_and_limit_after_filtering(search):
    result = search({"exclude_domains": ["blocked.com"], "max_results": 1}, ["https://blocked.com", "https://other.com", "https://third.com"])
    assert result["total_results"] == 1
    assert result["results"][0]["url"] == "https://other.com"
    assert search.post.call_args.kwargs["json"] == {"q": "(news) -site:blocked.com", "num": 1}
    search.post.assert_called_once()


@pytest.mark.parametrize("query", ["news OR site:evil.com", "news) OR (site:evil.com", '"unfinished', "-site:example.com"])
def test_query_operators_cannot_bypass_local_filter(search, query):
    result = search({"include_domains": ["example.com"]}, ["https://evil.com", "https://example.com"], query=query)
    assert result["query"] == query
    assert [r["url"] for r in result["results"]] == ["https://example.com"]


def test_query_length_boundary(search):
    suffix = ") (site:example.com)"
    query = "x" * (500 - len(suffix) - 1)
    result = search({"include_domains": ["example.com"]}, ["https://example.com"], query=query)
    assert result["query"] == query
    assert len(search.post.call_args.kwargs["json"]["q"]) == 500
    search.client.reset_mock()
    failure = search.failure({"include_domains": ["example.com"]}, query=query + "x")
    assert failure.kind == "misconfigured"
    search.client.assert_not_called()


def test_filters_alone_exceed_query_budget(search):
    failure = search.failure({"include_domains": ["a" * 60 + f".{i}.com" for i in range(10)]})
    assert failure.kind == "misconfigured"
    search.client.assert_not_called()


def test_filtered_empty_and_schema(search):
    result = search({"include_domains": ["example.com"], "exclude_domains": ["example.com"]}, ["https://example.com"])
    assert result["total_results"] == 0
    assert result["results"] == []
    assert set(tools.web_search_tool.args_schema.model_json_schema()["properties"]) == {"query", "max_results", "time_range"}


def test_image_search_ignores_domain_settings(search):
    # The web search refuses this setting; the same entry's image search never reads it.
    assert search.failure({"include_domains": "invalid"}).kind == "misconfigured"
    search.post.reset_mock()
    asyncio.run(tools.image_search_tool.ainvoke({"query": "images"}))
    assert search.post.call_args.kwargs["json"] == {"q": "images", "num": 5}


@pytest.mark.parametrize("time_range,tbs", [(None, None), ("day", "qdr:d"), ("month", "qdr:m"), ("year", "qdr:y")])
def test_empty_provider_response_and_recency(search, time_range, tbs):
    result = search({"include_domains": ["example.com"]}, time_range=time_range)
    assert result == {"query": "news", "total_results": 0, "results": []}
    payload = search.post.call_args.kwargs["json"]
    assert payload.get("tbs") == tbs
    if tbs is None:
        assert "tbs" not in payload


def test_provider_error_with_filters_is_no_answer_without_its_text(search):
    search.post.side_effect = httpx.ConnectError("provider unavailable")
    failure = search.failure({"include_domains": ["example.com"]}, query=" news ")
    assert (failure.kind, failure.status) == ("no_answer", None)
    assert "provider unavailable" not in str(failure)
    assert "news" not in str(failure)


@pytest.mark.parametrize("domain", ["example.com..", "xn--.com", "a" * 63 + "." + "b" * 63 + "." + "c" * 63 + "." + "d" * 62])
def test_invalid_domain_boundaries(search, domain):
    assert search.failure({"include_domains": [domain]}).kind == "misconfigured"
    search.client.assert_not_called()


def test_maximum_domain_length(search):
    domain = ".".join(["a" * 63, "b" * 63, "c" * 63, "d" * 61])
    result = search({"include_domains": [domain]}, ["https://" + domain])
    assert result["total_results"] == 1


@pytest.mark.parametrize(
    "config,query,error_fragment",
    [
        ({"include_domains": "private.example"}, "private-search-text", "include_domains"),
        ({"exclude_domains": ["https://private.example/secret"]}, "private-search-text", "exclude_domains"),
        # Too long once the filters are added: the status says the filters made it so, not the text.
        ({"include_domains": ["example.com"]}, "private-search-text" * 40, "domain_filters_length"),
    ],
)
def test_domain_validation_failures_name_the_field_without_input_values(search, caplog, config, query, error_fragment):
    """The failure carries the field name and nothing else; the provider writes no log line, the guard writes the one."""
    with caplog.at_level("DEBUG", logger=tools.__name__):
        failure = search.failure(config, query=query)
    assert failure.kind == "misconfigured"
    assert error_fragment in failure.status
    search.client.assert_not_called()
    assert not caplog.records
    for text in (str(failure), repr(failure.status), caplog.text):
        assert "private.example" not in text
        assert "private-search-text" not in text


def test_valid_domain_settings_do_not_log_errors(search, caplog):
    with caplog.at_level("ERROR", logger=tools.__name__):
        result = search({"include_domains": ["example.com"]}, ["https://example.com"])
    assert result["total_results"] == 1
    assert not caplog.records
