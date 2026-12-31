"""Carry a caller's Stop into an acquisition that is otherwise run to its end.

Cancelling an acquisition must not abandon it: a container being made would go on
running with nobody holding it, under a lock already given back. Its callers
therefore wait until it has ended before they let the cancellation through. That
hides the Stop from the two moments at which nothing exists: the wait for a free
place, and the moment after a slow start was withdrawn and before it is made once
more. This signal is what they listen to. A start that is under way ignores it and
is finished or undone as before.

Only a cancellation of the caller sets it. Only admission may read it: before it
takes the place, and before a creator that holds one makes its second attempt. A new
layer that waits an acquisition out has to pass it on. It
does not shorten every wait: the E2B provider still waits for its own capacity, 30
seconds by default, and a second run of a synth still waits for the lock that the
first one holds on their workspace.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_STOP: ContextVar[asyncio.Future[None] | None] = ContextVar("deerflow_acquisition_stop", default=None)


@contextmanager
def stoppable_acquisition() -> Iterator[Callable[[], None]]:
    """Yield the function that tells the tasks started in this block to stop waiting.

    Several layers wait an acquisition out, one inside the other, and only the
    outermost is cancelled. They share one signal, on the event loop they share.
    """
    stop = _STOP.get()
    token = None
    if stop is None or stop.get_loop() is not asyncio.get_running_loop():
        stop = asyncio.get_running_loop().create_future()
        token = _STOP.set(stop)

    def request() -> None:
        if not stop.done():
            stop.set_result(None)

    try:
        yield request
    finally:
        if token is not None:
            _STOP.reset(token)


def acquisition_stopped() -> bool:
    stop = _STOP.get()
    return stop is not None and stop.done()


async def wait_unless_stopped(waiter: asyncio.Future[None], timeout: float) -> None:
    """Wait for ``waiter``, the caller's Stop or ``timeout``, whichever is first."""
    stop = _STOP.get()
    await asyncio.wait({waiter} if stop is None else {waiter, stop}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
