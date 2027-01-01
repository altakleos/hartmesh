"""Process-wide bounds for database readers and the work they send."""

import logging
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Condition, Lock
from time import monotonic

from ..config import EmbeddingConfig

logger = logging.getLogger(__name__)


class Capacity:
    def __init__(self):
        self._changed = Condition()
        self._active = self._questions = self._transports = 0
        self._queue: dict[object, float] = {}
        self._booked = set()
        self._counts = Counter()
        self._next_report = 0.0

    def snapshot(self) -> dict[str, int]:
        with self._changed:
            now = monotonic()
            return dict(self._counts, active=self._active, handoffs=len(self._booked), waiting=len(self._queue), oldest_ms=round((now - next(iter(self._queue.values()), now)) * 1000), questions=self._questions, transports=self._transports)

    def count(self, name: str, amount: int = 1) -> None:
        """Only fixed event names and counts. Never include a service or user identifier."""
        with self._changed:
            self._counts[name] += amount
            now = monotonic()
            if now < self._next_report:
                return
            self._next_report = now + 30
            totals = self.snapshot()
        logger.info("Memory retrieval totals %s", totals)

    def _full(self, settings):
        held = len(self._booked) + len(self._queue) + max(self._active, self._questions)
        return held >= settings.max_active + settings.max_waiting

    def book(self, settings, signal):
        """Count pending thread handoffs against the same overall allowance."""
        with self._changed:
            if self._full(settings):
                return False
            self._booked.add(signal)
            return True

    def unbook(self, signal):
        with self._changed:
            self._booked.discard(signal)

    def _wake(self, _):
        with self._changed:
            self._changed.notify_all()

    def enter(self, settings: EmbeddingConfig, remaining, signal=None) -> str | None:
        """FIFO, including when a new caller races a notified sleeper."""
        ticket = object()
        with self._changed:
            self._booked.discard(signal)
            if self._full(settings):
                return "full"

            def room():
                return max(self._active, self._questions) < settings.max_active and self._transports < settings.transport_slots

            if self._queue or not room():
                if len(self._queue) >= settings.max_waiting:
                    return "full"
                start = monotonic()
                self._queue[ticket] = start
                if signal is not None:
                    signal.add_done_callback(self._wake)
                self._counts["waited"] += 1
                try:
                    while next(iter(self._queue)) is not ticket or not room():
                        if signal is not None and signal.cancelled():
                            return "cancelled"
                        left = remaining()
                        if left <= 0 or not self._changed.wait(left):
                            return "expired"
                finally:
                    self._counts["wait_ms"] += round((monotonic() - start) * 1000)
                    del self._queue[ticket]
                    self._changed.notify_all()
            if signal is not None and signal.cancelled():
                return "cancelled"
            if remaining() <= 0:
                return "expired"
            self._active += 1
            return None

    def leave(self):
        with self._changed:
            self._active -= 1
            self._changed.notify_all()

    def reserve(self, settings: EmbeddingConfig, question: bool) -> bool:
        with self._changed:
            if self._transports >= settings.transport_slots or (question and self._questions >= settings.max_active):
                return False
            self._questions += int(question)
            self._transports += 1
            return True

    def release(self, question: bool):
        with self._changed:
            self._transports -= 1
            self._questions -= int(question)
            self._changed.notify_all()


class Workers:
    """Resize on settings replacement. Capacity still counts work on retiring pools."""

    def __init__(self):
        self._lock = Lock()
        self._size = 0
        self._pool = None

    def submit(self, send, texts, size):
        with self._lock:
            if self._size != size:
                if self._pool is not None:
                    self._pool.shutdown(wait=False)
                self._pool = ThreadPoolExecutor(max_workers=size, thread_name_prefix="memory-embedding")
                self._size = size
            self._pool.submit(send, texts)
