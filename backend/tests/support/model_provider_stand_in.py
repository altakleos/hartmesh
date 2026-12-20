"""A loopback model provider that answers each key and model as a test tells it.

Like ``model_endpoint_stubs.ModelEndpointStub`` it is a real HTTP server, on a
loopback port the system picks, with its own threads, so a client's timeouts and retries
run as they do against a real provider. It speaks the OpenAI-compatible chat
API (``POST {base}/chat/completions``).

For a key and a model (either may be ``None``: any) it gives one of:

- ``answer(text)``: a reply, streamed when the request asks for a stream;
- ``fail(status, body, headers)``: that status with that body; any string in
  the body that contains ``SENT_KEY`` gets the key the call was sent instead;
- ``silent()``: the call is taken and nothing is ever sent back.

The most specific rule wins: key and model, then key, then model, then the
default, which answers. No answer carries ``x-should-retry``. Every call is
recorded, with the key, the model and the address it reached.
"""

from __future__ import annotations

import json
import threading
from collections import Counter
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

ANSWER = "stand-in answer"
# Replaced, wherever it stands in a failure's body, by the key the call was sent.
SENT_KEY = "<the key sent>"
# The stand-in listens on this host, at a port the system picks.
LOOPBACK = "127.0.0.1"


@dataclass(frozen=True)
class Call:
    key: str
    model: str | None
    address: str
    stream: bool
    body: dict[str, Any] = field(repr=False)


@dataclass(frozen=True)
class _Answer:
    text: str


@dataclass(frozen=True)
class _Failure:
    status: int
    body: Any
    headers: dict[str, str]


class _Silence:
    pass


def provider_message(marker: str, *, code: str | None = None, **fields: Any) -> dict[str, Any]:
    """An OpenAI-shaped error body whose message quotes *marker* and, where ``SENT_KEY`` stands, the call's own key."""
    error: dict[str, Any] = {"message": f"{marker}: the key {SENT_KEY} cannot be used", "type": "invalid_request_error", **fields}
    if code is not None:
        error["code"] = code
    return {"error": error}


class ModelProviderStandIn:
    def __init__(self) -> None:
        self.calls: list[Call] = []
        self._rules: dict[tuple[str | None, str | None], _Answer | _Failure | _Silence] = {}
        self._lock = threading.Lock()
        self._closing = threading.Event()
        self._server = ThreadingHTTPServer((LOOPBACK, 0), self._handler())
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def __enter__(self) -> ModelProviderStandIn:
        self._thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self._closing.set()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    @property
    def address(self) -> str:
        return f"127.0.0.1:{self._server.server_port}"

    def base_url(self, *, host: str = "127.0.0.1") -> str:
        return f"http://{host}:{self._server.server_port}/v1"

    def answer(self, key: str | None = None, model: str | None = None, *, text: str = ANSWER) -> None:
        self._set(key, model, _Answer(text))

    def fail(self, key: str | None = None, model: str | None = None, *, status: int, body: Any = None, headers: dict[str, str] | None = None) -> None:
        self._set(key, model, _Failure(status, body, dict(headers or {})))

    def silent(self, key: str | None = None, model: str | None = None) -> None:
        self._set(key, model, _Silence())

    def keys(self) -> Counter[str]:
        with self._lock:
            return Counter(call.key for call in self.calls)

    def models(self) -> Counter[str | None]:
        with self._lock:
            return Counter(call.model for call in self.calls)

    def addresses(self) -> Counter[str]:
        with self._lock:
            return Counter(call.address for call in self.calls)

    def keys_asked(self) -> list[str]:
        with self._lock:
            return [call.key for call in self.calls]

    def _set(self, key: str | None, model: str | None, rule: _Answer | _Failure | _Silence) -> None:
        with self._lock:
            self._rules[(key, model)] = rule

    def _rule(self, key: str, model: str | None) -> _Answer | _Failure | _Silence:
        with self._lock:
            for candidate in ((key, model), (key, None), (None, model), (None, None)):
                if candidate in self._rules:
                    return self._rules[candidate]
        return _Answer(ANSWER)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: object) -> None:
                pass

            def _send_json(self, status: int, payload: Any, headers: dict[str, str]) -> None:
                data = b"" if payload is None else json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:  # noqa: N802 - http.server naming
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw or b"{}")
                key = (self.headers.get("authorization") or "").removeprefix("Bearer ")
                call = Call(key=key, model=body.get("model"), address=self.headers.get("host") or stand_in.address, stream=bool(body.get("stream")), body=body)
                with stand_in._lock:
                    stand_in.calls.append(call)
                if not urlsplit(self.path).path.endswith("/chat/completions"):
                    self._send_json(404, {"error": {"message": "not found"}}, {})
                    return
                rule = stand_in._rule(key, call.model)
                if isinstance(rule, _Silence):
                    # Take the call and say nothing, until the client gives up or the server closes.
                    stand_in._closing.wait(120)
                    self.close_connection = True
                    return
                if isinstance(rule, _Failure):
                    payload = json.loads(json.dumps(rule.body).replace(json.dumps(SENT_KEY)[1:-1], key)) if rule.body is not None else None
                    self._send_json(rule.status, payload, rule.headers)
                    return
                if call.stream:
                    self._stream(call.model, rule.text)
                    return
                message = {"role": "assistant", "content": rule.text}
                reply = {
                    "id": "chatcmpl-stand-in",
                    "object": "chat.completion",
                    "created": 1800000000,
                    "model": call.model,
                    "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                }
                self._send_json(200, reply, {})

            def _stream(self, model: str | None, text: str) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                for delta in ({"role": "assistant", "content": text}, {}):
                    chunk = {"id": "chatcmpl-stand-in", "object": "chat.completion.chunk", "created": 1800000000, "model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": None if delta else "stop"}]}
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        return Handler
