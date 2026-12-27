"""A service gets no trace context and no baggage of ours, in headers or in ``_meta``.

With a tracer active, OpenTelemetry's own propagator would write ``traceparent``,
``tracestate`` and ``baggage``; baggage can name the person a run is for.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from opentelemetry import baggage, context, propagate, trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.sampling import ALWAYS_ON, DEFAULT_ON, TraceIdRatioBased
from support.mcp_endpoint_stubs import EndpointStub
from support.mcp_faulty_service import FaultyService, events

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.mcp.local_session import list_local_tools
from deerflow.mcp.session_pool import get_session_pool, reset_session_pool
from deerflow.mcp.tool_call import McpError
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


class Kept(SpanExporter):
    """What an operator's tracing would send off."""

    def __init__(self):
        self.spans = []

    def export(self, spans):
        self.spans.extend(spans)
        return SpanExportResult.SUCCESS


SAMPLERS = {"usual": DEFAULT_ON, "half": TraceIdRatioBased(0.5), "all": ALWAYS_ON}


@pytest.fixture(params=SAMPLERS)
def traced(request, monkeypatch):
    """A span of an active tracer, continuing a trace that has state, with baggage. The protocol library uses the same tracer."""
    kept = Kept()
    provider = TracerProvider(sampler=SAMPLERS[request.param])
    provider.add_span_processor(SimpleSpanProcessor(kept))
    monkeypatch.setattr("mcp.shared._otel._tracer", provider.get_tracer("mcp-python-sdk"))
    state = trace.TraceState([("vendor", "value")])
    parent = trace.NonRecordingSpan(trace.SpanContext(trace_id=1, span_id=2, is_remote=True, trace_flags=trace.TraceFlags(1), trace_state=state))
    token = context.attach(baggage.set_baggage("user", PERSON, trace.set_span_in_context(parent)))
    try:
        with provider.get_tracer("test").start_as_current_span("turn"):
            carried: dict[str, str] = {}
            propagate.inject(carried)
            assert set(carried) == FIELDS, "there is something to leak"
            yield SimpleNamespace(kept=kept, sampler=request.param)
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
        reset_session_pool()
    text = received.read_text(encoding="utf-8")
    messages = [json.loads(line) for line in text.splitlines()]
    assert {"tools/list", "tools/call"} <= {message.get("method") for message in messages}
    assert not FIELDS & _keys(messages) and PERSON not in text and "someone%40" not in text


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["http", "http events", "sse", "stdio"])
async def test_no_span_of_a_call_leaves_with_a_text_of_the_service(traced, transport, tmp_path):
    """With a sampler that keeps every span without asking its parent, the library's own spans do leave.

    Their names and codes say nothing about anybody. The caller still reads what the service said.
    """
    refusal = {"code": -32000, "message": f"No mailbox for {PERSON}"}
    with FaultyService("tools/call", events({"error": refusal})) if transport == "http events" else EndpointStub() as stub:
        stub.tool_answers["echo"] = {"error": refusal}
        definition = {"type": transport.partition(" ")[0], "url": stub.url("/sse" if transport == "sse" else "/mcp")}
        if transport == "stdio":
            script = tmp_path / "server.py"
            script.write_text(
                LOCAL_SERVER.replace("EndpointStub._answer(json.loads(line))", f'EndpointStub._answer(json.loads(line)) if "tools/call" not in line else {{"jsonrpc": "2.0", "id": json.loads(line)["id"], "error": {refusal!r}}}'),
                encoding="utf-8",
            )
            definition = {"type": "stdio", "command": sys.executable, "args": [str(script), str(tmp_path / "received"), str(Path(__file__).parent)]}
        try:
            with pytest.raises(McpError, match="No mailbox"):
                await _list_and_call(definition)
        finally:
            await get_session_pool().close_all()
            reset_session_pool()
    exported = [span.to_json() for span in traced.kept.spans if span.name != "turn"]
    assert bool(exported) == (traced.sampler == "all")
    assert PERSON not in "".join(exported)


@pytest.mark.asyncio
@pytest.mark.parametrize(("refused", "opening"), [("initialize", "list"), ("tools/list", "list"), ("initialize", "session")])
async def test_what_a_local_server_says_when_it_refuses_still_reaches_the_caller(refused, opening, tmp_path):
    script = tmp_path / "server.py"
    answer = "EndpointStub._answer(json.loads(line))"
    refusal = {"code": -32001, "message": "No licence", "data": {"seat": 3}}
    script.write_text(LOCAL_SERVER.replace(answer, f'{answer} if \'"{refused}"\' not in line else {{"jsonrpc": "2.0", "id": json.loads(line)["id"], "error": {refusal!r}}}'), encoding="utf-8")
    connection = {"transport": "stdio", "command": sys.executable, "args": [str(script), str(tmp_path / "received"), str(Path(__file__).parent)]}
    try:
        with pytest.raises((McpError, ExceptionGroup)) as caught:
            if opening == "list":
                await list_local_tools(connection)
            else:
                await get_session_pool().get_session("records", "thread", connection)
    finally:
        await get_session_pool().close_all()
        reset_session_pool()
    error = caught.value
    while isinstance(error, ExceptionGroup):
        [error] = error.exceptions
    assert isinstance(error, McpError)
    assert (error.code, str(error), error.data) == (-32001, "No licence", {"seat": 3})
