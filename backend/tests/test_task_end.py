"""Ending what runs as long as the Gateway: a lost cancellation, a task that never ends, and who is told."""

import asyncio
import logging
import time
from contextlib import suppress

import pytest

from app.gateway import account_ends
from app.gateway.auth import account_work
from deerflow.utils import task_end

pytestmark = pytest.mark.asyncio


async def _loses(times: int) -> None:
    """Goes on for ever, and takes no notice of the first ``times`` cancellations."""
    while True:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            if times == 0:
                raise
            times -= 1


async def test_a_task_that_lost_a_cancellation_is_cancelled_again(caplog):
    lost = asyncio.create_task(_loses(1))
    await asyncio.sleep(0)
    began = time.monotonic()
    assert await task_end.end_tasks([lost, None]) == set()
    assert lost.cancelled() and time.monotonic() - began < 4
    assert not caplog.records


async def test_what_does_not_end_is_named_and_the_stop_goes_on(caplog):
    caplog.set_level(logging.ERROR)
    over = asyncio.Event()

    async def stay():
        while not over.is_set():
            with suppress(asyncio.CancelledError):
                await over.wait()

    stays = asyncio.create_task(stay(), name="stays-for-ever")
    ends = asyncio.create_task(_loses(0), name="ends")
    await asyncio.sleep(0)
    began = time.monotonic()
    assert await task_end.end_tasks([stays, ends], seconds=0.2) == {stays}
    assert time.monotonic() - began < 2
    assert ends.cancelled()
    [record] = caplog.records
    assert "stays-for-ever" in record.getMessage() and "test_task_end.py:" in record.getMessage()
    over.set()
    await stays


async def test_what_ended_before_or_with_an_error_is_no_trouble(caplog):
    async def fails():
        try:
            await asyncio.sleep(60)
        finally:
            raise RuntimeError("while it was cancelled")

    async def nothing():
        return None

    done, failing = asyncio.create_task(nothing()), asyncio.create_task(fails())
    await asyncio.sleep(0)
    assert await task_end.end_tasks([done, failing]) == set()
    assert await task_end.end_tasks([]) == set()
    assert not caplog.records


async def test_who_cleans_up_for_a_second_is_left_to_finish(caplog):
    """A database connection that is cancelled again while it closes is never given back."""
    given_back = []

    async def holds():
        try:
            await asyncio.sleep(60)
        finally:
            await asyncio.sleep(1)
            given_back.append(True)

    holding = asyncio.create_task(holds())
    await asyncio.sleep(0)
    assert await task_end.end_tasks([holding]) == set()
    assert given_back and not caplog.records


async def test_the_stop_of_the_account_work_says_what_it_waits_for(caplog, monkeypatch):
    monkeypatch.setattr(task_end, "TELL_SECONDS", 0.1)
    over = asyncio.Event()

    async def cleans_up():
        try:
            await asyncio.sleep(60)
        finally:
            await over.wait()

    here = account_ends.HereEnds(None)
    work = account_work.AccountWork(None, here=here)
    work._working["toni"] = asyncio.create_task(cleans_up(), name="account-work-on-one")
    here._end("browser", "toni", cleans_up)
    await asyncio.sleep(0.01)
    stopping = asyncio.create_task(work.stop())
    async with asyncio.timeout(20):
        while len(caplog.records) < 1:
            await asyncio.sleep(0.01)
        assert "account-work-on-one" in caplog.text and "test_task_end.py:" in caplog.text
        assert not stopping.done()
        over.set()
        await stopping
    assert here._ending == {}


async def test_a_wait_without_a_limit_says_nothing_when_it_is_short(caplog):
    quick = asyncio.create_task(_loses(0))
    await asyncio.sleep(0)
    quick.cancel()
    await task_end.wait_and_tell([quick])
    await task_end.wait_and_tell([])
    assert quick.cancelled() and not caplog.records
