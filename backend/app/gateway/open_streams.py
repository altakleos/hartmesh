"""The answers this process is still sending to somebody, so that they can end when the account is turned off.

A stream is authenticated once, when it opens. One process, one event loop;
nothing here is stored.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Collection

logger = logging.getLogger(__name__)

_open: set[OpenStream] = set()
_closing: set[asyncio.Task] = set()


class OpenStream:
    """One stream to one person; whoever sends it asks ``ended`` before each part, or gives ``close``."""

    def __init__(self, user_id: object, close: Callable[[], Awaitable[None]] | None = None) -> None:
        self.user_id = str(user_id)
        self.ended = False
        self._close = close
        _open.add(self)

    def over(self) -> None:
        """It ended by itself."""
        _open.discard(self)

    async def _end(self) -> None:
        try:
            await self._close()
        except Exception:
            logger.debug("A stream of an account that is off was closed already", exc_info=True)

    def end(self) -> None:
        if self.ended:
            return
        self.ended = True
        if self._close is not None:
            task = asyncio.get_running_loop().create_task(self._end(), name="account-stream-close")
            _closing.add(task)
            task.add_done_callback(_closing.discard)


def owners() -> set[str]:
    return {stream.user_id for stream in _open if not stream.ended}


def end_for_owners(user_ids: Collection[str]) -> int:
    ending = [stream for stream in _open if stream.user_id in user_ids and not stream.ended]
    for stream in ending:
        stream.end()
    return len(ending)
