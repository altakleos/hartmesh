"""Brave web search must contain malformed HTTP-success payloads at the tool boundary.

A reply that cannot be read is :class:`SearchUnavailable` carrying a kind and no
text; the search guard turns it into the one fixed sentence and writes the one
log line. Nothing the company wrote, no exception text, and nothing of the
request URL (the question travels in it) may reach a log record of the provider.
"""

import json
import logging
from types import SimpleNamespace

import httpx
import pytest

from deerflow.community.search_guard import SearchUnavailable

pytestmark = pytest.mark.anyio

_QUERY = "文档 search"
_PRIVATE = "provider-private-payload"
_KEY = "synthetic-test-key"


@pytest.fixture
def invoke_search(monkeypatch):
    from deerflow.community.brave import tools

    config = SimpleNamespace(get_tool_config=lambda _: SimpleNamespace(model_extra={"api_key": _KEY}))
    monkeypatch.setattr(tools, "get_app_config", lambda: config)
    real_client = httpx.AsyncClient

    async def invoke(payload, *, status_code=200, content=None):
        requests = []

        def respond(request):
            requests.append(request)
            body = content if content is not None else json.dumps(payload).encode("utf-8")
            return httpx.Response(status_code, content=body, headers={"Content-Type": "application/json"})

        transport = httpx.MockTransport(respond)
        monkeypatch.setattr(
            tools,
            "httpx",
            SimpleNamespace(
                AsyncClient=lambda **kwargs: real_client(transport=transport, **kwargs),
                HTTPStatusError=httpx.HTTPStatusError,
                RequestError=httpx.RequestError,
            ),
        )
        try:
            reply = await tools.web_search_tool.ainvoke({"query": "  文档 search  "})
        finally:
            assert len(requests) == 1
            assert requests[0].url.path == "/res/v1/web/search"
            assert requests[0].url.params["q"] == "文档 search"
            assert requests[0].url.params["count"] == "5"
        return json.loads(reply)

    return invoke


async def _unavailable(invoke_search, payload, caplog, *, status_code=200, content=None) -> SearchUnavailable:
    """The call's failure, after checking that it carries nothing the company wrote and logs nothing itself."""
    caplog.set_level(logging.DEBUG)
    with pytest.raises(SearchUnavailable) as caught:
        await invoke_search(payload, status_code=status_code, content=content)
    error = caught.value
    assert error.__cause__ is None and (error.__context__ is None or error.__suppress_context__), "the company's exception text travels on"
    # httpx's own request line names the URL; deployments redact it (see the redaction test below).
    others = [record for record in caplog.records if record.name != "httpx"]
    assert not [record for record in others if record.name.startswith("deerflow")], [record.getMessage() for record in others]
    for text in (_QUERY, _KEY, _PRIVATE):
        assert not any(text in record.getMessage() for record in others)
    return error


@pytest.mark.parametrize("web", [False, 0, "", _PRIVATE, [], [_PRIVATE]])
async def test_malformed_web_container_is_unreadable(invoke_search, web, caplog):
    error = await _unavailable(invoke_search, {"web": web}, caplog)
    assert (error.kind, error.status) == ("unreadable", None)


@pytest.mark.parametrize("payload", [None, False, 0, "invalid", []])
async def test_malformed_top_level_is_unreadable(invoke_search, payload, caplog):
    error = await _unavailable(invoke_search, payload, caplog)
    assert (error.kind, error.status) == ("unreadable", None)


@pytest.mark.parametrize("results", [False, 0, "", _PRIVATE, {}, {"title": _PRIVATE}])
async def test_malformed_results_container_is_unreadable(invoke_search, results, caplog):
    error = await _unavailable(invoke_search, {"web": {"results": results}}, caplog)
    assert (error.kind, error.status) == ("unreadable", None)


@pytest.mark.parametrize("results", [[None], [False, 0, _PRIVATE, []]])
async def test_all_malformed_entries_are_unreadable(invoke_search, results, caplog):
    error = await _unavailable(invoke_search, {"web": {"results": results}}, caplog)
    assert (error.kind, error.status) == ("unreadable", None)


async def test_a_reply_that_is_not_json_is_unreadable(invoke_search, caplog):
    error = await _unavailable(invoke_search, None, caplog, content=f"<html>{_PRIVATE}</html>".encode())
    assert (error.kind, error.status) == ("unreadable", None)


async def test_mixed_entries_preserve_valid_results_in_order(invoke_search):
    result = await invoke_search({"web": {"results": [None, {"title": "文档", "url": "https://example.com/one", "description": "概述"}, "invalid", {}, [], {"title": "Second"}]}})
    assert result == {
        "query": "文档 search",
        "total_results": 3,
        "results": [
            {"title": "文档", "url": "https://example.com/one", "content": "概述"},
            {"title": "", "url": "", "content": ""},
            {"title": "Second", "url": "", "content": ""},
        ],
    }


@pytest.mark.parametrize("payload", [{"query": {"original": "test"}}, {"web": None}, {"web": {}}, {"web": {"results": None}}, {"web": {"results": []}}])
async def test_missing_or_empty_results_are_nothing_found(invoke_search, payload, caplog):
    caplog.set_level(logging.DEBUG)
    assert await invoke_search(payload) == {"query": "文档 search", "total_results": 0, "results": []}
    assert not [record for record in caplog.records if record.name.startswith("deerflow")]


async def test_valid_results_keep_existing_normalization(invoke_search):
    assert await invoke_search({"web": {"results": [{"title": "Title", "url": "https://example.com", "description": "Snippet"}, {}]}}) == {
        "query": "文档 search",
        "total_results": 2,
        "results": [{"title": "Title", "url": "https://example.com", "content": "Snippet"}, {"title": "", "url": "", "content": ""}],
    }


async def test_http_transport_patch_does_not_replace_global_client(invoke_search):
    real_client = httpx.AsyncClient
    await invoke_search({"web": {"results": []}})
    assert httpx.AsyncClient is real_client
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(204))) as client:
        assert (await client.get("https://unrelated.invalid/probe")).status_code == 204


@pytest.mark.parametrize(
    ("status_code", "kind"),
    [(401, "refused"), (403, "refused"), (402, "limit"), (429, "limit"), (500, "server"), (503, "server")],
)
async def test_http_error_is_unavailable_with_its_status_only(invoke_search, status_code, kind, caplog):
    error = await _unavailable(invoke_search, {"error": _PRIVATE}, caplog, status_code=status_code)
    assert (error.kind, error.status) == (kind, status_code)
    assert _PRIVATE not in str(error) and _QUERY not in str(error)


async def test_a_transport_failure_is_no_answer_without_its_text(monkeypatch, caplog):
    from deerflow.community.brave import tools

    config = SimpleNamespace(get_tool_config=lambda _: SimpleNamespace(model_extra={"api_key": _KEY}))
    monkeypatch.setattr(tools, "get_app_config", lambda: config)

    def refuse(request):
        raise httpx.ConnectError(f"{_PRIVATE} {request.url}", request=request)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        tools,
        "httpx",
        SimpleNamespace(
            AsyncClient=lambda **kwargs: real_client(transport=httpx.MockTransport(refuse), **kwargs),
            HTTPStatusError=httpx.HTTPStatusError,
            RequestError=httpx.RequestError,
        ),
    )
    caplog.set_level(logging.DEBUG)
    with pytest.raises(SearchUnavailable) as caught:
        await tools.web_search_tool.ainvoke({"query": _QUERY})
    assert (caught.value.kind, caught.value.status) == ("no_answer", None)
    assert caught.value.__cause__ is None and (caught.value.__context__ is None or caught.value.__suppress_context__)
    assert _PRIVATE not in str(caught.value) and "search.brave.com" not in str(caught.value)
    assert not [record for record in caplog.records if record.name.startswith("deerflow")]


async def test_httpx_request_line_is_redacted_where_deployments_redact_it(invoke_search, caplog):
    """The question is in Brave's URL; httpx's own INFO line names it, so the deployment's URL redaction must cover it."""
    from deerflow.logging_config import UrlRedactionFilter

    redaction = UrlRedactionFilter()
    httpx_logger = logging.getLogger("httpx")
    httpx_logger.addFilter(redaction)
    caplog.set_level(logging.DEBUG)
    try:
        await invoke_search({"web": {"results": []}})
    finally:
        httpx_logger.removeFilter(redaction)
    lines = [record.getMessage() for record in caplog.records if record.name == "httpx"]
    assert lines, "httpx logged no request line"
    for text in ("/res/v1", "q=", "%E6%96%87", _KEY):
        assert not any(text in line for line in lines), lines
