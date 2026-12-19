"""Offline recovery through production tools and real HTTPX transports."""

import asyncio
import json
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest

from deerflow.community.search_guard import SearchUnavailable
from deerflow.community.serper import tools


@pytest.fixture(params=["web_search", "image_search"])
def search(request, monkeypatch):
    name = request.param
    clients = []
    requests = []
    transports = []
    clock = SimpleNamespace(now=0.0, wall=1700000000.0, waits=[], elapsed=0.0, oversleep=0.0, jitter=1.0, ranges=[])
    real_client = httpx.AsyncClient

    async def sleep(delay):
        clock.waits.append(delay)
        clock.now += delay + clock.oversleep

    monkeypatch.setattr(tools, "time", SimpleNamespace(monotonic=lambda: clock.now, time=lambda: clock.wall), raising=False)
    # Only the tool module's view of asyncio changes: its retry sleep is ours, its off-loop reads stay real.
    monkeypatch.setattr(tools, "asyncio", SimpleNamespace(sleep=sleep, to_thread=asyncio.to_thread), raising=False)

    def uniform(low, high):
        clock.ranges.append((low, high))
        return low + (high - low) * clock.jitter

    monkeypatch.setattr(tools, "random", SimpleNamespace(uniform=uniform), raising=False)

    class Transport(httpx.MockTransport):
        closed = False

        async def aclose(self):
            self.closed = True
            await super().aclose()

    def run(outcomes, options=None, configured=True, direct=False):
        extra = {"api_key": "dummy-key", **(options or {})}
        monkeypatch.setenv("SERPER_API_KEY", "dummy-key")
        monkeypatch.setattr(tools, "get_app_config", lambda: SimpleNamespace(get_tool_config=lambda _: SimpleNamespace(model_extra=extra) if configured else None))

        def handle(req):
            requests.append(req)
            clock.now += clock.elapsed
            outcome = outcomes[min(len(requests) - 1, len(outcomes) - 1)]
            if isinstance(outcome, Exception):
                raise outcome
            if isinstance(outcome, tuple):
                return httpx.Response(outcome[0], headers={"Retry-After": outcome[1]})
            if outcome == 200:
                return httpx.Response(200, json={"organic": [{"link": "https://example.com/a"}, {"link": "https://ads.example.com/a"}], "images": [{"imageUrl": "https://example.com/a"}]})
            if outcome == "bad-json":
                return httpx.Response(200, text="broken")
            return httpx.Response(outcome)

        def client(**kwargs):
            transport = Transport(handle)
            transports.append(transport)
            result = real_client(transport=transport, **kwargs)
            clients.append(result)
            return result

        monkeypatch.setattr(tools.httpx, "AsyncClient", client)
        try:
            if direct:
                result = asyncio.run(tools._serper_post("https://google.serper.dev/search", "dummy-key", "news", 5, **(options or {})))
            else:
                arguments = {"query": " news "}
                if name == "web_search":
                    arguments["time_range"] = "week"
                result = json.loads(asyncio.run(getattr(tools, name + "_tool").ainvoke(arguments)))
        finally:
            # A failed call closes its client and transport as surely as a working one.
            assert all(client.is_closed for client in clients)
            assert all(transport.closed for transport in transports)
        return result

    def failure(*args, **kwargs):
        """The failure a call raises: the guard around the tool turns it into the one fixed sentence."""
        with pytest.raises(SearchUnavailable) as caught:
            run(*args, **kwargs)
        return caught.value

    run.failure = failure
    run.requests = requests
    run.clients = clients
    run.clock = clock
    run.name = name
    return run


@pytest.fixture
def non_utc_timezone(monkeypatch):
    if not hasattr(time, "tzset"):
        yield
        return
    try:
        with monkeypatch.context() as local_timezone:
            local_timezone.setenv("TZ", "GMT-8")
            time.tzset()
            yield
    finally:
        time.tzset()


@pytest.mark.parametrize("outcome", [502, 503, 504, (429, "0"), httpx.ConnectError("connect"), httpx.ConnectTimeout("connect")])
def test_transient_recovers(search, outcome):
    result = search([outcome, 200], {"max_retries": 1})
    assert "error" not in result
    assert len(search.requests) == 2


@pytest.mark.parametrize("configured", [True, False])
@pytest.mark.parametrize("outcome,failed", [(503, ("server", 503)), ((429, "0"), ("limit", 429)), (httpx.ConnectTimeout("connect"), ("no_answer", None))])
def test_default_single_attempt(search, configured, outcome, failed):
    failure = search.failure([outcome, 200], configured=configured)
    assert (failure.kind, failure.status) == failed
    assert len(search.requests) == 1
    assert search.clock.waits == []


def test_helper_recovery(search):
    assert "organic" in search([503, 200], {"max_retries": 1}, direct=True)
    assert len(search.requests) == 2


def test_exhaustion(search, caplog):
    failure = search.failure([503], {"max_retries": 3})
    assert (failure.kind, failure.status) == ("server", 503)
    assert len(search.requests) == 4
    assert search.clock.waits == [0.5, 1.0, 2.0]
    # Exhausting the retries is the guard's one line, not a second line from the tool.
    assert not caplog.records


@pytest.mark.parametrize(
    "outcome,failed",
    [
        (400, ("server", 400)),
        (401, ("refused", 401)),
        (403, ("refused", 403)),
        (429, ("limit", 429)),
        (500, ("server", 500)),
        ("bad-json", ("unreadable", None)),
        (httpx.ReadTimeout("read"), ("no_answer", None)),
        (httpx.WriteTimeout("write"), ("no_answer", None)),
        (httpx.ReadError("read"), ("no_answer", None)),
        (httpx.PoolTimeout("pool"), ("no_answer", None)),
    ],
)
def test_terminal(search, outcome, failed):
    failure = search.failure([outcome, 200], {"max_retries": 3})
    assert (failure.kind, failure.status) == failed
    assert len(search.requests) == 1


@pytest.mark.parametrize("field,value", [("max_retries", v) for v in [-1, 4, True, 1.0, "1", None]] + [("retry_budget_seconds", v) for v in [0, -1, True, "1", None, float("nan"), float("inf"), 301]])
def test_invalid_configuration(search, field, value):
    failure = search.failure([200], {field: value})
    assert (failure.kind, failure.status) == ("misconfigured", field)
    assert not search.requests
    assert not search.clients


@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize("hint,delay", [("0", 0.5), ("2", 2.0), ("Tue, 14 Nov 2023 22:13:22 GMT", 2.0), ("Tue, 14 Nov 2023 22:13:19 GMT", 0.5)])
def test_valid_hints(search, status, hint, delay):
    assert "error" not in search([(status, hint), 200], {"max_retries": 1})
    assert search.clock.waits == [delay]


@pytest.mark.parametrize("hint", ["", "-1", "1.5", "NaN", "inf", "tomorrow", "1, 2"])
@pytest.mark.parametrize("status", [429, 503])
def test_invalid_hints(search, hint, status):
    if status == 429:
        failure = search.failure([(status, hint), 200], {"max_retries": 1})
        assert (failure.kind, failure.status) == ("limit", 429)
    else:
        assert "error" not in search([(status, hint), 200], {"max_retries": 1})
    assert len(search.requests) == (1 if status == 429 else 2)


@pytest.mark.parametrize("status,kind", [(429, "limit"), (503, "server")])
@pytest.mark.parametrize("hint", ["31", "9" * 5000, "Tue, 14 Nov 2023 22:14:00 GMT"])
def test_hint_exceeds_budget(search, status, kind, hint):
    failure = search.failure([(status, hint), 200], {"max_retries": 1})
    assert (failure.kind, failure.status) == (kind, status)
    assert len(search.requests) == 1
    assert search.clock.waits == []


@pytest.mark.parametrize("elapsed,budget,attempts,waits", [(0, 1.5, 2, [0.5]), (1, 2, 2, [0.5]), (2, 1, 1, [])])
def test_single_deadline(search, elapsed, budget, attempts, waits):
    search.clock.elapsed = elapsed
    failure = search.failure([503], {"max_retries": 3, "retry_budget_seconds": budget})
    assert (failure.kind, failure.status) == ("server", 503)
    assert len(search.requests) == attempts
    assert search.clock.waits == waits


def test_oversleep_prevents_request(search):
    search.clock.oversleep = 2
    failure = search.failure([503, 200], {"max_retries": 1, "retry_budget_seconds": 1})
    assert (failure.kind, failure.status) == ("server", 503)
    assert len(search.requests) == 1


@pytest.mark.parametrize("outcome,failed", [(503, ("server", 503)), ((429, "0"), ("limit", 429)), (httpx.ConnectTimeout("connect"), ("no_answer", None))])
@pytest.mark.parametrize("budget,oversleep,waits", [(0.5, 0, []), (1, 2, [0.5])], ids=["before-backoff", "after-backoff"])
def test_budget_exhaustion_raises_the_last_failure_and_logs_nothing(search, caplog, outcome, failed, budget, oversleep, waits):
    """The budget stops the retries and the last failure stands; the one log line is the guard's, not the tool's."""
    search.clock.oversleep = oversleep
    failure = search.failure([outcome, 200], {"max_retries": 1, "retry_budget_seconds": budget})
    assert (failure.kind, failure.status) == failed
    assert len(search.requests) == 1
    assert search.clock.waits == waits
    assert not caplog.records
    assert "dummy-key" not in caplog.text and "news" not in caplog.text


def test_preserves_request_and_filters(search):
    result = search([503, 200], {"max_retries": 1, "max_results": 1, "include_domains": ["example.com"], "exclude_domains": ["ads.example.com"]})
    assert result["query"] == "news"
    assert result["total_results"] == 1
    first, second = search.requests
    assert first.content == second.content
    assert first.headers == second.headers
    assert first.headers["X-API-KEY"] == "dummy-key"
    expected = {"q": "news", "num": 1}
    if search.name == "web_search":
        expected.update(q="(news) (site:example.com) -site:ads.example.com", tbs="qdr:w")
        assert result["results"][0]["url"] == "https://example.com/a"
    assert json.loads(first.content) == expected


@pytest.mark.parametrize("endpoint_source", ["tool-config", "environment"])
def test_retry_keeps_configured_endpoint_and_key_through_reload(search, monkeypatch, endpoint_source):
    """A retry must not switch providers when config or environment changes."""
    options = {"max_retries": 1}
    if endpoint_source == "tool-config":
        options["base_url"] = " https://first.example/api/// "
        monkeypatch.setenv("SERPER_BASE_URL", "https://fallback.example")
    else:
        monkeypatch.setenv("SERPER_BASE_URL", " https://first.example/api/// ")
    original_sleep = tools.asyncio.sleep

    async def reload_during_backoff(delay):
        await original_sleep(delay)
        monkeypatch.setenv("SERPER_BASE_URL", "https://second.example/api")
        monkeypatch.setenv("SERPER_API_KEY", "second-provider-key")

        def reloaded_config():
            pytest.fail("Retries must use the captured tool configuration")

        monkeypatch.setattr(tools, "get_app_config", reloaded_config)

    monkeypatch.setattr(tools.asyncio, "sleep", reload_during_backoff)
    result = search([503, 200], options)

    assert "error" not in result
    assert len(search.requests) == 2
    route = "search" if search.name == "web_search" else "images"
    assert {str(request.url) for request in search.requests} == {f"https://first.example/api/{route}"}
    assert {request.headers["X-API-KEY"] for request in search.requests} == {"dummy-key"}
    assert search.requests[0].content == search.requests[1].content


def test_filtered_failure_reads_the_last_status_and_no_query(search):
    failure = search.failure([503], {"max_retries": 1, "include_domains": ["example.com"]})
    assert (failure.kind, failure.status) == ("server", 503)
    assert "news" not in str(failure) + repr(failure.args)
    assert len(search.requests) == 2


@pytest.mark.parametrize("options", [{"max_retries": 0}, {"retry_budget_seconds": 1}])
def test_budget_does_not_enable_retries(search, options):
    assert search.failure([503, 200], options).status == 503
    assert len(search.requests) == 1


def test_jitter_lower_bound(search):
    search.clock.jitter = 0
    search.failure([503], {"max_retries": 3})
    assert search.clock.waits == [0.25, 0.5, 1.0]
    assert search.clock.ranges == [(0.25, 0.5), (0.5, 1), (1, 2)]


def test_direct_invalid_options(search):
    failure = search.failure([200], {"max_retries": True}, direct=True)
    assert (failure.kind, failure.status) == ("misconfigured", "max_retries")
    assert not search.clients


def test_tool_schemas_unchanged():
    assert set(tools.web_search_tool.args_schema.model_json_schema()["properties"]) == {"query", "max_results", "time_range"}
    assert set(tools.image_search_tool.args_schema.model_json_schema()["properties"]) == {"query", "max_results"}


@pytest.mark.parametrize("outcome", [httpx.ConnectError("connect"), httpx.ConnectTimeout("connect")])
def test_connection_exhaustion(search, outcome):
    failure = search.failure([outcome], {"max_retries": 1})
    assert (failure.kind, failure.status) == ("no_answer", None)
    assert "connect" not in str(failure)
    assert len(search.requests) == 2


def test_last_status_on_budget_exhaustion(search):
    failure = search.failure([503, (429, "30"), 200], {"max_retries": 3})
    assert (failure.kind, failure.status) == ("limit", 429)
    assert len(search.requests) == 2
    assert search.clock.waits == [0.5]


@pytest.mark.parametrize("hint", ["Sun Nov  6 08:49:37 1994", "Sunday, 06-Nov-94 08:49:37 GMT"])
def test_legacy_http_date_is_valid(search, hint):
    result = search([(429, hint), 200], {"max_retries": 1})
    assert "error" not in result
    assert len(search.requests) == 2


@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize(
    "current,hint,delay",
    [
        (datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC), "Tue Nov 14 22:13:22 2023", 2.0),
        (datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC), "Tue Nov 14 22:13:19 2023", 0.5),
        (datetime(2023, 11, 5, 8, 49, 37, tzinfo=UTC), "Sun Nov  5 08:49:39 2023", 2.0),
        (datetime(2023, 11, 5, 8, 49, 37, tzinfo=UTC), "Sun Nov  5 08:49:36 2023", 0.5),
    ],
)
def test_asctime_hint_uses_utc_and_server_floor(search, non_utc_timezone, status, current, hint, delay):
    search.clock.wall = current.timestamp()
    assert "error" not in search([(status, hint), 200], {"max_retries": 1})
    assert len(search.requests) == 2
    assert search.clock.waits == [delay]


@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize(
    "hint,resolved",
    [
        ("Tuesday, 14-Nov-23 22:13:22 GMT", datetime(2023, 11, 14, 22, 13, 22, tzinfo=UTC)),
        ("Saturday, 14-Nov-26 22:13:20 GMT", datetime(2026, 11, 14, 22, 13, 20, tzinfo=UTC)),
        ("Sunday, 14-Nov-76 22:13:20 GMT", datetime(1976, 11, 14, 22, 13, 20, tzinfo=UTC)),
        ("Tuesday, 14-Nov-73 22:13:20 GMT", datetime(2073, 11, 14, 22, 13, 20, tzinfo=UTC)),
        ("Wednesday, 14-Nov-73 22:13:21 GMT", datetime(1973, 11, 14, 22, 13, 21, tzinfo=UTC)),
    ],
)
def test_rfc850_hint_year_window_and_scheduling(search, status, hint, resolved):
    floor = max(0.0, resolved.timestamp() - search.clock.wall)
    assert tools._retry_after(httpx.Response(status, headers={"Retry-After": hint})) == floor
    if floor >= 30:
        failure = search.failure([(status, hint), 200], {"max_retries": 1})
        assert (failure.kind, failure.status) == ("limit" if status == 429 else "server", status)
        assert len(search.requests) == 1
        assert search.clock.waits == []
    else:
        assert "error" not in search([(status, hint), 200], {"max_retries": 1})
        assert len(search.requests) == 2
        assert search.clock.waits == [max(0.5, floor)]


@pytest.mark.parametrize("hint", ["Wed, 21 Oct 2015 07:28:00 +0100", "Wed, 21 Oct 2015 07:28:00 UTC", "Wed, 21 Oct 2015 07:28 GMT"])
def test_email_dates_do_not_enable_429_retry(search, hint):
    failure = search.failure([(429, hint), 200], {"max_retries": 1})
    assert (failure.kind, failure.status) == ("limit", 429)
    assert len(search.requests) == 1
