"""GroundRoute web_search/web_fetch must contain malformed HTTP-success payloads.

A reply that cannot be read is :class:`SearchUnavailable` carrying a kind and no
text; the search guard turns it into the one fixed sentence and writes the one
log line. The page a fetch could not read is that page's failure, in fixed words.
"""

import json
import logging
from types import SimpleNamespace

import httpx
import pytest

from deerflow.community.search_guard import SearchUnavailable
from deerflow.community.web_fetch_outcome import FetchRefusal, describe_refusal

_LOGGER_NAME = "deerflow.community.groundroute.tools"
_SEARCH_QUERY = "文档 search"
_FETCH_URL = "https://example.com/文档"
_PRIVATE = "provider-private-payload"
pytestmark = pytest.mark.anyio


def _page_failure(url: str) -> str:
    return describe_refusal(url, FetchRefusal(scope="origin", error_type="no_results", reason="the page could not be read"))


def _invoker(monkeypatch, tool_name):
    """Patch the provider's httpx reference with a local MockTransport client factory."""
    from deerflow.community.groundroute import tools

    config = SimpleNamespace(get_tool_config=lambda _: SimpleNamespace(model_extra={"api_key": "synthetic-test-key"}))
    monkeypatch.setattr(tools, "get_app_config", lambda: config)
    real_client = httpx.AsyncClient

    async def invoke(payload, *, status_code=200, url=_FETCH_URL, expected_requests=1, content=None):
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
            if tool_name == "web_search":
                result = await tools.web_search_tool.ainvoke({"query": _SEARCH_QUERY})
            else:
                result = await tools.web_fetch_tool.ainvoke({"url": url})
                for request in requests:
                    assert json.loads(request.content)["query"] == url
        finally:
            assert len(requests) == expected_requests
        return result

    return invoke


@pytest.fixture
def invoke_search(monkeypatch):
    return _invoker(monkeypatch, "web_search")


@pytest.fixture
def invoke_fetch(monkeypatch):
    return _invoker(monkeypatch, "web_fetch")


async def _search(invoke_search, payload, *, status_code=200):
    return json.loads(await invoke_search(payload, status_code=status_code))


def _provider_logs(caplog):
    return [record.getMessage() for record in caplog.records if record.name.startswith("deerflow")]


def _assert_no_payload_values_leaked(caplog):
    assert "文档 search" not in caplog.text
    assert "example.com" not in caplog.text
    assert "synthetic-test-key" not in caplog.text
    assert _PRIVATE not in caplog.text


async def _unavailable(invoke, payload, caplog, *, status_code=200, content=None) -> SearchUnavailable:
    """The call's failure, after checking that it carries nothing the company wrote and logs nothing itself."""
    caplog.set_level(logging.DEBUG)
    with pytest.raises(SearchUnavailable) as caught:
        await invoke(payload, status_code=status_code, content=content)
    error = caught.value
    assert error.__cause__ is None and (error.__context__ is None or error.__suppress_context__), "the company's exception text travels on"
    assert _provider_logs(caplog) == []
    _assert_no_payload_values_leaked(caplog)
    return error


@pytest.mark.parametrize("payload", [None, False, 0, "invalid", [], [_PRIVATE], {}])
async def test_malformed_top_level_payload_is_unreadable(invoke_search, payload, caplog):
    error = await _unavailable(invoke_search, payload, caplog)
    assert (error.kind, error.status) == ("unreadable", None)


@pytest.mark.parametrize("results", [False, 0, "", _PRIVATE, {}, {"title": _PRIVATE}])
async def test_malformed_results_container_is_unreadable(invoke_search, results, caplog):
    error = await _unavailable(invoke_search, {"results": results}, caplog)
    assert (error.kind, error.status) == ("unreadable", None)


@pytest.mark.parametrize("results", [[None], [False, 0, _PRIVATE, []]])
async def test_all_malformed_entries_are_unreadable(invoke_search, results, caplog):
    error = await _unavailable(invoke_search, {"results": results}, caplog)
    assert (error.kind, error.status) == ("unreadable", None)


async def test_a_reply_that_is_not_json_is_unreadable(invoke_search, caplog):
    error = await _unavailable(invoke_search, None, caplog, content=f"<html>{_PRIVATE}</html>".encode())
    assert (error.kind, error.status) == ("unreadable", None)


async def test_mixed_entries_preserve_valid_results_in_order(invoke_search, caplog):
    caplog.set_level(logging.DEBUG)
    payload = {"results": [None, {"title": "文档", "url": "https://other.example/one", "snippet": "概述", "source_engine": "serper"}, "invalid", {}, [], {"title": "Second"}]}
    assert await _search(invoke_search, payload) == [
        {"title": "文档", "url": "https://other.example/one", "snippet": "概述", "source_engine": "serper"},
        {"title": "", "url": "", "snippet": "", "source_engine": ""},
        {"title": "Second", "url": "", "snippet": "", "source_engine": ""},
    ]
    assert _provider_logs(caplog) == []


@pytest.mark.parametrize("payload", [{"results": None}, {"request_id": "r1"}, {"results": []}])
async def test_missing_or_empty_results_are_nothing_found(invoke_search, payload, caplog):
    caplog.set_level(logging.DEBUG)
    assert await _search(invoke_search, payload) == []
    assert _provider_logs(caplog) == []


async def test_valid_results_keep_existing_normalization(invoke_search, caplog):
    caplog.set_level(logging.DEBUG)
    payload = {"results": [{"title": "T", "url": "https://other.example", "snippet": "s", "source_engine": "exa"}, {}]}
    assert await _search(invoke_search, payload) == [
        {"title": "T", "url": "https://other.example", "snippet": "s", "source_engine": "exa"},
        {"title": "", "url": "", "snippet": "", "source_engine": ""},
    ]
    assert _provider_logs(caplog) == []


@pytest.mark.parametrize("payload", [None, False, [], _PRIVATE, {"results": {"0": _PRIVATE}}, {"results": [None]}])
async def test_fetch_malformed_payload_is_unreadable(invoke_fetch, payload, caplog):
    error = await _unavailable(invoke_fetch, payload, caplog)
    assert (error.kind, error.status) == ("unreadable", None)


async def test_fetch_a_reply_that_is_not_json_is_unreadable(invoke_fetch, caplog):
    error = await _unavailable(invoke_fetch, None, caplog, content=f"<html>{_PRIVATE}</html>".encode())
    assert (error.kind, error.status) == ("unreadable", None)


async def test_fetch_missing_or_empty_results_are_the_pages_failure(invoke_fetch, caplog):
    caplog.set_level(logging.DEBUG)
    assert await invoke_fetch({"results": []}) == _page_failure(_FETCH_URL)
    assert await invoke_fetch({"request_id": "r1"}) == _page_failure(_FETCH_URL)
    assert _provider_logs(caplog) == []


@pytest.mark.parametrize(
    "payload",
    [
        {"results": [{"title": "Page"}]},
        {"results": [{"title": "Page", "content": "", "snippet": ""}]},
        {"results": [{"title": "Page", "content": "  \n "}]},
        {"results": [{"title": "Page", "content": None, "snippet": None}]},
    ],
)
async def test_fetch_a_page_with_no_readable_text_is_the_pages_failure(invoke_fetch, payload, caplog):
    caplog.set_level(logging.DEBUG)
    assert await invoke_fetch(payload) == _page_failure(_FETCH_URL)
    assert _provider_logs(caplog) == []


async def test_fetch_skips_malformed_entries_and_returns_the_first_usable_result(invoke_fetch):
    assert await invoke_fetch({"results": [None, {"title": "Page", "content": "Body text", "url": "https://other.example"}]}) == "# Page\n\nBody text"


async def test_valid_fetch_keeps_existing_response(invoke_fetch, caplog):
    caplog.set_level(logging.DEBUG)
    target = "https://docs.example/pages%2Fsummary?ref=one&ref=two"
    assert await invoke_fetch({"results": [{"title": "Page", "content": "Body text"}]}, url=target) == "# Page\n\nBody text"
    assert _provider_logs(caplog) == []


async def test_fetch_rejects_private_url_before_any_request(invoke_fetch, caplog):
    caplog.set_level(logging.DEBUG, logger=_LOGGER_NAME)
    marker = "private-fetch-marker"
    result = await invoke_fetch({"results": []}, url=f"https://127.0.0.1/{marker}", expected_requests=0)
    assert result.startswith("Error:")
    assert marker not in result and marker not in caplog.text


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"results": [{"title": "Page", "content": 12345}]}, "# Page\n\n12345"),
        ({"results": [{"title": "Page", "content": True}]}, "# Page\n\nTrue"),
        ({"results": [{"title": "Page", "content": {"a": 1}}]}, "# Page\n\n{'a': 1}"),
        ({"results": [{"title": "Page", "snippet": 6789}]}, "# Page\n\n6789"),
        ({"results": [{"title": None, "content": "Body text"}]}, "# \n\nBody text"),
    ],
)
async def test_fetch_coerces_non_string_fields(invoke_fetch, payload, expected, caplog):
    caplog.set_level(logging.DEBUG)
    assert await invoke_fetch(payload) == expected
    assert _provider_logs(caplog) == []


async def test_http_transport_patch_does_not_replace_global_client(invoke_search):
    real_client = httpx.AsyncClient
    await invoke_search({"results": []})
    assert httpx.AsyncClient is real_client
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(204))) as client:
        assert (await client.get("https://unrelated.invalid/probe")).status_code == 204


_STATUS_KINDS = [(401, "refused"), (403, "refused"), (402, "limit"), (429, "limit"), (500, "server"), (503, "server")]


@pytest.mark.parametrize(("status_code", "kind"), _STATUS_KINDS)
async def test_search_http_error_is_unavailable_with_its_status_only(invoke_search, status_code, kind, caplog):
    error = await _unavailable(invoke_search, {"error": _PRIVATE}, caplog, status_code=status_code)
    assert (error.kind, error.status) == (kind, status_code)
    assert _PRIVATE not in str(error)


@pytest.mark.parametrize(("status_code", "kind"), _STATUS_KINDS)
async def test_fetch_http_error_is_unavailable_with_its_status_only(invoke_fetch, status_code, kind, caplog):
    error = await _unavailable(invoke_fetch, {"error": _PRIVATE}, caplog, status_code=status_code)
    assert (error.kind, error.status) == (kind, status_code)
    assert _PRIVATE not in str(error)


@pytest.mark.parametrize("tool_name", ["web_search", "web_fetch"])
async def test_a_transport_failure_is_no_answer_without_its_text(monkeypatch, caplog, tool_name):
    from deerflow.community.groundroute import tools

    config = SimpleNamespace(get_tool_config=lambda _: SimpleNamespace(model_extra={"api_key": "synthetic-test-key"}))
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
    call = tools.web_search_tool.ainvoke({"query": _SEARCH_QUERY}) if tool_name == "web_search" else tools.web_fetch_tool.ainvoke({"url": _FETCH_URL})
    with pytest.raises(SearchUnavailable) as caught:
        await call
    assert (caught.value.kind, caught.value.status) == ("no_answer", None)
    assert caught.value.__cause__ is None and (caught.value.__context__ is None or caught.value.__suppress_context__)
    assert _PRIVATE not in str(caught.value) and "groundroute" not in str(caught.value)
    assert _provider_logs(caplog) == []
