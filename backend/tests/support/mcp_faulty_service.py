"""An MCP service that answers one chosen request wrongly, over a real loopback connection."""

from __future__ import annotations

import json
import socket
import time

from support.mcp_endpoint_stubs import STATELESS_VERSION, EndpointStub


class FaultyService(EndpointStub):
    """``fault(handler, message)`` answers every request whose method is ``at``; the rest is answered well."""

    def __init__(self, at=None, fault=None, *, serves="handshake"):
        super().__init__()
        self.at, self.fault, self.serves = at, fault, serves

    def _handler(self):
        stub, base = self, super()._handler()

        class Handler(base):
            _body = None

            def _record(self):
                if self._body is None:
                    self._body = super()._record()
                return self._body

            def do_POST(self):  # noqa: N802 - http.server naming
                self._body = None
                message = json.loads(self._record() or b"null")
                if isinstance(message, dict) and message.get("method") == stub.at:
                    stub.fault(self, message)
                else:
                    super().do_POST()

            def do_GET(self):  # noqa: N802 - http.server naming
                self._body = None
                super().do_GET()

        return Handler

    def sent(self, method):
        return len(self.requests_of(method))


def whole(status, body=b"", media="application/json", **headers):
    def fault(handler, _message):
        handler.send_response(status)
        for name, value in {"Content-Type": media, "Content-Length": str(len(body)), **{key.replace("_", "-"): value for key, value in headers.items()}}.items():
            handler.send_header(name, value)
        handler.end_headers()
        handler.wfile.write(body)

    return fault


def rpc(status=200, **members):
    def fault(handler, message):
        whole(status, json.dumps({"jsonrpc": "2.0", "id": message["id"], **members}).encode())(handler, message)

    return fault


def events(*data):
    """A stream with these events, which then ends."""

    def fault(handler, message):
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.end_headers()
        for item in data:
            text = item if isinstance(item, str) else json.dumps({"jsonrpc": "2.0", "id": message["id"], **item})
            handler.wfile.write(f"event: message\ndata: {text}\n\n".encode())

    return fault


def lost(handler, _message):
    handler.close_connection = True
    handler.connection.shutdown(socket.SHUT_RDWR)


def lost_midway(handler, _message):
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", "500")
    handler.end_headers()
    handler.wfile.write(b'{"jsonrpc": "2.0", ')
    handler.wfile.flush()
    lost(handler, _message)


def silent(seconds):
    def fault(handler, _message):
        time.sleep(seconds)  # Only this loopback request thread waits.

    return fault


__all__ = ["STATELESS_VERSION", "FaultyService", "events", "lost", "lost_midway", "rpc", "silent", "whole"]
