"""Ends the browsers and tool sessions this Gateway still holds for conversations that are gone.

A deletion closes those of the Gateway it runs in. Another Gateway hears nothing of
it, its browsers end only when the next one is opened, and a tool session has no idle
limit at all. So every Gateway looks for itself, once a minute.
"""

from __future__ import annotations

import asyncio
import logging
from functools import partial

from sqlalchemy import select

from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow

logger = logging.getLogger(__name__)

EVERY_SECONDS = 60
CLOSE_SECONDS = 30
# Somebody waits for a deletion, which looks twice. A tool's server that doesn't end by itself is
# killed after four seconds; a container has ten to stop, and a busy machine needs its time beside that.
DELETION_SECONDS = 20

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
    closings = {("browser", thread_id): partial(browsers.close_session, thread_id) for thread_id in left if thread_id in in_browsers and ("browser", thread_id) not in _closing}
    closings |= {("tools", thread_id): partial(tools.close_thread_scope, user_id=None, thread_id=thread_id) for thread_id in left if thread_id in in_tools and ("tools", thread_id) not in _closing}
    errors = await _end(closings, seconds=CLOSE_SECONDS)
    stay = {thread_id for _, thread_id in _closing}
    for (kind, thread_id), error in errors.items():
        stay.add(thread_id)
        logger.warning("A session of a conversation that is gone could not be ended; it is tried again: %s (%s)", kind, error)
    return len({thread_id for _, thread_id in closings} - stay)


async def _end(closings, *, seconds: float) -> dict[tuple[str, str], object]:
    """Wait so long for these closings, or for the same ones from before. Returns what kept those that did not end."""
    # Each in a task of its own: one that hangs or is cancelled from within is not who waits.
    tasks = {}
    for key, close in closings.items():
        if key not in _closing:
            _closing[key] = asyncio.create_task(close())
            _closing[key].add_done_callback(lambda _task, key=key: _closing.pop(key, None))
        tasks[key] = _closing[key]
    if tasks:
        await asyncio.wait(tasks.values(), timeout=seconds)
    errors = {key: "it takes too long" if not task.done() else "cancelled" if task.cancelled() else task.exception() for key, task in tasks.items()}
    return {key: error for key, error in errors.items() if error is not None}


async def end_sandbox_of(thread_id: str, *, user_id: str) -> None:
    """End the containers of a person's ordinary conversation. Its reservation keeps new runs out."""
    from deerflow.sandbox import sandbox_provider
    from deerflow.sandbox.lease import run_sync_lifecycle_operation
    from deerflow.sandbox.local.local_sandbox_provider import LocalSandboxProvider

    provider = await run_sync_lifecycle_operation(lambda: sandbox_provider.get_sandbox_provider())
    if isinstance(provider, LocalSandboxProvider):
        return  # It runs commands on this machine and keeps nothing running.
    if not hasattr(provider, "conversation_cleanup_scope"):
        raise RuntimeError("This kind of sandbox has no way to end the one of a conversation")
    async with provider.conversation_cleanup_scope(None, thread_id, user_id=user_id, helpers=True):
        pass


async def end_sessions_of(thread_id: str, *, user_id: str | None, sandbox: bool = False, again: bool = False) -> None:
    """End the browser and the tool sessions of a conversation that is being deleted, before its files go.

    They work in its folder: what one writes until it has ended would come back, and
    nothing would name it any more. A later caller who guesses the id must not find
    its pages and cookies either. One that fails or takes too long does not hold up
    the deletion. ``None`` ends the tool sessions of everybody who used it.

    ``sandbox`` ends its containers too. Only for an ordinary conversation: a synth's
    container serves its other conversations. ``again`` is a second look, which finds
    nothing as a rule.
    """
    browsers, tools = _holders()
    closings = {("tools", thread_id): partial(tools.close_thread_scope, user_id=user_id, thread_id=thread_id)}
    if browsers is not None:
        closings["browser", thread_id] = partial(browsers.close_session, thread_id)
    if sandbox:
        closings["sandbox", thread_id] = partial(end_sandbox_of, thread_id, user_id=user_id)
    for (kind, _), error in (await _end(closings, seconds=DELETION_SECONDS)).items():
        logger.log(logging.INFO if again else logging.WARNING, "What works for a conversation that is being deleted could not be ended: %s (%s)", kind, error)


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
