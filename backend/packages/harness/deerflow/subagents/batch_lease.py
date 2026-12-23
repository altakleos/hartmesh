"""Owned lease heartbeat for one durable batch execution."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

logger = logging.getLogger(__name__)


async def join_batch_cleanup(cleanup):
    """Finish one bounded drain even if shutdown interrupts its caller."""
    task = asyncio.create_task(cleanup)
    cancellation = None
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError as error:
            cancellation = error
    return task.result(), cancellation


async def wait_for_terminal_cleanup(result, *, unwinding=False, refresh=None, until=None):
    """Collect a late terminal outcome and guard signal within one cleanup budget."""
    # A failed registry lookup can leave only a live holder. It can still
    # publish terminal evidence in the time left after cooperative cancellation.
    loop = asyncio.get_running_loop()
    if unwinding and until is None:
        until = loop.time() + 5
    while True:
        if refresh is not None:
            result = refresh() or result
        if result is None:
            return None
        if refresh is None or result.status.is_terminal:
            done = getattr(result, "execution_done_event", None)
            if done is None or done.is_set() or (not unwinding and not result.status.is_terminal):
                return result
            if getattr(result.status, "value", None) == "completed" or getattr(result, "stream_interrupted", False):
                return result
        delay = 0.05 if until is None else min(0.05, until - loop.time())
        if delay <= 0:
            return result
        await asyncio.sleep(delay)


class BatchItemLease:
    """Keep initialization and execution leased until their supervisor exits."""

    def __init__(self, repository, *, item_id: str, owner: str, seconds: int) -> None:
        self._repository = repository
        self.item_id = item_id
        self.owner = owner
        self._seconds = seconds
        self.valid = True
        self.renewal_uncertain = False
        # Host authority, not storage ownership: the lease can still be live.
        self.owner_refused = False
        self._stop = asyncio.Event()
        self._renew_lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None

    async def renew(self) -> bool:
        async with self._renew_lock:
            if not self.valid:
                return False
            try:
                result = await self._repository.renew_item_lease(self.item_id, lease_owner=self.owner, lease_seconds=self._seconds, now=datetime.now(UTC))
                self.valid = result["valid"]
            except Exception:
                # Stop work on uncertainty. A final evidence write can still
                # check this exact lease owner atomically in the repository.
                self.renewal_uncertain = True
                self.valid = False
                logger.exception("Durable batch lease renewal failed (item_id=%s)", self.item_id)
            return self.valid

    async def _heartbeat(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=max(1.0, self._seconds / 3))
            except TimeoutError:
                if not await self.renew():
                    break
        # The lease is gone but its supervisor has not exited: say so until it does.
        while not self._stop.is_set():
            await self.hold_stop()
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=max(1.0, self._seconds / 3))
            except TimeoutError:
                pass

    async def hold_stop(self) -> None:
        try:
            await self._repository.hold_item_stop(self.item_id, stop_owner=self.owner, lease_seconds=self._seconds, now=datetime.now(UTC))
        except Exception:
            logger.warning("Could not record that a batch item is still stopping (item_id=%s)", self.item_id, exc_info=True)

    async def __aenter__(self) -> BatchItemLease:
        if await self.renew():
            self._task = asyncio.create_task(self._heartbeat(), name=f"batch-item-lease-{self.item_id}")
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self._stop.set()
        if self._task is None:
            return
        cancellation: asyncio.CancelledError | None = None
        # Never leave a renewal writing after this execution releases ownership.
        # Database calls retain their normal connection/statement timeouts.
        while not self._task.done():
            try:
                await asyncio.wait({self._task})
            except asyncio.CancelledError as error:
                if cancellation is None:
                    cancellation = error
        self._task.result()
        if cancellation is not None:
            raise cancellation
