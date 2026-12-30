"""Send texts for comparison in parallel with a search by words."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import threading
from collections.abc import Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from functools import lru_cache
from time import monotonic

import httpx

from ..config import EmbeddingConfig

logger = logging.getLogger(__name__)
MAX_BYTES = 16 * 1024 * 1024
RETRY_SECONDS = 30
_workers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="memory-embedding")
_slots = threading.BoundedSemaphore(4)
type Vectors = list[list[float]]


def _vectors(body: bytearray, count: int, dimensions: int) -> Vectors | None:
    rows = json.loads(body)["data"]
    if not isinstance(rows, list) or len(rows) != count:
        return None
    ordered: Vectors = [[] for _ in rows]
    for row in rows:
        index, numbers = row["index"], row["embedding"]
        if type(index) is not int or not 0 <= index < count or ordered[index]:
            return None
        if not isinstance(numbers, list) or len(numbers) != dimensions or not any(numbers):
            return None
        if not all(type(n) in (int, float) and math.isfinite(n) for n in numbers):
            return None
        ordered[index] = numbers
    return ordered


async def _request(config: EmbeddingConfig, texts: Sequence[str], prefix: str, deadline: float) -> tuple[int, Vectors | None]:
    url = str(config.url).rstrip("/")
    if not url.endswith("/v1/embeddings"):
        url += "/embeddings" if url.endswith("/v1") else "/v1/embeddings"
    headers = {"Accept-Encoding": "identity"}
    if config.api_key:
        headers["Authorization"] = "Bearer " + config.api_key.get_secret_value()
    room = config.max_chars - len(prefix)
    data = {"model": config.model, "input": [prefix + text[:room] for text in texts], "encoding_format": "float"}
    request = httpx.Request("POST", url, headers=headers, json=data)
    # Use the transport directly. There are no redirects, cookies, proxy settings
    # or access logs, and compressed answers cannot expand past our limit.
    async with asyncio.timeout(deadline - monotonic()), httpx.AsyncHTTPTransport(trust_env=False) as transport:
        response = await transport.handle_async_request(request)
        try:
            if response.status_code != 200:
                return response.status_code, None
            body = bytearray()
            async for chunk in response.aiter_raw():
                if len(body) + len(chunk) > MAX_BYTES:
                    return 200, None
                body.extend(chunk)
            return 200, _vectors(body, len(texts), config.dimensions)
        finally:
            await response.aclose()


class Call:
    """A single deadline from submission. A timely answer can be collected later."""

    def __init__(self, owner: Client, deadline: float, question: bool):
        self._owner = owner
        self._deadline = deadline
        self._question = question
        self._answer: Future[Vectors | None] = Future()
        self._sending: asyncio.Task | None = None
        self.status_code: int | None = None

    def result(self) -> Vectors | None:
        """Wait on a worker thread."""
        try:
            return self._answer.result(timeout=max(0, self._deadline - monotonic()))
        except TimeoutError:
            self._finish(None, None)
            return self._answer.result()

    async def wait(self) -> Vectors | None:
        """Wait on the caller's loop without tying up a thread."""
        if not self._answer.done():
            await asyncio.wait([asyncio.wrap_future(self._answer)], timeout=max(0, self._deadline - monotonic()))
        return self.result()

    def cancel(self) -> None:
        """Abandon the answer and interrupt the transport, even from another thread."""
        self._finish(None, None)
        task = self._sending
        if task is not None:
            try:
                task.get_loop().call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass  # The worker already closed its loop.

    async def _deliver(self, texts: Sequence[str]) -> tuple[int | None, Vectors | None]:
        self._sending = asyncio.current_task()
        try:
            if self._answer.done() or monotonic() >= self._deadline:
                return None, None
            config = self._owner._config
            prefix = config.before_question if self._question else config.before_item
            return await _request(config, texts, prefix, self._deadline)
        finally:
            self._sending = None

    def _finish(self, status: int | None, answer: Vectors | None) -> None:
        with self._owner._lock:
            if self._answer.done():
                return
            if monotonic() > self._deadline:
                status, answer = None, None
            self.status_code = status
            if self._question:
                self._owner._record(self, answer is not None)
            self._answer.set_result(answer)

    def _send(self, texts: Sequence[str]) -> None:
        status, answer = None, None
        try:
            status, answer = asyncio.run(self._deliver(texts))
        except (Exception, asyncio.CancelledError):  # noqa: BLE001 -- transport and decoding errors may include private content
            pass
        finally:
            _slots.release()
            self._finish(status, answer)


class Client:
    """Share the pause between all readers using this service in the process."""

    def __init__(self, config: EmbeddingConfig):
        self._config = config
        self._lock = threading.Lock()
        self._retry_at = 0.0
        self._probe: Call | None = None

    def questions(self, texts: Sequence[str], within: float = 1.0) -> Call:
        """Start now. Background learning can allow more time than a reply."""
        return self._start(texts, within, question=True)

    def items(self, texts: Sequence[str]) -> Call:
        """Background writes have their own retry policy and need the HTTP status."""
        return self._start(texts, 30, question=False)

    def _start(self, texts: Sequence[str], within: float, *, question: bool) -> Call:
        now = monotonic()
        call = Call(self, now + min(30, within), question)
        with self._lock:
            paused = question and (now < self._retry_at or self._probe is not None)
            if paused or not texts or within <= 0 or not _slots.acquire(blocking=False):
                call._answer.set_result(None)
                return call
            if question and self._retry_at:
                self._probe = call
        try:
            _workers.submit(call._send, tuple(texts))
        except RuntimeError:  # The process is shutting down.
            _slots.release()
            call._finish(None, None)
        return call

    def _record(self, call: Call, succeeded: bool) -> None:
        # Under the lock. A late answer from before a failure cannot end a pause.
        if self._probe is call:
            self._probe = None
            if succeeded:
                self._retry_at = 0
                logger.info("Memory search by meaning is available again")
                return
        if not succeeded:
            if not self._retry_at:
                logger.warning("Memory search by meaning is unavailable. Using words")
            self._retry_at = monotonic() + RETRY_SECONDS


@lru_cache(maxsize=4)
def client(config: EmbeddingConfig | None) -> Client | None:
    return Client(config) if config is not None else None
