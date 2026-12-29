"""The words of memory items that were stored without any, or with those of another cutter.

A change stores the words of a few ordinary texts itself (``memory_items._with_words``).
The rest of a large import, long texts, items from before the words were kept and those
of an older cutter get theirs here. Whoever reads a memory for a run and finds such items
cuts them for itself, calls ``store_behind`` and goes on: the words are made on the thread
of ``memory_uses`` and stored in short transactions that wait for no writer. If that fails,
or the process ends, a later reader asks again.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from functools import partial
from typing import Any, Protocol

from sqlalchemy.orm import Session

from deerflow.agents.memory.backends.deermem.deermem.core.relevance import cutter, stored_words
from deerflow.persistence import memory_items, memory_uses
from deerflow.persistence.memory_items import Memory
from deerflow.utils.file_io import await_drained

# A memory is taken up at most this often, however many runs start on it.
_AGAIN_AFTER = 60.0
# How long the thread waits for one read or write on a loop.
_WITHIN = 60
_MOST_REMEMBERED = 1000

_TAKEN_UP: dict[tuple[int, Memory], float] = {}
_LOCK = threading.Lock()


class Ask(Protocol):
    """Runs *work* on a session in a transaction of its own, and waits for it. ``None`` if nobody is there any more."""

    def __call__(self, work: Callable[[Session], Any], *, write: bool) -> Any: ...


def on_loop(sessions: Any, loop: asyncio.AbstractEventLoop) -> Ask:
    """For *sessions* that belong to *loop*, which serves the host."""

    def ask(work: Callable[[Session], Any], *, write: bool) -> Any:
        async def run():
            async with sessions() as session, session.begin():
                return await session.run_sync(work)

        async def whole():
            return await await_drained(run())

        return asyncio.run_coroutine_threadsafe(whole(), loop).result(_WITHIN) if loop.is_running() else None

    return ask


def store_behind(database: Any, memory: Memory, ask: Ask) -> None:
    """Have the missing words of this memory made and stored. Waits for nothing. *database* is the loop or the pool that *ask* uses."""
    key, now = (id(database), memory), time.monotonic()
    with _LOCK:
        if key in _TAKEN_UP and now - _TAKEN_UP[key] < _AGAIN_AFTER:
            return
        _TAKEN_UP.pop(key, None)
        _TAKEN_UP[key] = now
        while len(_TAKEN_UP) > _MOST_REMEMBERED:
            del _TAKEN_UP[next(iter(_TAKEN_UP))]
    memory_uses.NOTES.put(partial(_store, memory, ask))


def _store(memory: Memory, ask: Ask) -> None:
    by, after = cutter(), 0
    while rows := ask(lambda session: session.execute(memory_items.without_words(memory, by, after=after)).all(), write=False):
        made = {row.n: (row.text, stored_words(row.text)) for row in rows}
        ask(lambda session: memory_items.store_words(session, made, by), write=True)
        after = rows[-1].n
