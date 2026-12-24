"""End tasks that run for as long as the process, without waiting for one for ever."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable

logger = logging.getLogger(__name__)

#: How long all of them together may take. Those that are left are named in the log.
END_SECONDS = 5.0
CANCEL_AGAIN_SECONDS = 0.5


def _where(task: asyncio.Task) -> str:
    stack = task.get_stack(limit=1)
    return f"{stack[-1].f_code.co_filename}:{stack[-1].f_lineno}" if stack else "an unknown place"


async def end_tasks(tasks: Iterable[asyncio.Task | None], *, seconds: float | None = None) -> set[asyncio.Task]:
    """Cancel ``tasks`` until they have ended, and return those that have not after ``seconds``.

    One cancellation is not enough. The HTTP client ends its own attempts to
    connect by cancelling, and takes one that comes in that moment for its own.
    A task that asks again and again then goes on as if nobody had stopped it.

    Only for tasks whose work may be cut off anywhere, or guards itself with
    ``await_drained``: one that cleans up for longer is cancelled again meanwhile.
    """
    given = {task for task in tasks if task is not None}
    until = asyncio.get_running_loop().time() + (END_SECONDS if seconds is None else seconds)
    pending = {task for task in given if not task.done()}
    while pending and (left := until - asyncio.get_running_loop().time()) > 0:
        for task in pending:
            task.cancel()
        _, pending = await asyncio.wait(pending, timeout=min(CANCEL_AGAIN_SECONDS, left))
    for task in given - pending:
        if not task.cancelled():
            task.exception()  # Retrieved, as whoever is stopped has nobody left to tell.
    for task in pending:
        logger.error("%s did not end although it was cancelled again and again; the stop goes on without it. It waits at %s", task.get_name(), _where(task))
    return pending
