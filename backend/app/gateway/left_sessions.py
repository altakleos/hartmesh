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
    ended = 0
    for thread_id in held:
        if thread_id in there:
            continue
        try:
            if thread_id in in_browsers:
                await browsers.close_session(thread_id)
            if thread_id in in_tools:
                await tools.close_thread_scope(user_id=None, thread_id=thread_id)
            ended += 1
        except Exception:
            logger.warning("A session of a conversation that is gone could not be ended; it is tried again", exc_info=True)
    return ended


async def keep_ending(sf, *, every: float = EVERY_SECONDS) -> None:
    while True:
        await asyncio.sleep(every)
        try:
            await end_left_sessions(sf)
        except Exception:
            logger.warning("Sessions of conversations that are gone were not looked for", exc_info=True)
