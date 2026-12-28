"""The answers this process is still sending to somebody, so that they can end when the account is turned off or the session is ended.

A stream is authenticated once, when it opens. One process, one event loop;
nothing here is stored.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Collection, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from app.gateway.auth_disabled import AUTH_SOURCE_SESSION

logger = logging.getLogger(__name__)

_open: set[OpenStream] = set()
_closing: set[asyncio.Task] = set()


class OpenStream:
    """One stream to one person; whoever sends it asks ``ended`` before each part, or gives ``close``.

    ``session`` is the cookie's token and the account's ``token_version`` it was
    given for. Without one (an access token, an internal call, no sign-in) only
    the account decides. A stream that does not end by itself gives no token: then
    ``session_replaced`` leaves it to end with the session.
    """

    def __init__(self, user_id: object, close: Callable[[], Awaitable[None]] | None = None, *, session: tuple[str | None, int] | None = None) -> None:
        self.user_id = str(user_id)
        self.ended = False
        self.token, self.version = session if session is not None else (None, None)
        self._close = close
        _open.add(self)

    @classmethod
    def of_request(cls, request: Any) -> OpenStream:
        state = getattr(request, "state", None)
        user = getattr(state, "user", None)
        version = getattr(user, "token_version", None)
        signed_in = getattr(state, "auth_source", None) == AUTH_SOURCE_SESSION and version is not None
        return cls(getattr(user, "id", ""), session=(request.cookies.get("access_token"), version) if signed_in else None)

    def session_over(self, version: int) -> bool:
        """Whether an account of this ``token_version`` has ended the session. The number only rises, so an older one was read earlier."""
        return self.version is not None and version > self.version

    def over(self) -> None:
        """It ended by itself."""
        _open.discard(self)

    async def _end(self) -> None:
        try:
            await self._close()
        except Exception:
            logger.debug("A stream of somebody signed out was closed already", exc_info=True)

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


def _end(ending: list[OpenStream]) -> int:
    for stream in ending:
        stream.end()
    return len(ending)


def end_for_owners(user_ids: Collection[str]) -> int:
    return _end([stream for stream in _open if stream.user_id in user_ids and not stream.ended])


def end_older_sessions(versions: Mapping[str, int]) -> int:
    """End what was opened with a session that its account, by id with its ``token_version`` now, has ended."""
    return _end([stream for stream in _open if stream.user_id in versions and not stream.ended and stream.session_over(versions[stream.user_id])])


@contextmanager
def session_replaced(token: str | None, version: int) -> Iterator[Callable[[str], None]]:
    """Around the write that ends every session of an account but gives this browser, with ``token``, a new one of ``version``.

    Its streams go on. They are moved before the write, because a frame may be
    checked as soon as that is stored, and back unless the new token is given to
    what this yields.
    """

    def move(to: int, new_token: str | None) -> None:
        for stream in _open:
            if token is not None and stream.token == token:
                stream.version, stream.token = to, new_token

    given: list[str] = []
    move(version, token)
    try:
        yield given.append
    finally:
        if given:
            move(version, given[0])
        else:
            move(version - 1, token)
