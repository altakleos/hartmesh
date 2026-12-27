"""Services that take a ``tools/call`` and then reset the connection, on real sockets.

``cut`` says when: ``"at once"``, before any answer, or ``"midway"``, once an
answer has begun: part of a JSON body or an event stream, or on ``sse`` the
receipt for the request. ``"silent"`` never answers, ``None`` answers as usual,
and a number answers with that HTTP status.
"""

from __future__ import annotations

import os
import socket
import struct
import time
from contextlib import suppress

from support.mcp_endpoint_stubs import EndpointStub


def reset(connection: socket.socket) -> None:
    """End it with RST and not with an orderly close."""
    with suppress(OSError):
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        os.close(connection.detach())


class Resetting:
    """For an ``EndpointStub`` or a class derived from one."""

    loses = b'"tools/call"'
    leaves = b"no request"  # Once it has this request, the service answers it and takes no new connection.
    cut: str | int | None = "at once"
    then: str | int | None = "the same"  # What ``cut`` is after the first call.
    streams = False  # An answer over ``http`` begins as an event stream.
    goes = ""  # That stream can be resumed, but the service is gone by then: "reset" or "ended" is how the stream ends.
    session = ""  # An id for the session, sent with every answer.

    def _handler(self):
        stub = self
        open_streams = []

        class Handler(super()._handler()):
            def handle(self):
                with suppress(OSError, ValueError):  # Its own socket is gone.
                    super().handle()

            def finish(self):
                with suppress(OSError, ValueError):
                    super().finish()

            def do_GET(self):  # noqa: N802 - http.server naming
                open_streams.append(self.connection)
                super().do_GET()

            def _record(self):
                body = super()._record()
                if stub.leaves in body:
                    stub._server.socket.close()
                if stub.cut is None or stub.loses not in body:
                    return body
                cut, stub.cut = stub.cut, stub.cut if stub.then == "the same" else stub.then
                if isinstance(cut, int):
                    self._send(cut)
                elif cut == "silent":
                    stub._closing.wait(60)
                elif cut == "midway":
                    self._begin()
                    time.sleep(0.2)  # So that the other side has read it. Only this loopback request thread waits.
                self.close_connection = True
                if not isinstance(cut, int) and stub.goes != "ended":
                    reset(self.connection)
                    for stream in open_streams:
                        reset(stream)
                raise ConnectionResetError

            def end_headers(self):
                if stub.session:
                    self.send_header("Mcp-Session-Id", stub.session)
                super().end_headers()

            def _begin(self):
                if self.path.startswith("/messages"):
                    self._send(202)
                elif stub.streams:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    if stub.goes:
                        stub._server.socket.close()
                        self.wfile.write(b"id: 1\nretry: 10\ndata:\n\n")
                    self._event("message", '{"jsonrpc": "2.0", "method": "notifications/message", "params": {"level": "info", "data": "working"}}')
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", "500")
                    self.end_headers()
                    self.wfile.write(b'{"jsonrpc": "2.0", ')

        return Handler


class ResettingService(Resetting, EndpointStub):
    """The usual stand-in for a server, which loses its calls."""


__all__ = ["Resetting", "ResettingService", "reset"]
