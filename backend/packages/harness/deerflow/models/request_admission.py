"""Bounded FIFO admission shared by synchronous calls and independent loops.

No executor worker or timer task is retained while waiting. Short polling sleeps
allow cancellation and deadlines without storing references to caller loops.
Requests are evenly spaced; idle time never accumulates a burst allowance.
"""

import asyncio
import math
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

from langchain_core.rate_limiters import BaseRateLimiter

from deerflow.config.model_config import RequestAdmissionConfig

# A slot already taken from this admission for the call about to run in this context: the
# model's own acquire uses it instead of waiting for a second one.
_TAKEN: ContextVar["RequestAdmission | None"] = ContextVar("request_admission_taken", default=None)


class AdmissionError(RuntimeError):
    """Local admission failed before making an upstream request."""


@contextmanager
def slot_taken(admission: "RequestAdmission") -> Iterator[None]:
    """Hand the slot just acquired from *admission* to the next acquire in this context, once.

    The model handler acquires before it starts a clock of its own, so the
    wait for the slot is not counted against the call; the model's acquire
    inside the call then passes at once. Set before a thread copies the
    context, it reaches that thread.
    """
    token = _TAKEN.set(admission)
    try:
        yield
    finally:
        _TAKEN.reset(token)


class RequestAdmission(BaseRateLimiter):
    def __init__(self, config: RequestAdmissionConfig):
        self.config = config
        self._interval = 60 / config.requests_per_minute
        self._next = 0.0
        self._lock = threading.Lock()
        self._waiters: deque[object] = deque()

    def _try(self, ticket: object) -> bool:
        with self._lock:
            now = monotonic()
            if self._waiters and self._waiters[0] is not ticket:
                return False
            if now < self._next:
                return False
            self._next = now + self._interval
            return True

    def _try_or_enqueue(self, *, blocking: bool) -> tuple[bool, object | None]:
        """Atomically admit immediately or join the FIFO before newcomers can pass."""
        with self._lock:
            now = monotonic()
            if not self._waiters and now >= self._next:
                self._next = now + self._interval
                return True, None
            if not blocking:
                return False, None
            if len(self._waiters) >= self.config.max_queue_size:
                raise AdmissionError("LLM admission queue is full; reduce workload or increase queue capacity.")
            ticket = object()
            self._waiters.append(ticket)
            return False, ticket

    def defer_for(self, seconds: float) -> None:
        """Extend the shared dispatch schedule without revoking in-flight work."""
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("Admission cooldown must be finite and non-negative")
        with self._lock:
            # A later, shorter provider hint must not undo an existing pause.
            self._next = max(self._next, monotonic() + seconds)

    def _remove(self, ticket: object) -> None:
        with self._lock:
            self._waiters.remove(ticket)

    def _delay(self, deadline: float) -> float:
        now = monotonic()
        remaining = deadline - now
        if remaining <= 0:
            raise AdmissionError("LLM admission timed out before dispatch; increase max_wait_seconds or reduce workload.")
        with self._lock:
            until_next = self._next - now
        # Cap each sleep at 50 ms and shorten it for an approaching dispatch or deadline.
        # Non-head waiters still yield when the schedule is already due.
        return min(0.05, until_next if until_next > 0 else self._interval, remaining)

    def _use_taken(self) -> bool:
        if _TAKEN.get() is not self:
            return False
        _TAKEN.set(None)
        return True

    def acquire(self, *, blocking: bool = True) -> bool:
        if self._use_taken():
            return True
        acquired, ticket = self._try_or_enqueue(blocking=blocking)
        if acquired:
            return True
        if ticket is None:
            return False
        deadline = monotonic() + self.config.max_wait_seconds
        try:
            while True:
                delay = self._delay(deadline)
                if self._try(ticket):
                    return True
                time.sleep(delay)
        finally:
            self._remove(ticket)

    async def aacquire(self, *, blocking: bool = True) -> bool:
        if self._use_taken():
            return True
        acquired, ticket = self._try_or_enqueue(blocking=blocking)
        if acquired:
            return True
        if ticket is None:
            return False
        deadline = monotonic() + self.config.max_wait_seconds
        try:
            while True:
                delay = self._delay(deadline)
                if self._try(ticket):
                    return True
                await asyncio.sleep(delay)
        finally:
            self._remove(ticket)


_registry_lock = threading.Lock()
_registry: dict[tuple[str, str, str | None], RequestAdmission] = {}


def get_request_admission(model_name: str, config: RequestAdmissionConfig, *, key_id: str | None = None) -> RequestAdmission:
    """The pacing of one key under a model's name or its group.

    *key_id* is the company key a request goes through, None for the key the
    lists give. Every key has a budget of its own, whatever its place in the
    order, so adding a key to a paced model neither shares a budget nor raises.
    """
    # Explicit group names never collide with implicit model names. Operator
    # configuration determines the finite set; no user IDs or secrets are keys.
    key = ("group", config.group, key_id) if config.group else ("model", model_name, key_id)
    with _registry_lock:
        existing = _registry.get(key)
        if existing is not None:
            if existing.config != config:
                raise ValueError("Model request admission policy changed or conflicts within a shared group; align settings and restart the Gateway.")
            return existing
        limiter = RequestAdmission(config)
        _registry[key] = limiter
        return limiter
