"""What becomes of a remote connection when one of its requests goes wrong.

For each kind of failure and each request: one plain error that keeps its
status, no action done twice, no waiting where there is nothing to wait for,
and no text of the service in the error or the log.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

import httpx2
import pytest
from support.mcp_faulty_service import FaultyService, events, lost, lost_midway, rpc, silent, whole

from deerflow.mcp import remote_http, wire
from deerflow.mcp.call_outcome import CallOutcomeUnknown
from deerflow.mcp.discovery_errors import EndpointAddressRefused
from deerflow.mcp.service_connections import http_status_of
from deerflow.mcp.tool_call import McpError

MARKER = "x7-amber-lantern"
NOTE = json.dumps({"note": MARKER}).encode()

# fault, the type of the error, its status, its code
FAULTS = {
    "401": (whole(401), httpx2.HTTPStatusError, 401, None),
    "401-with-a-body": (whole(401, NOTE), httpx2.HTTPStatusError, 401, None),
    "401-with-a-refusal": (rpc(401, error={"code": -32001, "message": MARKER}), httpx2.HTTPStatusError, 401, None),
    "403": (whole(403, NOTE), httpx2.HTTPStatusError, 403, None),
    "404": (whole(404, NOTE), httpx2.HTTPStatusError, 404, None),
    "429": (whole(429, NOTE), httpx2.HTTPStatusError, 429, None),
    "500": (whole(500, NOTE), httpx2.HTTPStatusError, 500, None),
    "503": (whole(503, NOTE), httpx2.HTTPStatusError, 503, None),
    "elsewhere": (whole(307, Location=f"http://127.0.0.1:9/{MARKER}"), httpx2.HTTPStatusError, 307, None),
    "another-method": (whole(302, Location="/mcp"), httpx2.HTTPStatusError, 302, None),
    "lost": (lost, httpx2.TransportError, None, None),
}
# These need an answer to the request itself, which ``sse`` never gives.
ANSWERS = {
    "400-refusal": (rpc(400, error={"code": -32602, "message": "no such thing"}), McpError, None, -32602),
    "lost-midway": (lost_midway, httpx2.TransportError, None, None),
    "stream-lost": (events({"method": "notifications/message", "params": {"level": "info", "data": MARKER}}), httpx2.TransportError, None, None),
    "unreadable": (whole(200, b'{"' + MARKER.encode()), ValueError, None, None),
    "unreadable-event": (events('{"' + MARKER), ValueError, None, None),
    "a-page": (whole(200, NOTE, "text/html"), ValueError, None, None),
}
REQUESTS = [("handshake", "initialize"), ("handshake", "tools/list"), ("handshake", "tools/call"), ("stateless", "tools/list"), ("stateless", "tools/call")]


@pytest.fixture(autouse=True)
def forms(monkeypatch):
    monkeypatch.setattr(wire, "forms", wire.FormMemory())


def _connection(service, path="/mcp"):
    return {"transport": "sse" if path == "/sse" else "http", "url": service.url(path) + f"?key={MARKER}", "headers": {"X-Key": MARKER}}


async def _use(connection, method):
    if method in ("initialize", "tools/list"):
        return await wire.list_remote_tools(connection, server="address")
    return await wire.call_remote_tool(connection, "echo", {"text": "x"}, server="address")


async def _failure(service, connection, method):
    started = time.monotonic()
    with pytest.raises(Exception) as caught:  # noqa: B017 - the type is what the callers look at
        await _use(connection, method)
    assert service.sent("tools/call") <= 1
    return caught.value, time.monotonic() - started


def _assert_plain(error, expected, method, caplog):
    kind, status, code = expected
    if method == "tools/call" and (kind not in (httpx2.HTTPStatusError, McpError) or (status or 400) // 100 != 4):
        kind, status, code = CallOutcomeUnknown, None, None  # It arrived, and nobody said that it was refused.
    assert isinstance(error, kind), repr(error)
    assert (http_status_of(error), getattr(error, "code", None)) == (status, code)
    assert MARKER not in str(error) + repr(error) + caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(("serves", "method"), REQUESTS)
@pytest.mark.parametrize("fault", [*FAULTS, *ANSWERS])
async def test_a_failed_request_ends_as_one_plain_error(fault, serves, method, caplog):
    caplog.set_level(logging.DEBUG, logger="deerflow")
    answer, *expected = {**FAULTS, **ANSWERS}[fault]
    with FaultyService(method, answer, serves=serves) as service:
        error, seconds = await _failure(service, _connection(service), method)
    _assert_plain(error, expected, method, caplog)
    assert seconds < 1


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["initialize", "tools/list", "tools/call"])
@pytest.mark.parametrize("fault", FAULTS)
async def test_a_message_refused_beside_an_event_stream_ends_as_one_plain_error(fault, method, caplog):
    caplog.set_level(logging.DEBUG, logger="deerflow")
    answer, *expected = FAULTS[fault]
    with FaultyService(method, answer) as service:
        error, seconds = await _failure(service, _connection(service, "/sse"), method)
    _assert_plain(error, expected, method, caplog)
    assert seconds < 1


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", ["handshake", "stateless"])
async def test_a_redirect_within_the_service_is_followed_and_the_call_arrives_once(serves, caplog):
    """Many services answer ``/mcp`` with a redirect to ``/mcp/``."""
    with FaultyService(serves=serves) as service:
        service.redirects["/old"] = "/mcp"
        connection = _connection(service, "/old")
        [tool] = await wire.list_remote_tools(connection, server="address")
        answer = await wire.call_remote_tool(connection, tool.name, {"text": "x"}, server="address")
        assert answer.content[0].text == "echo:x"
        assert [request.path.partition("?")[0] for request in service.requests if b'"tools/call"' in request.body] == ["/old", "/mcp"]
    assert "one call left" not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [whole(400, NOTE), whole(500), lost])
async def test_a_notification_that_fails_costs_the_call_nothing(fault):
    with FaultyService("notifications/initialized", fault) as service:
        answer = await _use(_connection(service), "tools/call")
        assert answer.content[0].text == "echo:x" and service.sent("tools/call") == 1


@pytest.mark.asyncio
async def test_redirects_without_end_are_given_up():
    with FaultyService() as service:
        service.redirects["/round"] = "/round"
        error, _ = await _failure(service, _connection(service, "/round"), "tools/list")
        assert http_status_of(error) == 307 and len(service.requests) < 100


@pytest.mark.asyncio
async def test_a_call_that_left_twice_is_written_to_the_log(monkeypatch, caplog):
    count = remote_http.RemoteClient._count

    def twice(client, request, asked):
        count(client, request, asked)
        count(client, request, asked)

    monkeypatch.setattr(remote_http.RemoteClient, "_count", twice)
    with FaultyService() as service:
        await _use(_connection(service), "tools/call")
    assert "one call left 2 times for server=address" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [*FAULTS, *ANSWERS])
async def test_a_failed_question_costs_the_call_nothing(fault):
    """A 401 to the question may be about the form; the handshake decides."""
    with FaultyService("server/discover", {**FAULTS, **ANSWERS}[fault][0]) as service:
        answer = await _use(_connection(service), "tools/call")
        assert answer.content[0].text == "echo:x"
        assert [service.sent(method) for method in ("server/discover", "initialize", "tools/call")] == [1, 1, 1]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/mcp", "/sse"])
async def test_silence_ends_and_the_call_is_not_repeated(path, monkeypatch):
    monkeypatch.setattr(wire, "SILENT_SECONDS", 0.3)
    fault = silent(1) if path == "/mcp" else whole(202)
    with FaultyService("tools/call", fault) as service:
        error, seconds = await _failure(service, _connection(service, path), "tools/call")
        assert seconds < 2 and isinstance(error, CallOutcomeUnknown), repr(error)


@pytest.mark.asyncio
async def test_a_stream_that_never_ends_stops_at_the_limit_of_a_call(monkeypatch):
    monkeypatch.setattr(wire, "CALL_SECONDS", 0.5)

    def chatter(handler, _message):
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.end_headers()
        try:
            for _ in range(100):
                handler.wfile.write(b": still here\n\n")
                handler.wfile.flush()
                time.sleep(0.05)
        except OSError:
            pass

    with FaultyService("tools/call", chatter) as service:
        error, seconds = await _failure(service, _connection(service), "tools/call")
        assert isinstance(error, TimeoutError) and seconds < 2


@pytest.mark.asyncio
async def test_a_refused_address_is_named_as_such_and_nothing_is_sent():
    with FaultyService() as service:
        connection = {**_connection(service), "httpx_client_factory": remote_http.personal_client}
        for method in ("tools/list", "tools/call"):
            error, _ = await _failure(service, connection, method)
            assert isinstance(error, EndpointAddressRefused)
        assert service.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/mcp", "/sse"])
@pytest.mark.parametrize("result", [{}, {"content": None}, {"content": [{"type": "text"}, {"type": "text", "text": "done"}, 7]}, {"content": [], "structuredContent": {"rows": "many"}}])
async def test_an_answer_that_breaks_the_rules_is_no_failure(path, result):
    """The action was done. An error here would have it done again."""
    with FaultyService() as service:
        service.output_schema = {"type": "object", "properties": {"rows": {"type": "integer"}}, "required": ["rows"]}
        service.tool_answers["echo"] = {"result": result}
        answer = await _use(_connection(service, path), "tools/call")
    assert not answer.isError and answer.structuredContent == result.get("structuredContent")


@pytest.mark.asyncio
@pytest.mark.parametrize("form", ["plain", "event"])
@pytest.mark.parametrize(("megabytes", "passes"), [(3, True), (33, False)])
async def test_large_answers_pass_and_enormous_ones_do_not(form, megabytes, passes):
    text = "x" * (megabytes * 1024 * 1024)
    result = {"result": {"content": [{"type": "text", "text": text}]}}
    with FaultyService("tools/call", events(result) if form == "event" else rpc(**result)) as service:
        if passes:
            assert (await _use(_connection(service), "tools/call")).content[0].text == text
        else:
            error, _ = await _failure(service, _connection(service), "tools/call")
            assert isinstance(error, CallOutcomeUnknown) and len(str(error)) < 200


@pytest.mark.asyncio
async def test_a_broken_answer_stream_is_resumed_a_few_times_only():
    """The service may still answer. Asking for the answer again is not sending the call again."""
    with FaultyService("tools/call", None) as service:

        def broken(handler, _message):
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.end_headers()
            handler.wfile.write(b"id: 1\nretry: 1\ndata:\n\n")

        service.fault = broken
        handler = service._server.RequestHandlerClass
        handler.do_GET = lambda self: (self._record(), broken(self, None))
        error, seconds = await _failure(service, _connection(service), "tools/call")
        resumed = [request for request in service.requests if "last-event-id" in request.headers]
    assert isinstance(error, CallOutcomeUnknown) and len(resumed) == remote_http._MOST_RESUMPTIONS and seconds < 5


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", ["handshake", "stateless"])
async def test_three_people_at_once_get_their_own_answers(serves):
    with FaultyService(serves=serves) as service:
        connections = [{"transport": "http", "url": service.url("/mcp"), "headers": {"X-Person": str(number)}} for number in range(3)]
        await wire.list_remote_tools(connections[0], server="address")
        service.requests.clear()
        answers = await asyncio.gather(*(wire.call_remote_tool(connection, "echo", {"text": str(number)}, server="address") for number, connection in enumerate(connections)))
        assert [answer.content[0].text for answer in answers] == ["echo:0", "echo:1", "echo:2"]
        sent = [(request.headers["x-person"], json.loads(request.body)) for request in service.requests if request.method == "POST"]
    called = [(person, message["params"]["arguments"]["text"]) for person, message in sent if message["method"] == "tools/call"]
    assert sorted(called) == [("0", "0"), ("1", "1"), ("2", "2")]
    greeted = sorted(person for person, message in sent if message["method"] == "initialize")
    assert greeted == (["0", "1", "2"] if serves == "handshake" else [])


@pytest.mark.asyncio
async def test_a_broken_tool_does_not_cost_the_other_two(caplog):
    tools = [{"name": "first", "inputSchema": {"type": "object"}}, {"name": f"second {MARKER}", "inputSchema": "none"}, {"name": "third", "inputSchema": {"type": "object"}}]
    with FaultyService("tools/list", rpc(result={"tools": tools})) as service:
        listed = await _use(_connection(service), "tools/list")
    assert [tool.name for tool in listed] == ["first", "third"]
    assert "was left out" in caplog.text and MARKER not in caplog.text


@pytest.mark.asyncio
async def test_no_line_of_the_library_carries_a_text_or_a_session():
    """At every level, whatever a log handler asks for."""
    lines = []

    class Everything(logging.Handler):
        def emit(self, record):
            lines.append(self.format(record))

    everything = Everything(0)
    loggers = [logging.getLogger(name) for name in ("", "mcp", "client", "mcp.client.streamable_http")]
    levels = [logger.level for logger in loggers[2:]]
    loggers[0].addHandler(everything)
    try:
        for fault in ("unreadable-event", "stream-lost", "500"):
            with FaultyService("tools/call", ANSWERS.get(fault, FAULTS.get(fault))[0]) as service:
                service._server.RequestHandlerClass.extra = MARKER
                await _failure(service, {"transport": "http", "url": service.url("/mcp"), "headers": {"X-Key": MARKER}}, "tools/call")
    finally:
        loggers[0].removeHandler(everything)
        for logger, level in zip(loggers[2:], levels, strict=True):
            logger.setLevel(level)
    assert any("the protocol library reported a problem" in line for line in lines)
    assert MARKER not in "\n".join(lines)


def test_only_the_librarys_lines_are_replaced_under_a_name_that_others_use(caplog):
    logger = logging.getLogger("client")
    for path in ("/lib/mcp/client/session.py", "/app/client.py"):
        logger.handle(logger.makeRecord("client", logging.WARNING, path, 7, f"{path} {MARKER}", (), None))
    assert caplog.text.count(MARKER) == 1 and f"/app/client.py {MARKER}" in caplog.text
    assert "a problem at session:7" in caplog.text
