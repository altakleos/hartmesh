"""Loopback MCP and token endpoints that record every request they receive.

Each stub runs on its own threads and binds ``127.0.0.1:0`` only. It speaks
just enough of the streamable HTTP and SSE transports for a real MCP client to
initialize, list one tool and call it, and it answers an OAuth token request.

- ``POST /mcp`` (or ``/mcp/``) is the streamable HTTP endpoint (JSON responses, no session).
- ``GET /sse`` opens an SSE session whose messages are posted to ``/messages``.
- ``POST /token`` returns a fixed access token.

Scripted departures let a test observe what a client does with them:
``unauthorized_once`` answers the next MCP request with 401 and a pointer to an
authorization document, ``sse_post_endpoint_once`` makes the next SSE session
announce that address as the place to post messages, ``redirect_to`` answers
every request with a 307 to that address, and ``redirects`` does so for single
paths.

``serves`` names the protocol forms ``/mcp`` takes. ``"handshake"`` knows only
``initialize`` and answers other methods as unknown. ``"both"`` adds the
stateless form of ``STATELESS_VERSION`` and, as services in use do, refuses with
400 and ``-32022`` a per-request version of the older form. ``"stateless"``
refuses ``initialize`` and everything else of the older form too. A stateless
request is checked whole: version, method, tool name and copied arguments in the
headers against the body, and client name and capabilities in ``_meta``.
``stateless_media`` answers such requests as JSON or as an event stream.

Scripted answers: ``protocol_version`` is the version ``initialize`` answers
(otherwise the client's own), and ``tool_answers`` maps a tool name to the
JSON-RPC members its call answers with, ``{"result": ...}`` or ``{"error": ...}``,
so a test can send structured parts, error results and JSON-RPC errors. A
callable answer is called with the call's ``params`` (``AskingService``).
"""

from __future__ import annotations

import base64
import json
import queue
import select
import socket
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, NamedTuple
from urllib.parse import parse_qs, urlsplit

TOOL_NAME = "echo"
ACCESS_TOKEN = "stub-access-token"
STATELESS_VERSION = "2026-07-28"
META = "io.modelcontextprotocol/"


def _plain(value: str | None) -> str | None:
    if value is not None and value.startswith("=?base64?") and value.endswith("?="):
        return base64.b64decode(value[9:-2]).decode()
    return value


class RecordedRequest(NamedTuple):
    method: str
    path: str
    headers: dict[str, str]
    body: bytes


class EndpointStub:
    def __init__(self) -> None:
        self.requests: list[RecordedRequest] = []
        self.connections = 0
        self.unauthorized_once: str | None = None
        self.sse_post_endpoint_once: str | None = None
        self.redirect_to: str | None = None
        self.redirects: dict[str, str] = {}
        self.redirect_status = 307
        self.protocol_version: str | None = None
        self.tool_answers: dict[str, dict[str, Any]] = {}
        self.output_schema: dict[str, Any] | None = None  # The listed tool's ``outputSchema``.
        self.tool_name: str | None = None  # The listed tool's name, if not the usual one.
        self.input_schema: dict[str, Any] | None = None  # The listed tool's ``inputSchema``, if not the usual one.
        self.serves = "handshake"
        self.stateless_media = "json"
        self.discover_reply: tuple[int, Any] | None = None  # Answers ``server/discover`` in place of ``serves``.
        self.discover_delay = 0.0
        self.stateless_reply: Any = None  # Called with other stateless requests; a status and body to send instead, or ``None``.
        self._lock = threading.Lock()
        self._sessions: dict[str, queue.Queue[dict[str, Any]]] = {}
        self._closing = threading.Event()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def __enter__(self) -> EndpointStub:
        self._thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._closing.set()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    @property
    def port(self) -> int:
        return self._server.server_port

    @property
    def host_port(self) -> str:
        return f"127.0.0.1:{self.port}"

    def url(self, path: str, *, host: str = "127.0.0.1") -> str:
        return f"http://{host}:{self.port}{path}"

    def calls(self) -> list[tuple[str, str]]:
        """Method and path of every request received so far, in arrival order."""
        with self._lock:
            return [(request.method, request.path) for request in self.requests]

    def header_values(self, name: str, *, path: str | None = None) -> list[str]:
        with self._lock:
            return [request.headers[name.lower()] for request in self.requests if name.lower() in request.headers and (path is None or urlsplit(request.path).path == path)]

    def bodies(self, path: str) -> list[bytes]:
        with self._lock:
            return [request.body for request in self.requests if urlsplit(request.path).path == path]

    def received_text(self) -> str:
        """Everything received, as one string, for "this value never arrived" checks."""
        with self._lock:
            return "\n".join(f"{request.method} {request.path}\n{json.dumps(request.headers)}\n{request.body.decode('utf-8', 'replace')}" for request in self.requests)

    def _take(self, attribute: str) -> str | None:
        with self._lock:
            value = getattr(self, attribute)
            setattr(self, attribute, None)
            return value

    @staticmethod
    def _answer(message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict) or message.get("id") is None:
            return None
        method = message.get("method")
        params = message.get("params") or {}
        if method == "initialize":
            result: dict[str, Any] = {"protocolVersion": params.get("protocolVersion", "2025-03-26"), "capabilities": {"tools": {}}, "serverInfo": {"name": "endpoint-stub", "version": "1"}}
        elif method == "tools/list":
            result = {"tools": [{"name": TOOL_NAME, "description": "Return the given text.", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}}]}
        elif method == "tools/call":
            result = {"content": [{"type": "text", "text": f"echo:{(params.get('arguments') or {}).get('text', '')}"}], "isError": False}
        elif method == "ping":
            result = {}
        else:
            return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": "Method not found"}}
        return {"jsonrpc": "2.0", "id": message["id"], "result": result}

    def _respond(self, message: Any) -> dict[str, Any] | None:
        """``_answer``, with this stub's scripted version and tool answers."""
        answer = self._answer(message)
        if answer is None:
            return None
        method = message.get("method")
        if method == "initialize" and self.protocol_version is not None:
            answer["result"]["protocolVersion"] = self.protocol_version
        if method == "tools/list" and self.output_schema is not None:
            answer["result"]["tools"] = [{**tool, "outputSchema": self.output_schema} for tool in answer["result"]["tools"]]
        if method == "tools/list" and self.tool_name is not None:
            answer["result"]["tools"] = [{**tool, "name": self.tool_name} for tool in answer["result"]["tools"]]
        if method == "tools/list" and self.input_schema is not None:
            answer["result"]["tools"] = [{**tool, "inputSchema": self.input_schema} for tool in answer["result"]["tools"]]
        if method == "tools/call" and (scripted := self.tool_answers.get((message.get("params") or {}).get("name"))) is not None:
            if callable(scripted):
                scripted = scripted(message.get("params") or {})
            answer = {"jsonrpc": "2.0", "id": message["id"], **scripted}
        return answer

    @staticmethod
    def _to(message: dict[str, Any], reply: tuple[int, Any]) -> tuple[int, Any]:
        """The scripted reply, with this request's id unless it names one."""
        status, body = reply
        return status, {"id": message.get("id"), **body} if isinstance(body, dict) else body

    def _refused_form(self, headers: Any, message: Any) -> tuple[int, Any] | None:
        """A refusal of this request's protocol form, or the answer to ``server/discover``; ``None`` goes on."""
        if not isinstance(message, dict):
            return None
        method, params = message.get("method"), message.get("params") or {}
        if method == "server/discover":
            time.sleep(self.discover_delay)  # Only this loopback request thread waits.
            if self.discover_reply is not None:
                return self._to(message, self.discover_reply)
        elif headers.get("Mcp-Method") and self.stateless_reply is not None and (reply := self.stateless_reply(message)) is not None:
            return self._to(message, reply)
        if self.serves == "handshake":
            return None

        def refuse(code: int, text: str) -> tuple[int, Any]:
            data = {"supported": [STATELESS_VERSION], "requested": version or params.get("protocolVersion")}
            return 400, {"jsonrpc": "2.0", "id": message.get("id"), "error": {"code": code, "message": text, "data": data}}

        meta = params.get("_meta") or {}
        version = meta.get(f"{META}protocolVersion")
        if version is None and headers.get("MCP-Protocol-Version") != STATELESS_VERSION and self.serves == "both":
            return None
        if version != STATELESS_VERSION:
            return refuse(-32022, "Unsupported protocol version")
        schema = self.input_schema or {}
        copied = {f"Mcp-Param-{inner['x-mcp-header']}": (params.get("arguments") or {}).get(key) for key, inner in (schema.get("properties") or {}).items() if "x-mcp-header" in inner} if method == "tools/call" else {}
        expected = {"MCP-Protocol-Version": version, "Mcp-Method": method, "Mcp-Name": params.get("name"), **copied}
        if any(_plain(headers.get(name)) != value for name, value in expected.items()) or "Mcp-Session-Id" in headers:
            return refuse(-32020, "Header mismatch")
        if not isinstance(meta.get(f"{META}clientInfo"), dict) or not isinstance(meta.get(f"{META}clientCapabilities"), dict):
            return refuse(-32602, "Missing client information")
        if method == "server/discover":
            return 200, {"jsonrpc": "2.0", "id": message["id"], "result": {"resultType": "complete", "supportedVersions": [STATELESS_VERSION], "capabilities": {"tools": {}}}}
        return None

    def requests_of(self, method: str) -> list[dict[str, Any]]:
        """Every JSON-RPC request of this method received so far, parsed, in arrival order."""
        found = []
        with self._lock:
            bodies = [request.body for request in self.requests if request.method == "POST" and request.body]
        for body in bodies:
            message = json.loads(body)
            if isinstance(message, dict) and message.get("method") == method:
                found.append(message)
        return found

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self) -> None:
                super().setup()
                with stub._lock:
                    stub.connections += 1

            def log_message(self, *args: object) -> None:
                pass

            def _record(self) -> bytes:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                with stub._lock:
                    stub.requests.append(RecordedRequest(self.command, self.path, {name.lower(): value for name, value in self.headers.items()}, body))
                return body

            def _wrong_form(self, message: Any) -> bool:
                if (reply := stub._refused_form(self.headers, message)) is None:
                    return False
                self._send(*reply)
                return True

            def _send(self, status: int, payload: Any = None, *, headers: dict[str, str] | None = None) -> None:
                if status == 200 and payload is not None and stub.stateless_media == "sse" and self.headers.get("Mcp-Method"):
                    self._stream(payload)
                    return
                data = b"" if payload is None else json.dumps(payload).encode("utf-8")
                self.send_response(status)
                if payload is not None:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def _stream(self, payload: Any) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()  # The end of the connection ends the stream.
                self._event("message", json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {"level": "info", "data": "working"}}))
                self._event("message", json.dumps(payload))

            def _scripted(self, *, mcp_request: bool) -> bool:
                location = stub.redirect_to or stub.redirects.get(urlsplit(self.path).path)
                if location is not None:
                    self._send(stub.redirect_status, headers={"Location": location})
                    return True
                if mcp_request and (document := stub._take("unauthorized_once")) is not None:
                    self._send(401, headers={"WWW-Authenticate": f'Bearer resource_metadata="{document}"'})
                    return True
                return False

            def do_POST(self) -> None:  # noqa: N802 - http.server naming
                body = self._record()
                target = urlsplit(self.path)
                if self._scripted(mcp_request=target.path in {"/mcp", "/mcp/"}):
                    return
                if target.path == "/token":
                    self._send(200, {"access_token": ACCESS_TOKEN, "token_type": "Bearer", "expires_in": 3600})
                elif target.path in {"/mcp", "/mcp/"}:
                    if self._wrong_form(json.loads(body or b"null")):
                        return
                    answer = stub._respond(json.loads(body or b"null"))
                    self._send(202) if answer is None else self._send(200, answer)
                elif target.path == "/messages":
                    session = stub._sessions.get(parse_qs(target.query).get("session_id", [""])[0])
                    if session is None:
                        self._send(404)
                        return
                    self._send(202)  # The message is accepted; its answer comes on the stream.
                    if (answer := stub._respond(json.loads(body or b"null"))) is not None:
                        session.put(answer)
                else:
                    self._send(404)

            def do_GET(self) -> None:  # noqa: N802 - http.server naming
                self._record()
                target = urlsplit(self.path)
                if self._scripted(mcp_request=target.path == "/sse"):
                    return
                if target.path != "/sse":
                    self._send(405 if target.path == "/mcp" else 404)
                    return
                session_id = uuid.uuid4().hex
                messages: queue.Queue[dict[str, Any]] = queue.Queue()
                stub._sessions[session_id] = messages
                endpoint = stub._take("sse_post_endpoint_once") or f"/messages?session_id={session_id}"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self._event("endpoint", endpoint)
                    while not stub._closing.is_set() and not self._peer_closed():
                        try:
                            self._event("message", json.dumps(messages.get(timeout=0.05)))
                        except queue.Empty:
                            continue
                except OSError:
                    pass
                finally:
                    stub._sessions.pop(session_id, None)

            def do_DELETE(self) -> None:  # noqa: N802 - http.server naming
                self._record()
                self._send(405)

            def _event(self, name: str, data: str) -> None:
                self.wfile.write(f"event: {name}\ndata: {data}\n\n".encode())
                self.wfile.flush()

            def _peer_closed(self) -> bool:
                readable, _, _ = select.select([self.connection], [], [], 0)
                if not readable:
                    return False
                try:
                    return self.connection.recv(1, socket.MSG_PEEK) == b""
                except OSError:
                    return True

        return Handler
