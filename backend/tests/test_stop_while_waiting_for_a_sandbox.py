"""Stop ends the wait for a free sandbox; a container already being made is settled.

An acquisition runs to its end when its caller is cancelled, because a container
nobody holds would keep its slot. Waiting for a slot makes nothing, so it must not
be part of that: here the wait may last a minute and Stop has to end it in seconds.
"""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest
from _sandbox_provider_fakes import _FakeBackend, _make_provider
from test_failed_model_call_privacy import real_executor as _real_executor

from deerflow.sandbox import middleware, tools
from deerflow.sandbox.lease import get_sandbox_lease_manager

real_executor = _real_executor

USER = "waiting-owner"
WAIT_SECONDS = 60
AT_ONCE_SECONDS = 15


@pytest.fixture
def busy(tmp_path, monkeypatch):
    """Two places, both in use, and a wait far longer than any test may take."""
    provider, backend = _make_provider(tmp_path, monkeypatch, replicas=2)
    provider._config["capacity_wait_timeout"] = WAIT_SECONDS
    held = [provider.acquire("holder-a", user_id=USER), provider.acquire("holder-b", user_id=USER)]
    monkeypatch.setattr(middleware, "get_sandbox_provider", lambda: provider)
    monkeypatch.setattr(tools, "get_sandbox_provider", lambda: provider)
    return provider, backend, held


def _live(backend) -> list[str]:
    return sorted(sandbox_id for sandbox_id, alive in backend.alive.items() if alive)


def _waiting(provider) -> list:
    return getattr(provider, "_capacity_async_waiters", None) or []


async def _until(condition, what: str, task=None) -> None:
    deadline = time.monotonic() + AT_ONCE_SECONDS
    while not condition():
        if task is not None and task.done():
            task.result()
        assert time.monotonic() < deadline, what
        await asyncio.sleep(0.005)


async def _stopped(task) -> None:
    done, _pending = await asyncio.wait({task}, timeout=AT_ONCE_SECONDS)
    assert done, "Stop did not end the wait"
    assert task.cancelled()


def _runtime(thread: str, owner: str):
    return SimpleNamespace(
        state={},
        context={"thread_id": thread, "user_id": USER, "sandbox_lease_owner_id": owner},
        config={"configurable": {"thread_id": thread}},
    )


async def _before_the_first_step(thread: str) -> None:
    await middleware.SandboxMiddleware()._acquire_sandbox_async(thread, user_id=USER, owner_id=f"run-of-{thread}")


async def _at_the_first_tool(thread: str) -> None:
    await tools.ensure_sandbox_initialized_async(_runtime(thread, f"run-of-{thread}"))


async def _without_a_lease(thread: str) -> None:
    await middleware.get_sandbox_provider().acquire_async(thread, user_id=USER)


@pytest.mark.anyio
@pytest.mark.parametrize("way", [_before_the_first_step, _at_the_first_tool, _without_a_lease])
async def test_stop_ends_the_wait_of_a_run(busy, way):
    provider, backend, held = busy
    for attempt in range(3):
        task = asyncio.create_task(way(f"waiting-{attempt}"))
        await _until(lambda: _waiting(provider), "the run never waited", task)
        task.cancel()
        await _stopped(task)
        assert _waiting(provider) == [] and provider._starting == set()
    assert _live(backend) == sorted(held)
    assert get_sandbox_lease_manager(provider)._bindings_by_owner == {}


@pytest.mark.anyio
async def test_stop_ends_the_wait_of_a_helper(busy, real_executor):
    """A helper waits on the loop all helpers share, not on its run's."""
    provider, backend, held = busy
    ended = threading.Event()

    async def helper():
        try:
            await _at_the_first_tool("helped-thread")
        finally:
            ended.set()

    future = real_executor.run_on_isolated_subagent_loop(helper())
    await _until(lambda: _waiting(provider), "the helper never waited", future)
    future.cancel()
    assert await asyncio.to_thread(ended.wait, AT_ONCE_SECONDS), "Stop did not end the helper's wait"
    assert _waiting(provider) == [] and provider._starting == set()
    assert _live(backend) == sorted(held)


@pytest.mark.anyio
@pytest.mark.parametrize("order", ["stop first", "place first"])
async def test_the_place_goes_to_the_next_one_waiting(busy, order):
    """Also when the place comes free in the same moment as the Stop."""
    provider, backend, held = busy
    first = asyncio.create_task(_at_the_first_tool("first-waiting"))
    await _until(lambda: len(_waiting(provider)) == 1, "the first never waited")
    second = asyncio.create_task(_at_the_first_tool("second-waiting"))
    await _until(lambda: len(_waiting(provider)) == 2, "the second never waited")

    if order == "stop first":
        first.cancel()
        await _stopped(first)
        assert not second.done()
        provider.destroy(held[0])
    else:
        # Both before the loop runs again: the first is woken and stopped at once.
        provider.destroy(held[0])
        first.cancel()
        await _stopped(first)

    await asyncio.wait_for(second, AT_ONCE_SECONDS)
    bindings = get_sandbox_lease_manager(provider)._bindings_by_owner
    assert set(bindings) == {"run-of-second-waiting"}
    assert _live(backend) == sorted([held[1], bindings["run-of-second-waiting"].sandbox_id])
    assert len(backend.created) == 3, "nothing was made for the one that was stopped"


class _SlowBackend(_FakeBackend):
    """Holds the creation until the test lets it end."""

    def __init__(self) -> None:
        super().__init__()
        self.begun, self.go_on = threading.Event(), threading.Event()

    def create(self, thread_id, sandbox_id, **kwargs):
        self.begun.set()
        assert self.go_on.wait(AT_ONCE_SECONDS)
        return super().create(thread_id, sandbox_id, **kwargs)


@pytest.mark.anyio
async def test_a_creation_that_has_begun_is_ended_and_its_place_is_given_on(tmp_path, monkeypatch):
    provider, _unused = _make_provider(tmp_path, monkeypatch, replicas=1)
    provider._config["capacity_wait_timeout"] = WAIT_SECONDS
    backend = provider._backend = _SlowBackend()
    monkeypatch.setattr(tools, "get_sandbox_provider", lambda: provider)

    first = asyncio.create_task(_at_the_first_tool("begun"))
    await _until(backend.begun.is_set, "the creation never began")
    second = asyncio.create_task(_at_the_first_tool("next"))
    await _until(lambda: _waiting(provider), "the second never waited")
    first.cancel()
    await asyncio.sleep(0.1)
    first.cancel()
    await asyncio.sleep(0.1)
    assert not first.done(), "a container being made is not left behind"

    backend.go_on.set()
    await _stopped(first)
    await asyncio.wait_for(second, AT_ONCE_SECONDS)
    bindings = get_sandbox_lease_manager(provider)._bindings_by_owner
    assert set(bindings) == {"run-of-next"}
    assert _live(backend) == [bindings["run-of-next"].sandbox_id]
    assert provider._starting == set()
