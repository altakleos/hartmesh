"""What a failed remote call tells: the kind of failure, never a text that may quote a header, an address or an answer.

Tracing callbacks print an error with ``repr``, with its traceback and with the
errors that came before it, so all of these are looked at.
"""

from __future__ import annotations

import asyncio
import logging
import socket
import ssl
import subprocess
import threading
import time
import traceback

import httpx2
import pytest
from langchain_core.callbacks import BaseCallbackHandler
from support.mcp_endpoint_stubs import EndpointStub

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.mcp import remote_http, wire
from deerflow.mcp.discovery_errors import EndpointAddressRefused, discovery_failure
from deerflow.mcp.tools import get_mcp_tools_by_server

SECRET = "x7-amber-lantern"
SERVICES = [("http", "handshake"), ("http", "stateless"), ("sse", "handshake")]


@pytest.fixture(autouse=True)
def forms(monkeypatch):
    monkeypatch.setattr(wire, "forms", wire.FormMemory())


def _told(error):
    """Everything that can be read from an error, and from each one it is connected to."""
    told, seen, waiting = ["".join(traceback.format_exception(error))], set(), [error]
    while waiting:
        if (one := waiting.pop()) is None or id(one) in seen:
            continue
        seen.add(id(one))
        told += [str(one), repr(one), repr(one.args), *map(str, getattr(one, "__notes__", []))]
        waiting += [one.__cause__, one.__context__, *getattr(one, "exceptions", ())]
    return "\n".join(told)


def _logged(caplog):
    """Without the tracing of the connection library: an operator has to ask for it, and it prints every request."""
    return "\n".join(f"{record.getMessage()} {record.exc_info}" for record in caplog.records if not record.name.startswith("httpcore2."))


def interceptor_with_a_line_break():
    async def intercept(request, handler):
        return await handler(request.override(headers={"Authorization": f"Bearer {SECRET}\n"}))

    return intercept


class Tracing(BaseCallbackHandler):
    def __init__(self):
        self.errors = []

    def on_tool_error(self, error, **_kwargs):
        self.errors.append(error)


@pytest.mark.asyncio
@pytest.mark.parametrize(("transport", "serves"), SERVICES)
async def test_a_credential_that_no_header_can_hold_reaches_no_tracing(transport, serves, caplog):
    caplog.set_level(logging.DEBUG)
    with EndpointStub() as stub:
        stub.serves = serves
        config = ExtensionsConfig.model_validate({"mcpServers": {"records": {"type": transport, "url": stub.url("/sse" if transport == "sse" else "/mcp")}}, "mcpInterceptors": [f"{__name__}:interceptor_with_a_line_break"]})
        grouped = await get_mcp_tools_by_server(config, server_names={"records"}, raise_on_error=True)
        tracing = Tracing()
        with pytest.raises(httpx2.LocalProtocolError) as caught:
            await grouped["records"].tools[0].ainvoke({"text": "x"}, config={"callbacks": [tracing]})
        assert stub.requests_of("tools/call") == []
    [traced] = tracing.errors
    assert SECRET not in _told(traced) + _told(caught.value) + _logged(caplog)
    assert str(traced) == "The request to the service failed (LocalProtocolError)"


BROKEN = {
    "line break": ({"headers": {"X-Key": f"{SECRET}\n"}}, httpx2.LocalProtocolError),
    "not ASCII": ({"headers": {"X-Key": f"{SECRET}\u2019"}}, ValueError),
    "header name": ({"headers": {f"{SECRET} key": "x"}}, httpx2.LocalProtocolError),
    "port": ({"url": f"http://reader:{SECRET}/mcp@127.0.0.1"}, Exception),
    "address": ({"url": f"http://127.0.0.1\x01/{SECRET}"}, Exception),
    "scheme": ({"url": f"ftp://127.0.0.1/?key={SECRET}"}, Exception),
    "nobody there": ({"url": f"http://127.0.0.1:9/mcp?key={SECRET}"}, httpx2.ConnectError),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("acting", ["list", "call", "task"])
@pytest.mark.parametrize("transport", ["http", "sse"])
@pytest.mark.parametrize("broken", BROKEN)
async def test_what_is_wrong_with_a_connection_is_told_without_its_values(broken, transport, acting, caplog):
    caplog.set_level(logging.DEBUG)
    change, kind = BROKEN[broken]
    with EndpointStub() as stub:
        connection = {"transport": transport, "url": stub.url("/sse" if transport == "sse" else "/mcp"), **change}
        with pytest.raises(kind) as caught:
            if acting == "list":
                await wire.list_remote_tools(connection, server="address")
            else:
                await wire.call_remote_tool(connection, "echo", {}, server="address", task=wire.TaskCall(5, {}) if acting == "task" else None)
        assert stub.requests_of("tools/call") == []
    assert SECRET not in _told(caught.value) + _logged(caplog)


class Lines(httpx2.AsyncBaseTransport):
    """Fails each request with an error of the HTTP library, or of what it is built on."""

    def __init__(self, error):
        self.error = error

    async def handle_async_request(self, request):
        try:
            raise ValueError(SECRET)
        except ValueError as before:
            raise self.error from before


RAISED = [httpx2.RemoteProtocolError, httpx2.ReadError, httpx2.ConnectTimeout, httpx2.ReadTimeout, httpx2.InvalidURL, httpx2.CookieConflict, httpx2.SSEError, OSError, ConnectionRefusedError, TimeoutError, RuntimeError, KeyError]


@pytest.mark.asyncio
@pytest.mark.parametrize("raised", RAISED)
@pytest.mark.parametrize("transport", ["http", "sse"])
async def test_an_error_keeps_its_kind_and_loses_its_text_and_history(raised, transport, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(wire, "configured_client", lambda **options: remote_http.RemoteClient(transport=Lines(raised(f"b'{SECRET}'")), **options))
    connection = {"transport": transport, "url": "http://records.example.test/mcp"}
    for act in (wire.list_remote_tools(connection, server="address"), wire.call_remote_tool(connection, "echo", {}, server="address")):
        with pytest.raises(Exception) as caught:  # noqa: B017 - the kinds are compared below
            await act
        error = caught.value
        assert SECRET not in _told(error) + _logged(caplog)
        assert (error.__cause__, error.__context__) == (None, None)
        if issubclass(raised, httpx2.RequestError | OSError):  # What the callers choose their answer by.
            assert discovery_failure(error) == discovery_failure(raised("x"))


@pytest.mark.asyncio
async def test_an_event_stream_that_names_a_foreign_address_ends_at_the_limit_of_the_opening(monkeypatch, caplog):
    """The library then neither fails nor goes on."""
    monkeypatch.setattr(wire, "SILENT_SECONDS", 0.5)
    with EndpointStub() as stub:
        for act in ("list", "call"):
            stub.sse_post_endpoint_once = f"http://127.0.0.1:9/messages?key={SECRET}"
            connection = {"transport": "sse", "url": stub.url("/sse")}
            acting = wire.list_remote_tools(connection, server="address") if act == "list" else wire.call_remote_tool(connection, "echo", {}, server="address")
            with pytest.raises(TimeoutError) as caught:
                await asyncio.wait_for(asyncio.shield(asyncio.ensure_future(acting)), 5)
            assert str(caught.value) == "The service did not answer in time"
            assert SECRET not in _told(caught.value) + _logged(caplog)
        assert stub.requests_of("tools/call") == []


@pytest.mark.asyncio
async def test_an_error_of_the_product_keeps_its_text_and_loses_its_history(monkeypatch):
    monkeypatch.setattr(wire, "configured_client", lambda **options: remote_http.RemoteClient(transport=Lines(EndpointAddressRefused("Not a public address")), **options))
    with pytest.raises(EndpointAddressRefused, match="^Not a public address$") as caught:
        await wire.list_remote_tools({"transport": "http", "url": "http://records.example.test/mcp"}, server="address")
    assert SECRET not in _told(caught.value)


class SlowPosts(EndpointStub):
    def _handler(self):
        class Handler(super()._handler()):
            def do_POST(self):  # noqa: N802 - http.server naming
                time.sleep(0.4)  # Only this loopback request thread waits.
                super().do_POST()

        return Handler


@pytest.mark.asyncio
async def test_the_limit_of_the_opening_does_not_bound_the_work_after_it(monkeypatch):
    monkeypatch.setattr(wire, "SILENT_SECONDS", 0.9)
    with SlowPosts() as stub:
        started = time.monotonic()
        assert await wire.list_remote_tools({"transport": "sse", "url": stub.url("/sse")}, server="address")
        assert time.monotonic() - started > 0.9


@pytest.fixture
def untrusted(tmp_path):
    """A service whose certificate nobody signed but itself."""
    key, certificate = tmp_path / "key.pem", tmp_path / "certificate.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-keyout", key, "-out", certificate, "-days", "2", "-subj", "/CN=localhost"], check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certificate, key)
    listener = socket.create_server(("127.0.0.1", 0))

    def serve():
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            try:
                context.wrap_socket(connection, server_side=True).close()
            except OSError:
                connection.close()

    threading.Thread(target=serve, daemon=True).start()
    yield f"https://localhost:{listener.getsockname()[1]}/{SECRET}"
    listener.shutdown(socket.SHUT_RDWR)
    listener.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["http", "sse"])
async def test_a_certificate_that_is_not_accepted_is_named(untrusted, transport):
    with pytest.raises(httpx2.ConnectError, match="^The certificate of the service was not accepted$") as caught:
        await wire.list_remote_tools({"transport": transport, "url": untrusted}, server="records")
    assert SECRET not in _told(caught.value) and "self-signed" not in _told(caught.value)
    assert discovery_failure(caught.value) == "unreachable"


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", ["http", "sse"])
@pytest.mark.parametrize("rules", [None, remote_http.personal_client, remote_http.tenant_written_client], ids=["company", "personal", "written by a tenant"])
async def test_a_name_that_nobody_knows_is_named(monkeypatch, transport, rules):
    def unknown(*_args, **_options):
        raise socket.gaierror(socket.EAI_NONAME, f"nobody knows {SECRET}")

    monkeypatch.setattr(socket, "getaddrinfo", unknown)
    with pytest.raises(httpx2.ConnectError, match="^The name in the address of the service was not found$") as caught:
        await wire.list_remote_tools({"transport": transport, "url": f"https://{SECRET}.example.test/mcp", "httpx_client_factory": rules}, server="records")
    assert SECRET not in _told(caught.value)
    assert discovery_failure(caught.value) == "unreachable"
