"""A local stand-in for a search company: it answers however a test sets it.

Every request gets the current :attr:`SearchStandIn.answer`:

* ``Answer(status, body)`` -- an ordinary reply; ``body`` is bytes, or JSON-encoded.
* ``STALL`` -- reads the request and never answers.
* ``DRIP`` -- answers 200 with a long body, one byte at a time, without end.

:attr:`SearchStandIn.open` counts the connections still open, so a test can
see that a call that was cut off closed its connection. Nothing here reaches
beyond 127.0.0.1.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any

#: Written by the stand-in into every failure body. None of it may reach the AI, a stored message, an event or the log.
MARKER = "STANDIN-MARKER-4b1e"
ADDRESS = "billing@standin.invalid"
PERSON = "Avery Placeholder"
LEAK = (MARKER, ADDRESS, PERSON)


@dataclass(frozen=True)
class Answer:
    status: int
    body: Any = b""
    content_type: str = "application/json"
    headers: tuple[tuple[str, str], ...] = ()


STALL = "stall"
DRIP = "drip"


def failure_body(**extra: Any) -> dict[str, Any]:
    """A company's error reply: a message, an address and a name, as companies write them."""
    return {"error": f"{MARKER}: your plan is used up, write to {ADDRESS} or ask {PERSON}", "detail": f"{MARKER} account of {PERSON}", **extra}


class SearchStandIn:
    def __init__(self) -> None:
        self.answer: Answer | str = Answer(200, {})
        self.requests: list[tuple[str, str, dict[str, str], bytes]] = []
        self.open = 0
        self.port = 0
        self._server: asyncio.base_events.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()

    async def __aenter__(self) -> SearchStandIn:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        assert self._server is not None
        self._server.close()
        for writer in list(self._writers):
            writer.close()
        try:
            await asyncio.wait_for(self._server.wait_closed(), timeout=5)
        except TimeoutError:
            pass

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def settled(self, timeout: float = 3.0) -> int:
        """Wait until no connection is open, or the timeout; return how many still are."""
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while self.open and loop.time() < end:
            await asyncio.sleep(0.02)
        return self.open

    async def _read_request(self, reader: asyncio.StreamReader) -> tuple[str, str, dict[str, str], bytes]:
        head = await reader.readuntil(b"\r\n\r\n")
        request_line, *lines = head.decode("latin-1").split("\r\n")
        method, path, _ = request_line.split(" ", 2)
        headers = {name.strip().lower(): value.strip() for name, sep, value in (line.partition(":") for line in lines) if sep}
        length = int(headers.get("content-length") or 0)
        body = await reader.readexactly(length) if length else b""
        return method, path, headers, body

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.open += 1
        self._writers.add(writer)
        try:
            while True:
                try:
                    request = await self._read_request(reader)
                except (asyncio.IncompleteReadError, ConnectionError, ValueError):
                    return
                self.requests.append(request)
                answer = self.answer
                if answer == STALL:
                    while await reader.read(65536):
                        pass  # hold the request until the client gives up
                    return
                if answer == DRIP:
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100000000\r\n\r\n{")
                    while True:
                        await writer.drain()
                        writer.write(b" ")
                        await asyncio.sleep(0.05)
                assert isinstance(answer, Answer)
                body = answer.body if isinstance(answer.body, bytes) else json.dumps(answer.body).encode("utf-8")
                extra = "".join(f"{name}: {value}\r\n" for name, value in answer.headers)
                writer.write(f"HTTP/1.1 {answer.status} X\r\nContent-Type: {answer.content_type}\r\n{extra}Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body)
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError):
            return
        finally:
            self.open -= 1
            self._writers.discard(writer)
            writer.close()
