"""How long a cleanup may wait while Docker still removes a container, by who waits for the cleanup.

Restricted sets only; `removing` is never absence, whatever the wait. Without a rule a
person waits: every read then waits to its reader's deadline.
"""

import time
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

_RULE = ContextVar("native_removal_wait_rule", default=None)


def _never():
    return False


def _shortly():
    from .local_backend import _OPEN_REMOVAL_SECONDS

    return time.monotonic() + _OPEN_REMOVAL_SECONDS


@dataclass(eq=False)
class Background:
    """Nobody waits for it: shortly after its own stop, and not at all for a set found `removing`."""

    ended: Callable[[], bool] = _never

    def after_stop(self):
        return _shortly(), self.ended

    def later(self):
        return 0.0, _never


@dataclass(eq=False)
class KnownPending:
    """Somebody reopens a chat whose set is already pending: refused at once while Docker is still removing it."""

    def after_stop(self):
        return None, _never

    def later(self):
        return 0.0, _never


@dataclass(eq=False)
class CapacityWait:
    """Somebody waits for a place until `until`: an eviction for them may use that time for Docker's removal.

    `removing` collects the sets a retry found still being removed. Only `finishing`,
    set once nothing else could be evicted, waits for one of those.
    """

    until: float
    stopped: Callable[[], bool] = _never
    removing: set[str] = field(default_factory=set)
    finishing: Callable[[], bool] | None = None
    immediate: bool = False

    def after_stop(self):
        # A short budget keeps the short wait, so a quick removal strands no relay.
        return max(_shortly(), self.until), self.stopped

    def later(self):
        return (0.0, _never) if self.finishing is None else (self.until, self.finishing)


@contextmanager
def removal_rule(rule):
    token = _RULE.set(rule)
    try:
        yield rule
    finally:
        _RULE.reset(token)


def current_capacity_wait():
    rule = _RULE.get()
    return rule if isinstance(rule, CapacityWait) else None


def allowed_wait(*, after_stop):
    """`(until, ended)` for one read; `until` None is the reader's own deadline."""
    rule = _RULE.get()
    if rule is None:
        return None, _never
    return rule.after_stop() if after_stop else rule.later()
