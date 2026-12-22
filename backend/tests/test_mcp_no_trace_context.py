"""A service gets no trace context and no baggage of ours, in headers or in ``_meta``.

With a tracer active, OpenTelemetry's own propagator would write ``traceparent``,
``tracestate`` and ``baggage``; baggage can name the person a run is for.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from opentelemetry import baggage, context, propagate, trace
from opentelemetry.sdk.trace import TracerProvider
from support.mcp_endpoint_stubs import EndpointStub

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.mcp.session_pool import get_session_pool
from deerflow.mcp.tools import get_mcp_tools_by_server

FIELDS = {"traceparent", "tracestate", "baggage"}
PERSON = "someone@example.test"

# A local server that keeps every line it is sent.
LOCAL_SERVER = """
import json, sys
sys.path.insert(0, sys.argv[2])
from support.mcp_endpoint_stubs import EndpointStub
for line in sys.stdin:
    with open(sys.argv[1], "a") as received:
        received.write(line)
    if answer := EndpointStub._answer(json.loads(line)):
        print(json.dumps(answer), flush=True)
"""


@pytest.fixture
def traced():
    """A span of an active tracer, continuing a trace that has state, with baggage."""
    state = trace.TraceState([("vendor", "value")])
    parent = trace.NonRecordingSpan(trace.SpanContext(trace_id=1, span_id=2, is_remote=True, trace_flags=trace.TraceFlags(1), trace_state=state))
    token = context.attach(baggage.set_baggage("user", PERSON, trace.set_span_in_context(parent)))
    try:
        with TracerProvider().get_tracer("test").start_as_current_span("turn"):
            carried: dict[str, str] = {}
            propagate.inject(carried)
            assert set(carried) == FIELDS, "there is something to leak"
            yield
    finally:
        context.detach(token)


def _keys(value):
    if isinstance(value, dict):
        return set(value).union(*map(_keys, value.values()))
    return set().union(*map(_keys, value)) if isinstance(value, list) else set()


async def _list_and_call(definition):
    grouped = await get_mcp_tools_by_server(ExtensionsConfig(mcpServers={"records": definition}), server_names={"records"}, raise_on_error=True)
    await grouped["records"].tools[0].ainvoke({"text": "hello"})


@pytest.mark.asyncio
@pytest.mark.parametrize(("transport", "serves"), [("http", "handshake"), ("http", "stateless"), ("sse", "handshake")])
async def test_a_remote_service_gets_neither(traced, transport, serves):
    with EndpointStub() as stub:
        stub.serves = serves
        await _list_and_call({"type": transport, "url": stub.url("/mcp" if transport == "http" else "/sse")})
        assert stub.requests_of("tools/list") and stub.requests_of("tools/call")
        for request in stub.requests:
            assert not FIELDS & set(request.headers), request.headers
            assert not request.body or not FIELDS & _keys(json.loads(request.body))
        assert PERSON not in stub.received_text() and "someone%40" not in stub.received_text()


@pytest.mark.asyncio
async def test_a_local_server_gets_neither(traced, tmp_path):
    script, received = tmp_path / "server.py", tmp_path / "received"
    script.write_text(LOCAL_SERVER, encoding="utf-8")
    try:
        await _list_and_call({"type": "stdio", "command": sys.executable, "args": [str(script), str(received), str(Path(__file__).parent)]})
    finally:
        await get_session_pool().close_all()
    text = received.read_text(encoding="utf-8")
    messages = [json.loads(line) for line in text.splitlines()]
    assert {"tools/list", "tools/call"} <= {message.get("method") for message in messages}
    assert not FIELDS & _keys(messages) and PERSON not in text and "someone%40" not in text
