"""Bound work sent for comparison and recover after service failures."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import threading
from collections.abc import Sequence
from concurrent.futures import Future
from contextlib import nullcontext
from functools import lru_cache
from time import monotonic, time

import httpx

from ..config import DeerMemConfig, EmbeddingConfig
from .admission import Capacity, Workers

logger = logging.getLogger(__name__)
MAX_BYTES = 16 * 1024 * 1024
RETRY_SECONDS = 30
_workers = Workers()
capacity = Capacity()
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


@lru_cache(maxsize=1)
def _tls():
    # Share the trust store only. Connections, headers and responses stay private.
    return httpx.create_ssl_context(trust_env=False)


async def _request(config: EmbeddingConfig, texts: Sequence[str], prefix: str, deadline: float, dispatch) -> tuple[int | None, Vectors | None]:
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
    async with asyncio.timeout(deadline - monotonic()), httpx.AsyncHTTPTransport(trust_env=False, verify=_tls()) as transport:
        if not dispatch():
            return None, None
        left = deadline - monotonic()
        if left <= 0:
            raise TimeoutError
        request.headers["X-Embedding-Deadline-Ms"] = str(int((time() + left) * 1000))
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
        self._generation: int | None = None
        self._resuming: int | None = None
        self._source: DeerMemConfig | None = None
        self._answer: Future[Vectors | None] = Future()
        self._sending: asyncio.Task | None = None
        self.reason = "unavailable"
        self.status_code: int | None = None

    def result(self) -> Vectors | None:
        """Wait on a worker thread."""
        try:
            return self._answer.result(timeout=max(0, self._deadline - monotonic()))
        except TimeoutError:
            self._finish(None, None, expired=True)
            return self._answer.result()

    async def wait(self) -> Vectors | None:
        """Wait on the caller's loop without tying up a thread."""
        if not self._answer.done():
            try:
                _, pending = await asyncio.wait([asyncio.wrap_future(self._answer)], timeout=max(0, self._deadline - monotonic()))
                if pending:
                    self._finish(None, None, expired=True)
            except asyncio.CancelledError:
                self.cancel()
                raise
        return self.result()

    def cancel(self) -> None:
        """Abandon the answer and interrupt the transport, even from another thread."""
        self.reason = "cancelled"
        self._finish(None, None)
        task = self._sending
        if task is not None:
            try:
                task.get_loop().call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass  # The worker already closed its loop.

    def _dispatch(self) -> bool:
        """Check publication after transport setup, immediately before handoff."""
        config = self._owner._config
        if self._source is not None or self._resuming is not None:
            # Admit the deferred request under the same lock order as
            # the original search. Neither lock spans network I/O.
            guard = self._source.submitting_embedding() if self._source is not None else nullcontext(config)
            with guard as current, self._owner._lock:
                if current != config:
                    self.reason = "changed"
                    return False
                if self._answer.done() or (self._resuming is not None and self._resuming != self._owner._generation) or monotonic() >= self._deadline:
                    return False
                if self._resuming is not None:
                    self._generation = self._resuming
        return not self._answer.done() and monotonic() < self._deadline

    async def _deliver(self, texts: Sequence[str]) -> tuple[int | None, Vectors | None]:
        self._sending = asyncio.current_task()
        try:
            if self._answer.done() or monotonic() >= self._deadline:
                return None, None
            config = self._owner._config
            prefix = config.before_question if self._question else config.before_item
            result = await _request(config, texts, prefix, self._deadline, self._dispatch)
            if self._source is not None and self._source.current_embedding() != config:
                self.reason = "changed"
                return None, None
            return result
        finally:
            self._sending = None

    def _finish(self, status: int | None, answer: Vectors | None, *, expired: bool = False, retired: bool = False) -> None:
        waiting = {}
        with self._owner._lock:
            if self._answer.done():
                if retired and self._owner._probe is self:
                    self._owner._probe = None
                return
            if expired or status == 408 or monotonic() >= self._deadline:
                expired = True
                self.reason = "expired"
                status, answer = None, None
            if status == 429:
                self.reason = "service_full"
            self.status_code = status
            self._owner._waiting.pop(self, None)
            if self._generation == self._owner._generation:
                if self._owner._probe is self:
                    waiting, self._owner._waiting = self._owner._waiting, {}
                if self.reason not in ("cancelled", "changed"):
                    self._owner._record(self, answer is not None, expired)
            # A caller may time out long before the transport is gone.
            # Keep the probe exclusive even beyond the retry interval.
            if retired and self._owner._probe is self:
                self._owner._probe = None
            generation = self._owner._generation
            self._answer.set_result(answer)
        for reader, texts in waiting.items():
            if answer is None:
                reader._finish(None, None)
            else:
                reader._resume(texts, generation)

    def _resume(self, texts: Sequence[str], generation: int) -> None:
        with self._owner._lock:
            if self._answer.done():
                return
            if generation != self._owner._generation or monotonic() >= self._deadline or not self._reserve():
                self._answer.set_result(None)
                return
            self._resuming = generation
        self._submit(texts)

    def _reserve(self) -> bool:
        return capacity.reserve(self._owner._config, self._question)

    def _release(self) -> None:
        capacity.release(self._question)

    def _submit(self, texts: Sequence[str]) -> None:
        try:
            _workers.submit(self._send, tuple(texts), self._owner._config.transport_slots)
        except RuntimeError:  # The process is shutting down.
            self._release()
            self._finish(None, None, retired=True)

    def _send(self, texts: Sequence[str]) -> None:
        status, answer = None, None
        try:
            status, answer = asyncio.run(self._deliver(texts))
        except (Exception, asyncio.CancelledError):  # noqa: BLE001 -- transport and decoding errors may include private content
            pass
        finally:
            self._release()
            self._finish(status, answer, retired=True)


class Client:
    """Share the pause between all readers using this service in the process."""

    def __init__(self, config: EmbeddingConfig):
        self._config = config
        self._lock = threading.Lock()
        self._generation = 0
        self._retry_at: float | None = None
        self._probe: Call | None = None
        self._waiting: dict[Call, tuple[str, ...]] = {}

    def questions(self, texts: Sequence[str], within: float = 1.0, *, source: DeerMemConfig | None = None, deadline: float | None = None) -> Call:
        """Start now. Background learning can allow more time than a reply."""
        return self._start(texts, within, question=True, source=source, deadline=deadline)

    def warm_up(self) -> Call:
        """Exercise the question path without changing the readers' retry state."""
        return self._start(["warm up"], 3, question=True, warm_up=True)

    def items(self, texts: Sequence[str]) -> Call:
        """Background writes have their own retry policy and need the HTTP status."""
        return self._start(texts, 30, question=False)

    def _start(self, texts: Sequence[str], within: float, *, question: bool, warm_up: bool = False, source: DeerMemConfig | None = None, deadline: float | None = None) -> Call:
        now = monotonic()
        call = Call(self, now + min(30, within), question)
        call._source = source
        if deadline is not None:
            call._deadline = min(call._deadline, deadline)
        with self._lock:
            reader = question and not warm_up
            # These readers occupy active positions. The probe uses one.
            if reader and self._probe is not None and not self._probe._answer.done() and texts and call._deadline > now and len(self._waiting) < self._config.max_active - 1:
                self._waiting[call] = tuple(texts)
                return call
            paused = reader and self._retry_at is not None and (now < self._retry_at or self._probe is not None)
            if paused or not texts or call._deadline <= now or not call._reserve():
                call.reason = "paused" if paused else "expired" if call._deadline <= now else "transport_full"
                call._answer.set_result(None)
                return call
            if reader:
                call._generation = self._generation
                if self._retry_at is not None:
                    self._probe = call
                    capacity.count("probes")
        call._submit(texts)
        return call

    def _record(self, call: Call, succeeded: bool, expired: bool) -> None:
        # Under the lock. Once a failure starts recovery, older calls may
        # still return their own answers but cannot change the new state.
        if succeeded and self._probe is not call:
            return
        self._generation += 1
        if succeeded:
            capacity.count("recovered")
            if self._retry_at:
                logger.info("Memory search by meaning is available again")
            self._retry_at = None
        elif expired and self._retry_at is None:
            # A single missed deadline allows one immediate probe. Explicit
            # errors and any failed probe still impose the full pause.
            self._retry_at = 0.0
        else:
            if not self._retry_at:
                logger.warning("Memory search by meaning is unavailable. Using words")
            self._retry_at = monotonic() + RETRY_SECONDS


_clients_lock = threading.Lock()


@lru_cache(maxsize=4)
def _client(config: EmbeddingConfig | None) -> Client | None:
    return Client(config) if config is not None else None


def client(config: EmbeddingConfig | None) -> Client | None:
    # lru_cache allows duplicate construction on concurrent misses.
    with _clients_lock:
        return _client(config)


client.cache_clear = _client.cache_clear
