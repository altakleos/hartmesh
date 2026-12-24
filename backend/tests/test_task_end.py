"""Ending what runs as long as the Gateway: a lost cancellation, a task that never ends, and who is told."""

import asyncio
import logging
import time
from contextlib import suppress
from types import SimpleNamespace

import pytest

from app.gateway import run_input_cleanup
from app.gateway.routers import company_model_keys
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
    lost = asyncio.create_task(_loses(2))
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


async def test_the_upload_sweep_ends_although_a_cancellation_was_lost(monkeypatch):
    monkeypatch.setattr(run_input_cleanup, "cleanup_abandoned_queued_uploads", lambda store, app: _loses(1))
    async with asyncio.timeout(20):
        async with run_input_cleanup.queued_upload_cleanup_lifetime(SimpleNamespace(state=SimpleNamespace(run_store=None))):
            await asyncio.sleep(0)
            began = time.monotonic()
    assert time.monotonic() - began < 4


async def test_the_tests_of_a_company_key_end_although_a_cancellation_was_lost():
    job = asyncio.create_task(_loses(1))
    company_model_keys._RUNNING.add(job)
    job.add_done_callback(company_model_keys._RUNNING.discard)
    await asyncio.sleep(0)
    async with asyncio.timeout(20):
        began = time.monotonic()
        await company_model_keys.stop()
    assert job.cancelled() and time.monotonic() - began < 4
