"""Carry abandonment across the thread boundary for optional memory work."""

from concurrent.futures import Future
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic


def _memory():
    from deerflow.config.app_config import peek_loaded_app_config

    return getattr(peek_loaded_app_config(use_runtime_override=False), "memory", None)


class Read(Future):
    """A cancellation signal shared with the synchronous reader."""

    def __init__(self):
        super().__init__()
        self.started = monotonic()
        self._memory = _memory()
        self.refused = False
        self._capacity = None
        if getattr(self._memory, "enabled", False) and self._memory.backend_config.get("embedding"):
            from deerflow.agents.memory.backends.deermem.deermem.core import embedding
            from deerflow.agents.memory.database_storage import live_embedding_settings

            settings = live_embedding_settings()
            if settings is not None:
                self._capacity = embedding.capacity
                self.refused = not self._capacity.book(settings, self)

    def changed(self):
        return self._memory is not _memory()

    def release(self):
        if self._capacity is not None:
            self._capacity.unbook(self)


_current: ContextVar[Read | None] = ContextVar("memory_read", default=None)


def current():
    return _current.get()


@contextmanager
def reading():
    signal = Read()
    token = _current.set(signal)
    try:
        yield signal
    except BaseException:
        signal.cancel()
        raise
    finally:
        signal.release()
        _current.reset(token)
