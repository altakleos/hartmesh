"""The whole lookup shares its original time and settings across worker queues."""

import asyncio
import threading
from types import SimpleNamespace

import pytest

from app import embedding_service
from deerflow.agents.memory import read_lifetime, tools
from deerflow.agents.memory.backends.deermem.deermem.config import DeerMemConfig, EmbeddingConfig
from deerflow.agents.memory.backends.deermem.deermem.core import embedding, mixed
from deerflow.config import app_config
from deerflow.tools.types import Runtime


@pytest.mark.asyncio
async def test_local_queue_skips_a_text_that_cannot_fit(monkeypatch):
    now = [0]
    monkeypatch.setattr(embedding_service, "time_ns", lambda: now[0] * 1_000_000)
    encoded = []

    def encode(text):
        now[0] += 20
        encoded.append(text)
        return [1]

    run = embedding_service.vectors(encode)
    assert await run(["initial"], deadline_ms=100)
    assert await run(["next"], deadline_ms=100)
    with pytest.raises(TimeoutError):
        await run(["late"], deadline_ms=50)
    assert await run(["fresh"], deadline_ms=200)
    assert encoded == ["initial", "next", "fresh"]


@pytest.mark.asyncio
async def test_service_rechecks_deadline_inside_worker(monkeypatch):
    times = [1]
    monkeypatch.setattr(embedding_service, "time_ns", lambda: times[0] * 1_000_000)
    calls = []
    run = embedding_service.vectors(calls.append)
    original = asyncio.to_thread

    async def late(*args):
        times[0] = 3
        return await original(*args)

    monkeypatch.setattr(asyncio, "to_thread", late)
    with pytest.raises(TimeoutError):
        await run(["stale"], deadline_ms=2)
    assert not calls


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", [tools.look_up_tool, tools.memory_search_tool])
@pytest.mark.parametrize("action", ["cancel", "change", "expire", "ok"])
async def test_async_tool_waits_are_part_of_the_lookup(monkeypatch, tool, action):
    service = EmbeddingConfig(url="http://old.invalid", model="lamp", dimensions=2)
    installed = SimpleNamespace(memory=object())
    monkeypatch.setattr(app_config, "peek_loaded_app_config", lambda **kw: installed)
    config = DeerMemConfig(embedding_settings=lambda: service, embedding_lifetime=read_lifetime.current)
    asked = []
    entered, release, done = threading.Event(), threading.Event(), threading.Event()
    now = [10.0]
    monkeypatch.setattr(embedding, "monotonic", lambda: now[0])
    monkeypatch.setattr(read_lifetime, "monotonic", lambda: now[0], raising=False)

    def question(self, texts, **kw):
        asked.append(kw["deadline"])
        return SimpleNamespace(result=lambda: [[1, 2]])

    def search(*args, **kw):
        entered.set()
        try:
            assert release.wait(4)
            with mixed.reading(config, "question") as (call, _):
                mixed.ready(call)
            return "done"
        finally:
            done.set()

    monkeypatch.setattr(embedding.Client, "questions", question)
    monkeypatch.setattr(tools, "_kept_in_run", search)
    runtime = Runtime(state={}, context={}, config={}, stream_writer=lambda _: None, tool_call_id="call", store=None)
    task = asyncio.create_task(tool.ainvoke({"runtime": runtime, "query": "question"}))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        if action == "change":
            installed = SimpleNamespace(memory=object())
            service = service.model_copy(update={"model": "other"})
        if action == "cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        now[0] += 1.1 if action == "expire" else 0.2
    finally:
        release.set()
    if action != "cancel":
        assert await task == "done"
    assert await asyncio.to_thread(done.wait, 2)
    assert asked == ([11.0] if action == "ok" else [])


def test_handoffs_and_running_searches_share_the_same_allowance(monkeypatch):
    from deerflow.agents.memory import database_storage
    from deerflow.agents.memory.backends.deermem.deermem.core.admission import Capacity

    service = EmbeddingConfig(url="http://new.invalid", model="lamp", dimensions=2, max_active=1, max_waiting=0)
    app = SimpleNamespace(memory=SimpleNamespace(enabled=True, backend_config={"embedding": service}))
    monkeypatch.setattr(app_config, "peek_loaded_app_config", lambda **kwargs: app)
    monkeypatch.setattr(database_storage, "live_embedding_settings", lambda: service)
    capacity = Capacity()
    monkeypatch.setattr(embedding, "capacity", capacity)
    config = DeerMemConfig(embedding=service, embedding_lifetime=read_lifetime.current)
    with read_lifetime.reading() as first:
        assert not first.refused
        with read_lifetime.reading() as second:
            assert second.refused
            with mixed.reading(config, "overflow") as (call, _):
                assert call is None
        assert capacity.enter(service, lambda: 1.0, first) is None
        try:
            with read_lifetime.reading() as third:
                assert third.refused
        finally:
            capacity.leave()
    with read_lifetime.reading() as fourth:
        assert not fourth.refused
    assert capacity.snapshot()["full"] == 1
