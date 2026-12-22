"""Settle a batch transaction before its caller is cancelled.

On SQLite, a statement that is cancelled while it runs stays open for as long
as anything holds the cancellation, and so does the transaction's write lock.
The cleanup that a shutdown starts would then wait for that lock and fail. A
write marked here runs to a defined end first: a result is committed, and a
claim is rolled back so that work which never started loses no attempt.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from functools import wraps
from typing import Any

logger = logging.getLogger(__name__)

# Below the Gateway's five second limit for stopping a service. A write that is
# still blocked by then is cancelled where it stands.
CANCELLATION_GRACE_SECONDS = 4.0

_undo: ContextVar[asyncio.Event | None] = ContextVar("batch_write_undo", default=None)


async def _settle(task: asyncio.Task, undo: asyncio.Event | None) -> Any:
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        if undo is not None:
            undo.set()
        loop = asyncio.get_running_loop()
        end = loop.time() + CANCELLATION_GRACE_SECONDS
        while not task.done():
            remaining = end - loop.time()
            if remaining <= 0:
                task.cancel()
            try:
                await asyncio.wait({task}, timeout=remaining if remaining > 0 else None)
            except asyncio.CancelledError:
                continue
        if not task.cancelled() and (error := task.exception()) is not None:
            # The caller sees its cancellation, so this is the error's only trace.
            logger.warning("A batch write failed while its caller was being cancelled", exc_info=error)
        raise


def finish_before_cancelling(write: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Let a started write commit, then pass the cancellation on."""

    @wraps(write)
    async def run(*args: Any, **kwargs: Any) -> Any:
        return await _settle(asyncio.create_task(write(*args, **kwargs)), None)

    return run


def undo_before_cancelling(write: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Let the current statement end, roll back at the commit, then cancel."""

    @wraps(write)
    async def run(*args: Any, **kwargs: Any) -> Any:
        undo = asyncio.Event()
        token = _undo.set(undo)
        try:
            task = asyncio.create_task(write(*args, **kwargs))
        finally:
            _undo.reset(token)
        return await _settle(task, undo)

    return run


def refuse_cancelled_commit() -> None:
    """Call before committing in a write that ``undo_before_cancelling`` marks."""
    undo = _undo.get()
    if undo is not None and undo.is_set():
        raise asyncio.CancelledError
