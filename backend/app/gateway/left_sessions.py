"""Ends the browsers and tool sessions this Gateway still holds for conversations that are gone.

A deletion closes those of the Gateway it runs in. Another Gateway hears nothing of
it, its browsers end only when the next one is opened, and a tool session has no idle
limit at all. So every Gateway looks for itself, once a minute.
"""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow

logger = logging.getLogger(__name__)

EVERY_SECONDS = 60
CLOSE_SECONDS = 30

# Closings that took longer. They go on, and theirs is left alone until they have ended.
_closing: dict[tuple[str, str], asyncio.Task] = {}


def _holders():
    from deerflow.mcp.session_pool import get_session_pool

    try:
        from deerflow.community.browser_automation import get_browser_session_manager
    except ImportError:  # Playwright is an optional dependency.
        return None, get_session_pool()
    return get_browser_session_manager(), get_session_pool()


async def end_left_sessions(sf) -> int:
    """End what nobody uses now and whose conversation has neither a row nor a run. Returns how many conversations."""
    browsers, tools = _holders()
    in_browsers = browsers.idle_threads() if browsers is not None else set()
    in_tools = tools.idle_threads()
    # "default" stands for work without a conversation.
    held = sorted((in_browsers | in_tools) - {"default"})
    if not held:
        return 0
    async with sf() as session:
        there = {thread_id for row in (ThreadMetaRow, RunRow) for thread_id in await session.scalars(select(row.thread_id).where(row.thread_id.in_(held)).distinct())}
    left = [thread_id for thread_id in held if thread_id not in there]
    closings = {("browser", thread_id): browsers.close_session(thread_id) for thread_id in left if thread_id in in_browsers and ("browser", thread_id) not in _closing}
    closings |= {("tools", thread_id): tools.close_thread_scope(user_id=None, thread_id=thread_id) for thread_id in left if thread_id in in_tools and ("tools", thread_id) not in _closing}
    # Each in a task of its own: one that hangs or is cancelled from within is not the pass.
    tasks = {key: asyncio.create_task(closing) for key, closing in closings.items()}
    for key, task in tasks.items():
        _closing[key] = task
        task.add_done_callback(lambda _task, key=key: _closing.pop(key, None))
    if tasks:
        await asyncio.wait(tasks.values(), timeout=CLOSE_SECONDS)
    stay = {thread_id for _, thread_id in _closing}
    for (kind, thread_id), task in tasks.items():
        error = "it takes too long" if not task.done() else "cancelled" if task.cancelled() else task.exception()
        if error is not None:
            stay.add(thread_id)
            logger.warning("A session of a conversation that is gone could not be ended; it is tried again: %s (%s)", kind, error)
    return len({thread_id for _, thread_id in tasks} - stay)


async def keep_ending(sf, *, every: float = EVERY_SECONDS) -> None:
    try:
        while True:
            await asyncio.sleep(every)
            try:
                await end_left_sessions(sf)
            except (Exception, asyncio.CancelledError):
                if asyncio.current_task().cancelling():
                    raise  # The Gateway stops. A cancellation that somebody else's work let out is only a failure.
                logger.warning("Sessions of conversations that are gone were not looked for", exc_info=True)
    finally:
        for closing in list(_closing.values()):
            closing.cancel()
