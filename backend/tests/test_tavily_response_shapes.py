"""Tavily web_search/web_fetch must contain malformed HTTP-success payloads.

These cases drive the real tools and the real AsyncTavilyClient through an offline
HTTPX MockTransport, so each one exercises the response-decoding path rather than a
mocked normalizer. A reply that cannot be read is ``SearchUnavailable("unreadable")``:
the tool logs nothing itself and nothing of the payload travels with the exception.
"""

import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from tavily import AsyncTavilyClient

from deerflow.community.search_guard import SearchUnavailable
from deerflow.community.web_fetch_outcome import FetchRefusal, describe_refusal

_LOGGER_NAME = "deerflow.community.tavily.tools"
_SEARCH_QUERY = "docs search"
_FETCH_URL = "https://example.com/docs"
_PAGE_UNREADABLE = describe_refusal(_FETCH_URL, FetchRefusal("origin", "unknown", "the page could not be read"))
_PAGE_EMPTY = describe_refusal(_FETCH_URL, FetchRefusal("origin", "unsupported", "the page had no readable text"))


@pytest.fixture(autouse=True)
def app_config(monkeypatch):
    from deerflow.community.tavily import tools

    config = SimpleNamespace(get_tool_config=lambda _: None)
    monkeypatch.setattr(tools, "get_app_config", lambda: config)


def _transport(payload, status_code=200, error=None):
    requests = []

    def respond(request):
        requests.append(request)
        if error is not None:
            raise error
        content = payload if isinstance(payload, str) else json.dumps(payload)
        return httpx.Response(status_code, content=content.encode("utf-8"), headers={"Content-Type": "application/json"})

    return httpx.MockTransport(respond), requests


async def _invoke(monkeypatch, tool, arguments, payload, status_code=200, error=None):
    from deerflow.community.tavily import tools

    transport, requests = _transport(payload, status_code, error)
    http_client = httpx.AsyncClient(transport=transport, base_url="https://api.tavily.test")
    client = AsyncTavilyClient(api_key="synthetic-test-key", client=http_client)
    monkeypatch.setattr(tools, "_get_tavily_client", lambda *args, **kwargs: client)
    try:
        result = await tool.ainvoke(arguments)
    finally:
        await http_client.aclose()
    return result, requests


async def _invoke_search(monkeypatch, payload, status_code=200, error=None):
    from deerflow.community.tavily.tools import web_search_tool

    return await _invoke(monkeypatch, web_search_tool, {"query": _SEARCH_QUERY}, payload, status_code, error)


async def _invoke_fetch(monkeypatch, payload, status_code=200, error=None):
    from deerflow.community.tavily.tools import web_fetch_tool

    return await _invoke(monkeypatch, web_fetch_tool, {"url": _FETCH_URL}, payload, status_code, error)


async def _invoke_with_stubbed_client(monkeypatch, tool_name, method, payload, arguments):
    """Exercise a top-level shape the real SDK cannot return (it indexes the parsed body, which fails inside it)."""
    from deerflow.community.tavily import tools

    client = MagicMock(spec=AsyncTavilyClient)
    setattr(client, method, AsyncMock(return_value=payload))
    monkeypatch.setattr(tools, "_get_tavily_client", lambda *args, **kwargs: client)
    tool = tools.web_search_tool if tool_name == "web_search" else tools.web_fetch_tool
    return await tool.ainvoke(arguments)


def _error_logs(caplog):
    return [record.getMessage() for record in caplog.records if record.name == _LOGGER_NAME and record.levelno == logging.ERROR]


def _assert_no_payload_values_leaked(caplog):
    assert "provider-private-payload" not in caplog.text
    assert "synthetic-test-key" not in caplog.text
    assert "example.com" not in caplog.text


async def _assert_unreadable(call, caplog):
    """The call fails as ``SearchUnavailable("unreadable")``, carrying nothing the reply held, and logs nothing itself."""
    with pytest.raises(SearchUnavailable) as caught:
        await call
    error = caught.value
    assert (error.kind, error.status) == ("unreadable", None)
    assert error.__cause__ is None and (error.__context__ is None or error.__suppress_context__), "the SDK's exception travels on"
    assert "provider-private-payload" not in str(error)
    assert _error_logs(caplog) == []
    _assert_no_payload_values_leaked(caplog)


@pytest.mark.anyio
@pytest.mark.parametrize("payload", [None, ["provider-private-payload"], "provider-private-payload"])
async def test_search_non_object_payload_is_unreadable(monkeypatch, payload, caplog):
    await _assert_unreadable(_invoke_with_stubbed_client(monkeypatch, "web_search", "search", payload, {"query": _SEARCH_QUERY}), caplog)


@pytest.mark.anyio
@pytest.mark.parametrize("body", ['["provider-private-payload"]', '"provider-private-payload"', "null", "<html>provider-private-payload</html>", ""])
async def test_search_body_the_sdk_cannot_read_is_unreadable(monkeypatch, body, caplog):
    # The real SDK indexes the parsed body, so a JSON non-object raises from inside it; a body that is not JSON fails in ``.json()``.
    await _assert_unreadable(_invoke_search(monkeypatch, body), caplog)


@pytest.mark.anyio
@pytest.mark.parametrize("results", [False, 0, "", "provider-private-payload", {}, {"0": "provider-private-payload"}])
async def test_search_malformed_results_container_is_unreadable(monkeypatch, results, caplog):
    await _assert_unreadable(_invoke_search(monkeypatch, {"results": results}), caplog)


@pytest.mark.anyio
@pytest.mark.parametrize("results", [[None], [False, 0, "provider-private-payload", []]])
async def test_search_all_malformed_entries_are_unreadable(monkeypatch, results, caplog):
    await _assert_unreadable(_invoke_search(monkeypatch, {"results": results}), caplog)


@pytest.mark.anyio
async def test_search_mixed_entries_preserve_valid_results_in_order(monkeypatch, caplog):
    payload = {"results": [None, {"title": "First", "url": "https://ok.example/one", "content": "snippet"}, "invalid", [], {"title": "Second"}]}

    result, _ = await _invoke_search(monkeypatch, payload)

    assert json.loads(result) == [
        {"title": "First", "url": "https://ok.example/one", "snippet": "snippet"},
        {"title": "Second", "url": "", "snippet": ""},
    ]
    assert _error_logs(caplog) == []


@pytest.mark.anyio
@pytest.mark.parametrize("fields", [{}, {"title": None, "url": None, "content": None}], ids=["missing", "null"])
async def test_search_missing_or_null_leaf_fields_normalize_to_empty_text(monkeypatch, fields, caplog):
    result, requests = await _invoke_search(monkeypatch, {"results": [fields]})

    assert json.loads(result) == [{"title": "", "url": "", "snippet": ""}]
    assert len(requests) == 1
    assert _error_logs(caplog) == []


@pytest.mark.anyio
@pytest.mark.parametrize(("field", "output_field"), [("title", "title"), ("url", "url"), ("content", "snippet")])
async def test_search_null_leaf_does_not_change_other_fields(monkeypatch, field, output_field, caplog):
    entry = {"title": "Report", "url": "https://example.com/report", "content": "Important findings."}
    entry[field] = None
    expected = {"title": "Report", "url": "https://example.com/report", "snippet": "Important findings."}
    expected[output_field] = ""

    result, _ = await _invoke_search(monkeypatch, {"results": [entry]})

    assert json.loads(result) == [expected]
    assert _error_logs(caplog) == []


@pytest.mark.anyio
@pytest.mark.parametrize("payload", [{"query": "empty"}, {"results": None}, {"results": []}])
async def test_search_missing_or_empty_results_keep_empty_list(monkeypatch, payload, caplog):
    result, _ = await _invoke_search(monkeypatch, payload)

    assert json.loads(result) == []
    assert _error_logs(caplog) == []


@pytest.mark.anyio
async def test_search_valid_payload_keeps_existing_normalization(monkeypatch, caplog):
    payload = {
        "query": _SEARCH_QUERY,
        "results": [{"title": "Release notes", "url": "https://example.com/releases", "content": "A recent release."}],
    }

    result, requests = await _invoke_search(monkeypatch, payload)

    assert json.loads(result) == [{"title": "Release notes", "url": "https://example.com/releases", "snippet": "A recent release."}]
    assert len(requests) == 1
    assert _error_logs(caplog) == []


@pytest.mark.anyio
@pytest.mark.parametrize("payload", [None, ["provider-private-payload"], "provider-private-payload"])
async def test_fetch_non_object_payload_is_unreadable(monkeypatch, payload, caplog):
    await _assert_unreadable(_invoke_with_stubbed_client(monkeypatch, "web_fetch", "extract", payload, {"url": _FETCH_URL}), caplog)


@pytest.mark.anyio
@pytest.mark.parametrize("body", ['["provider-private-payload"]', "<html>provider-private-payload</html>"])
async def test_fetch_body_the_sdk_cannot_read_is_unreadable(monkeypatch, body, caplog):
    await _assert_unreadable(_invoke_fetch(monkeypatch, body), caplog)


@pytest.mark.anyio
@pytest.mark.parametrize("failed", [False, 0, "", "provider-private-payload", {"0": "provider-private-payload"}])
async def test_fetch_malformed_failed_results_container_is_unreadable(monkeypatch, failed, caplog):
    await _assert_unreadable(_invoke_fetch(monkeypatch, {"failed_results": failed}), caplog)


@pytest.mark.anyio
@pytest.mark.parametrize("failed", [[None], [False, "provider-private-payload"]])
async def test_fetch_failed_results_without_objects_is_unreadable(monkeypatch, failed, caplog):
    await _assert_unreadable(_invoke_fetch(monkeypatch, {"failed_results": failed}), caplog)


@pytest.mark.anyio
@pytest.mark.parametrize("entry", [{"url": _FETCH_URL}, {"url": _FETCH_URL, "error": "provider-private-payload"}], ids=["without-reason", "with-reason"])
async def test_fetch_failed_result_is_the_pages_failure_in_fixed_words(monkeypatch, entry, caplog):
    result, _ = await _invoke_fetch(monkeypatch, {"failed_results": [entry]})

    assert result == _PAGE_UNREADABLE
    assert "provider-private-payload" not in result
    assert _error_logs(caplog) == []


@pytest.mark.anyio
@pytest.mark.parametrize("payload", [{"results": [], "failed_results": []}, {"failed_results": []}, {"results": None}], ids=["empty", "missing", "null"])
async def test_fetch_without_results_is_the_pages_failure_in_fixed_words(monkeypatch, payload, caplog):
    result, _ = await _invoke_fetch(monkeypatch, payload)

    assert result == _PAGE_EMPTY
    assert _error_logs(caplog) == []


@pytest.mark.anyio
@pytest.mark.parametrize("results", [False, {}, "provider-private-payload", [None], [False, 0]])
async def test_fetch_malformed_results_is_unreadable(monkeypatch, results, caplog):
    await _assert_unreadable(_invoke_fetch(monkeypatch, {"failed_results": [], "results": results}), caplog)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("container", "first", "second", "expected"),
    [
        ("results", {"title": "First", "raw_content": "First content."}, {"title": "Second", "raw_content": "Second content."}, "# First\n\nFirst content."),
        ("failed_results", {"error": "First failure"}, {"error": "Second failure"}, _PAGE_UNREADABLE),
    ],
)
async def test_fetch_mixed_entries_use_first_object_in_order(monkeypatch, container, first, second, expected, caplog):
    payload = {container: [None, "invalid", [], first, False, second]}

    result, requests = await _invoke_fetch(monkeypatch, payload)

    assert result == expected
    assert "First failure" not in result and "Second failure" not in result
    assert len(requests) == 1
    assert _error_logs(caplog) == []


@pytest.mark.anyio
async def test_fetch_result_without_raw_content_returns_title_only(monkeypatch, caplog):
    result, _ = await _invoke_fetch(monkeypatch, {"results": [{"url": "https://example.com/report"}]})

    assert result == "# https://example.com/report\n\n"
    assert _error_logs(caplog) == []


@pytest.mark.anyio
@pytest.mark.parametrize("raw_content", [123, {"text": "provider-private-payload"}])
async def test_fetch_coerces_non_string_raw_content(monkeypatch, raw_content, caplog):
    result, _ = await _invoke_fetch(monkeypatch, {"results": [{"title": "Report", "raw_content": raw_content}]})

    assert result == f"# Report\n\n{raw_content if isinstance(raw_content, str) else str(raw_content)}"
    assert _error_logs(caplog) == []


@pytest.mark.anyio
async def test_fetch_valid_payload_keeps_existing_normalization(monkeypatch, caplog):
    payload = {"failed_results": [], "results": [{"title": "Report title", "url": "https://example.com/report", "raw_content": "Important findings."}]}

    result, requests = await _invoke_fetch(monkeypatch, payload)

    assert result == "# Report title\n\nImportant findings."
    assert len(requests) == 1
    assert _error_logs(caplog) == []


@pytest.mark.anyio
async def test_fetch_refuses_private_target_before_delegation(monkeypatch, caplog):
    from deerflow.community.tavily.tools import web_fetch_tool

    marker = "private-fetch-marker"
    caplog.set_level(logging.DEBUG, logger=_LOGGER_NAME)
    output, requests = await _invoke(monkeypatch, web_fetch_tool, {"url": f"https://127.0.0.1/{marker}"}, {"results": []})

    assert requests == []
    assert output.startswith("Error:")
    assert marker not in output and marker not in caplog.text


@pytest.mark.anyio
async def test_fetch_delegates_public_target_unchanged_without_dns(monkeypatch):
    from deerflow.community.tavily.tools import web_fetch_tool

    lookup = MagicMock(side_effect=AssertionError("unexpected DNS lookup"))
    monkeypatch.setattr("socket.getaddrinfo", lookup)
    target = "https://docs.example/articles%2Freport?lang=en&a=1&a=2"
    output, requests = await _invoke(monkeypatch, web_fetch_tool, {"url": target}, {"results": [{"title": "Report", "raw_content": "Body"}]})

    assert output == "# Report\n\nBody"
    assert [json.loads(req.content)["urls"] for req in requests] == [[target]]
    lookup.assert_not_called()


# Tavily's own failures. The SDK raises one ForbiddenError for 403, 432 and 433 and
# carries the status nowhere, so the tool reads it off the reply to tell a refusal
# from a reached limit; the company's text must travel nowhere.
_COMPANY_FAILURES = [
    pytest.param(400, "server", 400, id="bad-request"),
    pytest.param(401, "refused", 401, id="invalid-key"),
    pytest.param(403, "refused", 403, id="forbidden"),
    pytest.param(429, "limit", 429, id="usage-limit"),
    pytest.param(432, "limit", 432, id="plan-limit"),
    pytest.param(433, "limit", 433, id="pay-as-you-go-limit"),
    pytest.param(500, "server", 500, id="server-error"),
    pytest.param(503, "server", 503, id="unavailable"),
]
_TOOLS = pytest.mark.parametrize("invoke", [_invoke_search, _invoke_fetch], ids=["web_search", "web_fetch"])


async def _assert_company_failure(call, kind, status, caplog):
    with pytest.raises(SearchUnavailable) as caught:
        await call
    error = caught.value
    assert (error.kind, error.status) == (kind, status)
    assert error.__cause__ is None and (error.__context__ is None or error.__suppress_context__), "the SDK's exception travels on"
    assert "provider-private-payload" not in f"{error!r} {error}"
    assert _error_logs(caplog) == []
    _assert_no_payload_values_leaked(caplog)


@pytest.mark.anyio
@_TOOLS
@pytest.mark.parametrize(("status_code", "kind", "status"), _COMPANY_FAILURES)
async def test_a_failing_reply_is_unavailable_by_its_status(monkeypatch, invoke, status_code, kind, status, caplog):
    body = {"detail": {"error": "provider-private-payload"}}

    await _assert_company_failure(invoke(monkeypatch, body, status_code), kind, status, caplog)


@pytest.mark.anyio
@_TOOLS
@pytest.mark.parametrize("error", [httpx.ConnectError("provider-private-payload"), httpx.ReadTimeout("provider-private-payload"), httpx.RemoteProtocolError("provider-private-payload")], ids=lambda error: type(error).__name__)
async def test_a_request_that_gets_no_reply_is_no_answer(monkeypatch, invoke, error, caplog):
    await _assert_company_failure(invoke(monkeypatch, {}, error=error), "no_answer", None, caplog)


_TOOL_CALLS = pytest.mark.parametrize(("tool_name", "arguments"), [("web_search_tool", {"query": _SEARCH_QUERY}), ("web_fetch_tool", {"url": _FETCH_URL})], ids=["web_search", "web_fetch"])


@pytest.mark.anyio
@_TOOL_CALLS
async def test_a_forbidden_reply_without_a_recorded_status_is_refused(monkeypatch, tool_name, arguments, caplog):
    # A client double has no HTTP client to watch: the class alone decides.
    from tavily.errors import ForbiddenError

    from deerflow.community.tavily import tools

    client = MagicMock(spec=AsyncTavilyClient)
    client.search = AsyncMock(side_effect=ForbiddenError("provider-private-payload"))
    client.extract = AsyncMock(side_effect=ForbiddenError("provider-private-payload"))
    monkeypatch.setattr(tools, "_get_tavily_client", lambda *args, **kwargs: client)

    await _assert_company_failure(getattr(tools, tool_name).ainvoke(arguments), "refused", None, caplog)


@pytest.mark.anyio
@_TOOL_CALLS
async def test_a_missing_key_is_a_misconfigured_entry(monkeypatch, tool_name, arguments, caplog):
    from deerflow.community.tavily import tools

    monkeypatch.delenv("TAVILY_API_KEY", raising=False)

    await _assert_company_failure(getattr(tools, tool_name).ainvoke(arguments), "misconfigured", "api_key", caplog)
