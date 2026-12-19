"""Unit tests for the Tencent Cloud Web Search API community provider."""

import asyncio
import json
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from deerflow.community.search_guard import UNAVAILABLE_MESSAGES, SearchUnavailable, guard_search_tool


def _invoke(tool, arguments):
    """Run an async tool to completion, as the agent does."""
    return asyncio.run(tool.ainvoke(arguments))


def _unavailable(tool, arguments) -> SearchUnavailable:
    """The failure a call raises; the guard around the tool says it in one fixed sentence."""
    with pytest.raises(SearchUnavailable) as caught:
        _invoke(tool, arguments)
    return caught.value


def _nothing_found(query: str, request_id: str | None = None) -> dict:
    found: dict[str, object] = {"query": query, "total_results": 0, "results": []}
    if request_id:
        found["request_id"] = request_id
    return found


def _tool_config(extras: dict | None) -> MagicMock:
    config = MagicMock()
    config.model_extra = extras
    return config


def _response(pages: list[object] | None = None, **extra: object) -> dict:
    response: dict[str, object] = {"RequestId": "request-123"}
    if pages is not None:
        response["Pages"] = pages
    response.update(extra)
    return {"Response": response}


def _mock_http_client(response: MagicMock):
    client = MagicMock()
    client.post = AsyncMock(return_value=response)
    context_manager = MagicMock()
    context_manager.__aenter__ = AsyncMock(return_value=client)
    context_manager.__aexit__ = AsyncMock(return_value=False)
    return client, context_manager


class TestTencentWsaApiKey:
    def test_config_key_takes_precedence_over_environment(self, monkeypatch):
        monkeypatch.setenv("TENCENTCLOUD_WSA_APIKEY", "environment-key")
        with patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config:
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "config-key"})

            from deerflow.community.tencent_wsa.tools import _get_api_key

            assert _get_api_key() == "config-key"

    def test_environment_key_is_used_as_fallback(self, monkeypatch):
        monkeypatch.setenv("TENCENTCLOUD_WSA_APIKEY", "environment-key")
        with patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config:
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": " "})

            from deerflow.community.tencent_wsa.tools import _get_api_key

            assert _get_api_key() == "environment-key"

    def test_missing_key_is_misconfigured_and_writes_no_log_of_its_own(self, monkeypatch, caplog):
        """The guard writes the one line for a failure; the provider's once-per-tool warning is gone."""
        monkeypatch.delenv("TENCENTCLOUD_WSA_APIKEY", raising=False)
        with patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config, caplog.at_level(logging.DEBUG):
            get_config.return_value.get_tool_config.return_value = _tool_config({})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            first = _unavailable(web_search_tool, {"query": "腾讯云"})
            second = _unavailable(web_search_tool, {"query": "腾讯云"})

        assert (first.kind, first.status) == ("misconfigured", "api_key")
        assert (second.kind, second.status) == ("misconfigured", "api_key")
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


class TestTencentWsaSearch:
    def test_search_normalizes_documented_pages_and_honors_config(self):
        page_one = json.dumps(
            {
                "title": "第一条",
                "url": "https://example.com/one",
                "passage": "摘要一",
                "date": "2026-08-27",
                "site": "示例站点",
                "score": 0.9,
            }
        )
        page_two = json.dumps(
            {
                "title": "第二条",
                "url": "https://example.com/two",
                "content": "动态摘要二",
            }
        )
        http_response = MagicMock()
        http_response.json.return_value = _response([page_one, page_two])
        client, context_manager = _mock_http_client(http_response)

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key", "max_results": 1, "mode": 2})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            result = json.loads(_invoke(web_search_tool, {"query": "  腾讯云搜索  ", "max_results": 99}))

        client.post.assert_called_once_with(
            "https://api.wsa.cloud.tencent.com/SearchPro",
            headers={
                "Authorization": "Bearer test-key",
                "Content-Type": "application/json; charset=utf-8",
            },
            json={"Query": "腾讯云搜索", "Mode": 2},
        )
        assert get_config.call_count == 1
        assert result == {
            "query": "腾讯云搜索",
            "total_results": 1,
            "request_id": "request-123",
            "results": [
                {
                    "title": "第一条",
                    "url": "https://example.com/one",
                    "snippet": "摘要一",
                    "date": "2026-08-27",
                    "site": "示例站点",
                    "score": 0.9,
                }
            ],
        }

    def test_search_omits_mode_when_not_configured(self):
        http_response = MagicMock()
        http_response.json.return_value = _response([json.dumps({"title": "结果", "passage": "摘要"})])
        client, context_manager = _mock_http_client(http_response)

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            _invoke(web_search_tool, {"query": "腾讯云"})

        assert client.post.call_args.kwargs["json"] == {"Query": "腾讯云"}

    def test_search_requests_supported_cnt_for_more_than_default_results(self):
        pages = [json.dumps({"title": f"结果 {index}", "passage": "摘要"}) for index in range(20)]
        http_response = MagicMock()
        http_response.json.return_value = _response(pages)
        client, context_manager = _mock_http_client(http_response)

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            result = json.loads(_invoke(web_search_tool, {"query": "腾讯云", "max_results": 20}))

        assert client.post.call_args.kwargs["json"] == {"Query": "腾讯云", "Cnt": 20}
        assert result["total_results"] == 20

    def test_empty_query_does_not_call_paid_api(self):
        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient") as client,
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            result = json.loads(_invoke(web_search_tool, {"query": "  "}))

        # Nothing was asked, so nothing was found: the search's own empty answer, not a failure.
        assert result == _nothing_found("")
        client.assert_not_called()

    def test_search_skips_malformed_pages_without_losing_valid_results(self):
        http_response = MagicMock()
        http_response.json.return_value = _response(["not-json", 42, json.dumps({"title": "有效结果", "url": "https://example.com", "passage": "摘要"})])
        _, context_manager = _mock_http_client(http_response)

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            result = json.loads(_invoke(web_search_tool, {"query": "腾讯云"}))

        assert result["total_results"] == 1
        assert result["results"][0]["title"] == "有效结果"

    @pytest.mark.parametrize(
        ("code", "kind"),
        [
            ("RequestLimitExceeded", "limit"),
            ("LimitExceeded.Quota", "limit"),
            ("ResourceInsufficient", "limit"),
            ("AuthFailure.SignatureFailure", "refused"),
            ("AuthFailure", "refused"),
            ("UnauthorizedOperation", "refused"),
            ("InternalError", "server"),
            ("FailedOperation.SomethingElse", "server"),
            ("InvalidParameter", "server"),
        ],
    )
    def test_response_error_is_a_failure_even_with_http_200_and_carries_only_its_code(self, code, kind):
        http_response = MagicMock()
        http_response.json.return_value = _response(Error={"Code": code, "Message": "do not expose this"})
        _, context_manager = _mock_http_client(http_response)

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            failure = _unavailable(web_search_tool, {"query": "腾讯云"})

        assert (failure.kind, failure.status) == (kind, code)
        everything = str(failure) + repr(failure.args) + repr(failure.sources)
        assert "do not expose this" not in everything
        assert "request-123" not in everything

    @pytest.mark.parametrize("code", [None, "", 42, "do not expose this", "has spaces and 腾讯", "a" * 81, "1StartsWithDigit", "line\nbreak", ["RequestLimitExceeded"]])
    def test_response_error_code_that_is_not_code_shaped_is_not_passed_on(self, code):
        """A ``Code`` that is free text, not an identifier, is the company's text: it reads as an unknown error."""
        http_response = MagicMock()
        http_response.json.return_value = _response(Error={"Code": code, "Message": "do not expose this"})
        _, context_manager = _mock_http_client(http_response)

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            failure = _unavailable(web_search_tool, {"query": "腾讯云"})

        assert (failure.kind, failure.status) == ("server", "UnknownError")

    def test_response_error_reaches_the_ai_and_the_log_as_one_sentence_and_one_code(self, caplog):
        """Through the guard: the AI reads the fixed sentence, the log the code; neither gets the message or request id."""
        http_response = MagicMock()
        http_response.json.return_value = _response(Error={"Code": "RequestLimitExceeded", "Message": "do not expose this"})
        _, context_manager = _mock_http_client(http_response)

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
            caplog.at_level(logging.DEBUG),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            guarded = guard_search_tool(web_search_tool, "deerflow.community.tencent_wsa.tools:web_search_tool", {})
            reply = _invoke(guarded, {"query": "腾讯云"})

        assert reply == UNAVAILABLE_MESSAGES["web_search"]
        lines = [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert len(lines) == 1 and "limit RequestLimitExceeded" in lines[0].getMessage()
        assert "do not expose this" not in caplog.text and "request-123" not in caplog.text and "腾讯云" not in caplog.text
        assert "do not expose this" not in reply and "request-123" not in reply

    def test_http_error_does_not_expose_upstream_body(self):
        response = MagicMock()
        response.status_code = 503
        response.text = "sensitive upstream diagnostic"
        http_response = MagicMock()
        http_response.raise_for_status.side_effect = httpx.HTTPStatusError("unavailable", request=MagicMock(), response=response)
        client, context_manager = _mock_http_client(http_response)

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            failure = _unavailable(web_search_tool, {"query": "腾讯云"})

        assert (failure.kind, failure.status) == ("server", 503)
        assert "sensitive" not in str(failure) + repr(failure.args)
        client.post.assert_called_once()

    @pytest.mark.parametrize(("status", "kind"), [(401, "refused"), (403, "refused"), (429, "limit"), (500, "server")])
    def test_each_http_status_reads_as_its_kind(self, status, kind):
        response = MagicMock()
        response.status_code = status
        http_response = MagicMock()
        http_response.raise_for_status.side_effect = httpx.HTTPStatusError(str(status), request=MagicMock(), response=response)
        _, context_manager = _mock_http_client(http_response)

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            failure = _unavailable(web_search_tool, {"query": "腾讯云"})

        assert (failure.kind, failure.status) == (kind, status)

    def test_transport_error_is_no_answer_without_its_text(self):
        client, context_manager = _mock_http_client(MagicMock())
        client.post.side_effect = httpx.ConnectError("boom from private-host.invalid")

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            failure = _unavailable(web_search_tool, {"query": "腾讯云"})

        assert (failure.kind, failure.status) == ("no_answer", None)
        assert "boom" not in str(failure) and "private-host" not in str(failure)
        assert failure.__cause__ is None

    @pytest.mark.parametrize("body", [["not", "an", "object"], {"no": "Response"}, {"Response": "not-an-object"}])
    def test_reply_without_a_response_object_is_unreadable(self, body):
        http_response = MagicMock()
        http_response.json.return_value = body
        _, context_manager = _mock_http_client(http_response)

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            failure = _unavailable(web_search_tool, {"query": "腾讯云"})

        assert (failure.kind, failure.status) == ("unreadable", None)

    def test_malformed_json_is_unreadable(self):
        http_response = MagicMock()
        http_response.json.side_effect = json.JSONDecodeError("Expecting value", "doc", 0)
        _, context_manager = _mock_http_client(http_response)

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            failure = _unavailable(web_search_tool, {"query": "腾讯云"})

        assert (failure.kind, failure.status) == ("unreadable", None)

    def test_a_stray_exception_reads_the_fixed_sentence_through_the_guard(self):
        """The tool no longer turns an exception it did not expect into text; the guard does."""
        client, context_manager = _mock_http_client(MagicMock())
        client.post.side_effect = Exception("boom from private-host.invalid")

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            guarded = guard_search_tool(web_search_tool, "deerflow.community.tencent_wsa.tools:web_search_tool", {})
            reply = _invoke(guarded, {"query": "腾讯云"})

        assert reply == UNAVAILABLE_MESSAGES["web_search"]

    def test_non_list_pages_is_unreadable(self):
        http_response = MagicMock()
        http_response.json.return_value = _response("not-a-list")
        _, context_manager = _mock_http_client(http_response)

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            failure = _unavailable(web_search_tool, {"query": "腾讯云"})

        assert (failure.kind, failure.status) == ("unreadable", None)
        assert "request-123" not in str(failure) + repr(failure.args)

    @pytest.mark.parametrize("pages", [["junk", 3, None], [12345], [[]], [False], ["not-json"]])
    def test_pages_without_any_usable_objects_are_unreadable(self, pages, caplog):
        """A non-empty Pages container holding no usable page is malformed, not an empty search.

        Reading it as nothing found would tell the agent the query
        legitimately matched nothing, hiding a broken upstream payload.
        """
        http_response = MagicMock()
        http_response.json.return_value = _response(pages)
        _, context_manager = _mock_http_client(http_response)

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
            caplog.at_level(logging.DEBUG),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            failure = _unavailable(web_search_tool, {"query": "腾讯云"})

        assert (failure.kind, failure.status) == ("unreadable", None)
        # The skipped entries are debug lines; the one line a failure writes is the guard's.
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    def test_pages_with_some_usable_objects_keep_them(self):
        """One usable page among malformed entries keeps the existing skip-and-keep behavior."""
        http_response = MagicMock()
        http_response.json.return_value = _response(["not-json", 42, {"title": "Kept", "url": "https://example.com", "content": "Body"}])
        _, context_manager = _mock_http_client(http_response)

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            result = json.loads(_invoke(web_search_tool, {"query": "腾讯云"}))

        assert result["total_results"] == 1
        assert result["results"][0]["title"] == "Kept"

    def test_empty_and_missing_pages_keep_no_results(self):
        """A missing or empty Pages container stays a legitimate empty search."""
        for pages in ([], None):
            http_response = MagicMock()
            http_response.json.return_value = _response(pages)
            _, context_manager = _mock_http_client(http_response)

            with (
                patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
                patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
            ):
                get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key"})

                from deerflow.community.tencent_wsa.tools import web_search_tool

                result = json.loads(_invoke(web_search_tool, {"query": "腾讯云"}))

            # Nothing found is the search's own answer, with the request id it has on any other answer.
            assert result == _nothing_found("腾讯云", "request-123")


class TestTencentWsaConfiguration:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (3, 3),
            ("7", 7),
            (True, 5),
            (2.9, 5),
            (0, 5),
            (-1, 5),
            (500, 50),
            ("bad", 5),
            # str.isdigit() is true for these, but int() raises ValueError (#6921).
            ("²", 5),
            ("1²", 5),
            # Valid non-ASCII decimal digits must still parse.
            ("٣", 3),
        ],
    )
    def test_coerce_max_results(self, value, expected):
        from deerflow.community.tencent_wsa.tools import _coerce_max_results

        assert _coerce_max_results(value) == expected

    def test_configured_unparseable_digit_max_results_falls_back(self):
        """Config max_results that passes isdigit but fails int must not crash invoke."""
        page = json.dumps(
            {
                "title": "ok",
                "url": "https://example.com",
                "content": "snippet",
            },
            ensure_ascii=False,
        )
        http_response = MagicMock()
        http_response.json.return_value = _response([page])
        _client, context_manager = _mock_http_client(http_response)

        with (
            patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config,
            patch("deerflow.community.tencent_wsa.tools.httpx.AsyncClient", return_value=context_manager),
        ):
            get_config.return_value.get_tool_config.return_value = _tool_config({"api_key": "test-key", "max_results": "²"})

            from deerflow.community.tencent_wsa.tools import web_search_tool

            result = json.loads(_invoke(web_search_tool, {"query": "腾讯云"}))

        assert "error" not in result
        assert result["query"] == "腾讯云"
        assert result["total_results"] == 1
        assert result["results"][0]["title"] == "ok"

    @pytest.mark.parametrize("value", (None, "2", True, 2.0, "bad", -1, 3))
    def test_invalid_mode_is_omitted(self, value):
        with patch("deerflow.community.tencent_wsa.tools.get_app_config") as get_config:
            extras = {} if value is None else {"mode": value}
            get_config.return_value.get_tool_config.return_value = _tool_config(extras)

            from deerflow.community.tencent_wsa.tools import _get_mode

            assert _get_mode() is None
