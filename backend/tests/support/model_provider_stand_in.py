"""A loopback model provider that answers each key and model as a test tells it.

Like ``model_endpoint_stubs.ModelEndpointStub`` it is a real HTTP server, on a
loopback port the system picks, with its own threads, so a client's timeouts and retries
run as they do against a real provider. It speaks the OpenAI-compatible chat
API (``POST {base}/chat/completions``) and Google's
(``models/{model}:generateContent`` and ``:streamGenerateContent``).

For a key and a model (either may be ``None``: any) it gives one of:

- ``answer(text)``: a reply, streamed when the request asks for a stream; it
  may first call a tool (``tool``), start only after ``first_after`` seconds,
  or pause ``gap_after_first`` seconds after its first piece; with
  ``empty_first`` a stream opens at once with a chunk that holds only the role;
- ``fail(status, body, headers)``: that status with that body; any string in
  the body that contains ``SENT_KEY`` gets the key the call was sent instead;
- ``silent()``: the call is taken and nothing is ever sent back.

Each takes ``times``: given, the rule serves only that many of the next calls
it matches, ahead of the one set without it, in the order such rules were set.
The most specific rule wins: key and model, then key, then model, then the
default, which answers. No answer carries ``x-should-retry``. Every call is
recorded, with the key, the model and the address it reached. A call on
another path (another family's API) gets a failure rule as it is, and 404
otherwise.
"""

from __future__ import annotations

import itertools
import json
import threading
import time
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
    # When the call arrived, on the monotonic clock.
    at: float = 0.0


@dataclass(frozen=True)
class _Answer:
    text: str
    # A tool to call first: the answer is a call to it until the conversation holds a tool's result.
    tool: str | None = None
    # Seconds between the call and the answer's first piece, as a model thinking before it writes:
    # a streamed answer has its headers sent at once, the first piece after this.
    first_after: float = 0.0
    # Seconds between the first piece of a streamed answer and the rest.
    gap_after_first: float = 0.0
    # A streamed answer opens at once with a chunk holding the role and no content, as OpenAI's do.
    empty_first: bool = False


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
        self._replies = itertools.count(1)
        self._rules: dict[tuple[str | None, str | None], _Answer | _Failure | _Silence] = {}
        # Rules for a number of calls, each [rule, calls left], served before the rule of the same match.
        self._counted: dict[tuple[str | None, str | None], list[list[Any]]] = {}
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

    def answer(
        self,
        key: str | None = None,
        model: str | None = None,
        *,
        text: str = ANSWER,
        tool: str | None = None,
        first_after: float = 0.0,
        gap_after_first: float = 0.0,
        empty_first: bool = False,
        times: int | None = None,
    ) -> None:
        self._set(key, model, _Answer(text, tool, first_after, gap_after_first, empty_first), times)

    def fail(self, key: str | None = None, model: str | None = None, *, status: int, body: Any = None, headers: dict[str, str] | None = None, times: int | None = None) -> None:
        self._set(key, model, _Failure(status, body, dict(headers or {})), times)

    def silent(self, key: str | None = None, model: str | None = None, *, times: int | None = None) -> None:
        self._set(key, model, _Silence(), times)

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

    def _reply_id(self) -> str:
        # Each reply its own id, as a provider gives it, so two answers in one conversation stay two messages.
        with self._lock:
            return f"chatcmpl-stand-in-{next(self._replies)}"

    def _set(self, key: str | None, model: str | None, rule: _Answer | _Failure | _Silence, times: int | None = None) -> None:
        with self._lock:
            if times is None:
                self._rules[(key, model)] = rule
            elif times > 0:
                self._counted.setdefault((key, model), []).append([rule, times])

    def _rule(self, key: str, model: str | None) -> _Answer | _Failure | _Silence:
        with self._lock:
            for candidate in ((key, model), (key, None), (None, model), (None, None)):
                counted = self._counted.get(candidate)
                if counted:
                    rule = counted[0][0]
                    counted[0][1] -= 1
                    if not counted[0][1]:
                        counted.pop(0)
                    return rule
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
                # The next test may run on a new loop. Finish the socket on
                # this loop instead of leaving it in an SDK connection pool.
                if not any(name.lower() == "connection" for name in headers):
                    self.send_header("Connection", "close")
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:  # noqa: N802 - http.server naming
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw or b"{}")
                # OpenAI-compatible clients send the key as a bearer token, Anthropic's and Google's in their own headers.
                key = (self.headers.get("authorization") or "").removeprefix("Bearer ") or self.headers.get("x-api-key") or self.headers.get("x-goog-api-key") or ""
                path = urlsplit(self.path).path
                # Google's API names the model and the way to answer in the path.
                google = path.rsplit("/", 1)[-1] if ":" in path.rsplit("/", 1)[-1] else None
                model = google.split(":", 1)[0] if google else body.get("model")
                stream = google.endswith(":streamGenerateContent") if google else bool(body.get("stream"))
                call = Call(key=key, model=model, address=self.headers.get("host") or stand_in.address, stream=stream, body=body, at=time.monotonic())
                with stand_in._lock:
                    stand_in.calls.append(call)
                rule = stand_in._rule(key, call.model)
                if google and isinstance(rule, _Answer):
                    self._google(call, rule)
                    return
                if path.endswith("/v1/messages") and not stream and isinstance(rule, _Answer):
                    self._send_json(
                        200,
                        {
                            "id": stand_in._reply_id(),
                            "type": "message",
                            "role": "assistant",
                            "model": model,
                            "content": [{"type": "text", "text": rule.text}],
                            "stop_reason": "end_turn",
                            "usage": {"input_tokens": 3, "output_tokens": 1},
                        },
                        {},
                    )
                    return
                if not path.endswith("/chat/completions") and not (google and isinstance(rule, _Silence)):
                    # Another family's path: only a failure is given, so a client's own retries can be counted.
                    if isinstance(rule, _Failure):
                        self._send_json(rule.status, rule.body, rule.headers)
                    else:
                        self._send_json(404, {"error": {"message": "not found"}}, {})
                    return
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
                    self._stream(call.model, rule)
                    return
                if rule.first_after and stand_in._closing.wait(rule.first_after):
                    return
                message: dict[str, Any] = {"role": "assistant", "content": rule.text}
                if rule.tool and not any(item.get("role") == "tool" for item in body.get("messages", [])):
                    message = {"role": "assistant", "content": None, "tool_calls": [{"id": f"call_{len(stand_in.calls)}", "type": "function", "function": {"name": rule.tool, "arguments": "{}"}}]}
                reply = {
                    "id": stand_in._reply_id(),
                    "object": "chat.completion",
                    "created": 1800000000,
                    "model": call.model,
                    "choices": [{"index": 0, "message": message, "finish_reason": "stop" if message["content"] is not None else "tool_calls"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                }
                self._send_json(200, reply, {})

            def _stream(self, model: str | None, rule: _Answer) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.flush()
                self.close_connection = True
                reply_id = stand_in._reply_id()

                def chunk(delta: dict[str, Any]) -> bytes:
                    data = {"id": reply_id, "object": "chat.completion.chunk", "created": 1800000000, "model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": None if delta else "stop"}]}
                    return f"data: {json.dumps(data)}\n\n".encode()

                if rule.empty_first:
                    try:
                        self.wfile.write(chunk({"role": "assistant", "content": ""}))
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        return
                if rule.first_after and stand_in._closing.wait(rule.first_after):
                    return
                deltas = ({"role": "assistant", "content": rule.text[:3]}, {"content": rule.text[3:]}, {})
                try:
                    for index, delta in enumerate(deltas):
                        if index == 1 and rule.gap_after_first:
                            self.wfile.flush()
                            if stand_in._closing.wait(rule.gap_after_first):
                                return
                        self.wfile.write(chunk(delta))
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    # The client gave up waiting.
                    pass

            def _google(self, call: Call, rule: _Answer) -> None:
                usage = {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2}

                def candidate(text: str, done: bool) -> dict[str, Any]:
                    return {"content": {"parts": [{"text": text}], "role": "model"}, "index": 0, **({"finishReason": "STOP"} if done else {})}

                if not call.stream:
                    if rule.first_after and stand_in._closing.wait(rule.first_after):
                        return
                    self._send_json(200, {"candidates": [candidate(rule.text, True)], "usageMetadata": usage, "modelVersion": call.model}, {})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.flush()
                self.close_connection = True
                if rule.first_after and stand_in._closing.wait(rule.first_after):
                    return
                pieces = ({"candidates": [candidate(rule.text[:3], False)], "modelVersion": call.model}, {"candidates": [candidate(rule.text[3:], True)], "usageMetadata": usage, "modelVersion": call.model})
                try:
                    for index, piece in enumerate(pieces):
                        if index == 1 and rule.gap_after_first:
                            self.wfile.flush()
                            if stand_in._closing.wait(rule.gap_after_first):
                                return
                        self.wfile.write(f"data: {json.dumps(piece)}\r\n\r\n".encode())
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass

        return Handler
