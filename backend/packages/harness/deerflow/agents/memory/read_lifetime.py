"""Carry abandonment across the thread boundary for optional memory work."""

from concurrent.futures import Future
from contextlib import contextmanager
from contextvars import ContextVar

_current: ContextVar[Future | None] = ContextVar("memory_read", default=None)


def current():
    return _current.get()


@contextmanager
def reading():
    signal = Future()
    token = _current.set(signal)
    try:
        yield signal
    except BaseException:
        signal.cancel()
        raise
    finally:
        _current.reset(token)
