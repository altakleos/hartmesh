"""Taking a message in once, however often Slack sends it.

A message is claimed in the store that all processes share, and then queued.
Each does its work to its real end, so nobody guesses what became of a claim:
later tries of the message wait for the same work, and Slack's time limit
decides only whether a try is confirmed. ``ChannelService`` owns this, because a
claim may have to be given back after its channel has gone.

What remains: if the process is killed between a claim and the queue, or the
database is away then and until the process has ended, or the answer to a
claim's commit is lost, the message counts as taken in for ten minutes and
nobody answers it. And while one process works on a claim or gives it back,
another reads the message as taken in and confirms it.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.channels.dedupe_store import INBOUND_DEDUPE_MAX_ENTRIES, INBOUND_DEDUPE_TTL_SECONDS
from app.channels.message_bus import InboundMessage, MessageBus

logger = logging.getLogger(__name__)

# Between two tries to give a claim back, and the longest that one may take.
AGAIN_SECONDS = 5.0
GIVE_BACK_SECONDS = 5.0
# At the end of the process: for work under way, and then for giving claims back.
# With the stop of the channel this stays below the five seconds of the Gateway.
CLOSE_SECONDS = 1.5
LAST_SECONDS = 0.5

type Key = tuple[str, ...]


class NotTakenIn(Exception):
    """A message has no place here now. It is not confirmed, so that Slack sends it again."""


@dataclass(eq=False)
class Work:
    settled: asyncio.Future[bool]  # Whether the message was taken in, here or elsewhere.
    task: asyncio.Task[None] | None = None


@dataclass(eq=False)
class _Owed:
    """A claim of this process that nobody works on."""

    bus: MessageBus
    message: InboundMessage
    since: float
    attempt: asyncio.Task[None] | None = None


class SlackIntake:
    def __init__(self) -> None:
        self._taken: OrderedDict[Key, float] = OrderedDict()
        self._works: dict[Key, Work] = {}
        self._owed: dict[Key, _Owed] = {}
        self._giving_back: asyncio.Task[None] | None = None
        self._closed = False

    def take(self, key: Key, message: InboundMessage, bus: MessageBus, take_in: Callable[[Callable[[], None]], Awaitable[None]]) -> Work:
        """The work on this message, begun now or by an earlier try.

        ``take_in`` gets a function to call once the message has its place. If
        it ends without that, the claim is given back.
        """
        work = self._works.get(key)
        if work is None:
            work = self._works[key] = Work(asyncio.get_running_loop().create_future())
            work.task = asyncio.create_task(self._run(key, work, message, bus, take_in), name="slack-intake")
        return work

    async def _run(self, key: Key, work: Work, message: InboundMessage, bus: MessageBus, take_in: Callable[[Callable[[], None]], Awaitable[None]]) -> None:
        def taken() -> None:
            if not work.settled.done():
                self._taken[key] = time.monotonic()
                work.settled.set_result(True)

        try:
            if self._was_taken(key):
                work.settled.set_result(True)
                return
            if (owed := self._owed.get(key)) is not None and owed.attempt is not None:
                await asyncio.wait({owed.attempt})
            if self._owed.pop(key, None) is not None:
                message.dedupe_claimed = True
            elif not await self._claim(message, bus):
                work.settled.set_result(True)
                return
            try:
                await take_in(taken)
                taken()
            finally:
                if not work.settled.done():
                    await self._give_back(key, message, bus)
        except NotTakenIn:
            pass
        except Exception as exc:
            # Its own text may carry what somebody wrote.
            logger.error("[Slack] could not finish an event: %s", type(exc).__name__)
        finally:
            del self._works[key]
            if not work.settled.done():
                work.settled.set_result(False)

    def _was_taken(self, key: Key) -> bool:
        while self._taken:
            oldest, at = next(iter(self._taken.items()))
            if time.monotonic() - at <= INBOUND_DEDUPE_TTL_SECONDS and len(self._taken) <= INBOUND_DEDUPE_MAX_ENTRIES:
                break
            del self._taken[oldest]
        return key in self._taken

    async def _claim(self, message: InboundMessage, bus: MessageBus) -> bool:
        """Whether the message is new. Only the end of the process stops this; ``take_in`` sees any other stop."""
        claiming = asyncio.ensure_future(bus.claim_inbound(message, strict=True))
        while not claiming.done():
            try:
                await asyncio.wait({claiming})
            except asyncio.CancelledError:
                if self._closed:
                    claiming.cancel()
        return claiming.result()

    async def _give_back(self, key: Key, message: InboundMessage, bus: MessageBus) -> None:
        self._owed[key] = _Owed(bus, message, time.monotonic())
        # Before the wait, which a stop may end.
        if not self._closed and (self._giving_back is None or self._giving_back.done()):
            self._giving_back = asyncio.create_task(self._go_on_giving_back(), name="slack-claims")
        await self._try_to_give_back(key)

    async def _try_to_give_back(self, key: Key) -> None:
        owed = self._owed.get(key)
        if owed is None:
            return
        if owed.attempt is None:
            owed.attempt = asyncio.create_task(self._release(key, owed), name="slack-claim")
        await asyncio.wait({owed.attempt})

    async def _release(self, key: Key, owed: _Owed) -> None:
        try:
            async with asyncio.timeout(GIVE_BACK_SECONDS):
                await owed.bus.release_inbound_claim(owed.message, strict=True)
            del self._owed[key]
        except Exception as exc:
            logger.warning("[Slack] could not give a claim back: %s", type(exc).__name__)
        finally:
            owed.attempt = None

    async def _go_on_giving_back(self) -> None:
        while self._owed:
            await asyncio.sleep(AGAIN_SECONDS)
            for key, owed in list(self._owed.items()):
                if time.monotonic() - owed.since > INBOUND_DEDUPE_TTL_SECONDS and owed.attempt is None:
                    self._owed.pop(key, None)  # The store has forgotten it too.
                else:
                    await self._try_to_give_back(key)

    async def close(self) -> None:
        """Let work under way end, and give back what nobody will work on. Bounded; no task stays."""
        works = {work.task for work in self._works.values()}
        if works:
            await asyncio.wait(works, timeout=CLOSE_SECONDS)
        self._closed = True
        for task in works:
            task.cancel()
        if self._giving_back is not None:
            self._giving_back.cancel()
            await asyncio.wait({self._giving_back})
        last = {asyncio.create_task(self._try_to_give_back(key)) for key in list(self._owed)} | {task for task in works if not task.done()}
        if last:
            await asyncio.wait(last, timeout=LAST_SECONDS)
        left = {owed.attempt for owed in self._owed.values() if owed.attempt is not None} | {task for task in last if not task.done()}
        for task in left:
            task.cancel()
        if left:
            await asyncio.wait(left, timeout=LAST_SECONDS)
        if self._owed:
            logger.warning("[Slack] %d claims could not be given back; those messages are not answered if Slack sends them again within ten minutes", len(self._owed))
        # A service may be started again after its stop, which discarded what still waited.
        self._taken.clear()
        self._closed = False
