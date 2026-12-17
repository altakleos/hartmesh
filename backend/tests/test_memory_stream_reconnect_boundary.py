import asyncio
import json
from contextlib import aclosing
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from _router_auth_helpers import make_authed_test_app
from fastapi import FastAPI, Request
from langgraph_sdk.sse import SSEDecoder, aiter_lines_raw
from starlette.responses import StreamingResponse

from app.gateway.auth.models import User
from app.gateway.routers import thread_runs
from deerflow.runtime import RunManager, RunStatus
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.runtime.stream_bridge import END_SENTINEL, MemoryStreamBridge, StreamEvent, StreamGap


@pytest.mark.asyncio
@pytest.mark.parametrize("capacity", [1, 2, 256])
async def test_reconnect_replays_all_successors_of_last_evicted_event(capacity):
    bridge = MemoryStreamBridge(queue_maxsize=capacity)
    run_id = "complete-reconnect"
    await bridge.publish(run_id, "messages", {"index": 0})
    live = bridge.subscribe(run_id)
    try:
        cursor = await anext(live)
        assert isinstance(cursor, StreamEvent)
        for index in range(1, capacity + 1):
            await bridge.publish(run_id, "messages", {"index": index})
        await bridge.publish_end(run_id)

        live_events = [entry async for entry in live]
        reconnect = bridge.subscribe(run_id, last_event_id=cursor.id)
        try:
            replayed = await asyncio.wait_for(anext(reconnect), timeout=1)
            assert replayed == live_events[0]
            remaining = [entry async for entry in reconnect]
            assert [replayed, *remaining] == live_events
        finally:
            await reconnect.aclose()

        assert [entry.data for entry in live_events[:-1]] == [{"index": index} for index in range(1, capacity + 1)]
        assert live_events[-1] is END_SENTINEL
    finally:
        await live.aclose()
        await bridge.close()


@pytest.mark.asyncio
async def test_reconnect_reports_gap_when_a_successor_was_evicted():
    bridge = MemoryStreamBridge(queue_maxsize=2)
    run_id = "incomplete-reconnect"
    await bridge.publish(run_id, "messages", {"index": 0})
    live = bridge.subscribe(run_id)
    try:
        cursor = await anext(live)
        for index in range(1, 4):
            await bridge.publish(run_id, "messages", {"index": index})
        await bridge.publish_end(run_id)
        live_events = [entry async for entry in live]
        replayed = [entry async for entry in bridge.subscribe(run_id, last_event_id=cursor.id)]
        assert len(replayed) == 1
        assert isinstance(replayed[0], StreamGap)
        assert replayed == live_events
        assert replayed[0].requested_event_id == cursor.id
    finally:
        await live.aclose()
        await bridge.close()


@pytest.mark.asyncio
async def test_reconnect_after_cleanup_reports_gap_without_recreating_stream():
    bridge = MemoryStreamBridge()
    run_id = "retired-reconnect"
    await bridge.publish(run_id, "messages", {"index": 0})
    initial = bridge.subscribe(run_id)
    try:
        cursor = await anext(initial)
    finally:
        await initial.aclose()
    await bridge.cleanup(run_id)

    reconnect = bridge.subscribe(run_id, last_event_id=cursor.id)
    try:
        assert await asyncio.wait_for(anext(reconnect), timeout=1) == StreamGap(cursor.id, None, None)
        with pytest.raises(StopAsyncIteration):
            await anext(reconnect)
        assert not await bridge.stream_exists(run_id)

        await bridge.publish(run_id, "messages", {"index": 1})
        await bridge.publish_end(run_id)
        replay = [entry async for entry in bridge.subscribe(run_id)]
        assert replay[0].data == {"index": 1}
        assert replay[1:] == [END_SENTINEL]
    finally:
        await reconnect.aclose()
        await bridge.close()


def _observer_app(manager, bridge, user):
    app = make_authed_test_app(user_factory=lambda: user, bind_current_user=True, signed_in=True)
    app.include_router(thread_runs.router)
    app.state.run_manager = manager
    app.state.stream_bridge = bridge
    return app


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [RunStatus.success, RunStatus.error, RunStatus.timeout, RunStatus.interrupted])
async def test_observer_recovers_after_both_memory_stream_and_local_run_are_evicted(status, monkeypatch):
    owner = User(id=uuid4(), email="owner@example.com", password_hash="x", system_role="user")
    manager = RunManager(store=MemoryRunStore())
    bridge = MemoryStreamBridge()
    app = _observer_app(manager, bridge, owner)
    try:
        record = await manager.create("finished", user_id=str(owner.id))
        await bridge.publish(record.run_id, "messages", "first")
        async with aclosing(bridge.subscribe(record.run_id)) as entries:
            cursor = (await anext(entries)).id
        await bridge.publish(record.run_id, "messages", "second")
        await manager.set_status(record.run_id, status)
        await bridge.publish_end(record.run_id)
        await bridge.cleanup(record.run_id)
        await manager.cleanup(record.run_id, delay=0)
        restored = await manager.get(record.run_id)
        assert restored.store_only and restored.status == status

        def no_subscription(*args, **kwargs):
            pytest.fail("A store-only run cannot subscribe to a process-local stream")

        monkeypatch.setattr(bridge, "subscribe", no_subscription)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            for method, endpoint in (("GET", "join"), ("GET", "stream"), ("POST", "stream")):
                path = f"/api/threads/finished/runs/{record.run_id}/{endpoint}"
                response = await client.request(method, path, headers={"Last-Event-ID": cursor})
                assert response.status_code == 200
                assert response.headers["content-type"].startswith("text/event-stream")
                assert response.headers["cache-control"] == "no-cache, no-transform"
                event, data, *tail = response.text.split("\n")
                assert event == "event: gap" and tail == ["", ""]
                assert json.loads(data.removeprefix("data: ")) == {
                    "code": "stream_replay_gap",
                    "run_id": record.run_id,
                    "requested_event_id": cursor,
                    "earliest_available_event_id": None,
                    "latest_available_event_id": None,
                    "recovery": "reload_durable_state",
                }
                for headers in ({}, {"Last-Event-ID": "bad-id"}):
                    response = await client.request(method, path, headers=headers)
                    assert response.status_code == 200
                    assert response.text == "event: end\ndata: null\n\n"
        assert not await bridge.stream_exists(record.run_id)
    finally:
        await bridge.close()
        await manager.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("method, endpoint", [("GET", "join"), ("GET", "stream"), ("POST", "stream")])
async def test_memory_recovery_requires_access_and_a_retired_terminal_run(method, endpoint):
    owner = User(id=uuid4(), email="owner@example.com", password_hash="x", system_role="user")
    store = MemoryRunStore()
    manager = RunManager(store=store)
    bridge = MemoryStreamBridge()
    app = _observer_app(manager, bridge, owner)
    path = f"/api/threads/finished/runs/run/{endpoint}"
    try:
        async with asyncio.timeout(2), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers={"Last-Event-ID": "1-0"}) as client:
            for status in ("pending", "running"):
                await store.put("run", thread_id="finished", user_id=str(owner.id), status=status)
                assert (await client.request(method, path)).status_code == 409
            await store.put("run", thread_id="finished", user_id=str(owner.id), status="success", operation_kind="checkpoint_write")
            assert (await client.request(method, path)).status_code == 409
            await store.put("run", thread_id="finished", user_id="another-owner", status="success")
            assert (await client.request(method, path)).status_code == 404
            await store.put("run", thread_id="finished", user_id=str(owner.id), status="success")
            assert (await client.request(method, path.replace("finished", "different"))).status_code == 404
            app.state.thread_store.check_access.return_value = False
            assert (await client.request(method, path)).status_code == 404
            app.state.thread_store.check_access.return_value = True
            if method == "POST":
                for action in ("interrupt", "rollback"):
                    assert (await client.post(path, params={"action": action})).status_code == 409
            await bridge.publish("run", "messages", "unowned")
            await bridge.publish_end("run")
            assert (await client.request(method, path)).status_code == 409
            app.state.stream_bridge = SimpleNamespace(supports_cross_process=False)
            assert (await client.request(method, path)).status_code == 409
    finally:
        await bridge.close()
        await manager.shutdown()


@pytest.mark.asyncio
async def test_foreign_cursor_with_same_evicted_sequence_still_reports_gap():
    bridge = MemoryStreamBridge(queue_maxsize=1)
    run_id = "foreign-reconnect"
    try:
        await bridge.publish(run_id, "messages", {"index": 0})
        stream = bridge.subscribe(run_id)
        try:
            cursor = await anext(stream)
        finally:
            await stream.aclose()
        timestamp, sequence = cursor.id.split("-")
        foreign_cursor = f"{int(timestamp) + 1}-{sequence}"
        await bridge.publish(run_id, "messages", {"index": 1})
        await bridge.publish_end(run_id)
        replayed = [entry async for entry in bridge.subscribe(run_id, last_event_id=foreign_cursor)]
        assert len(replayed) == 1
        assert isinstance(replayed[0], StreamGap)
        assert replayed[0].requested_event_id == foreign_cursor
    finally:
        await bridge.close()


@pytest.mark.asyncio
async def test_gateway_sse_reconnect_preserves_complete_retained_output():
    from langchain_core.messages import AIMessageChunk

    from app.gateway.services import sse_consumer
    from deerflow.runtime.serialization import serialize

    bridge = MemoryStreamBridge(queue_maxsize=2)
    manager = RunManager()
    record = await manager.create("complete-sse-reconnect")
    await manager.set_status(record.run_id, RunStatus.success)
    app = FastAPI()

    @app.get("/stream")
    async def stream(request: Request):
        return StreamingResponse(sse_consumer(bridge, record, request, manager, apply_on_disconnect=False), media_type="text/event-stream")

    try:
        payloads = [serialize((AIMessageChunk(content=f"part-{index}", id="answer"), {"langgraph_node": "model"}), mode="messages") for index in range(3)]
        await bridge.publish(record.run_id, "messages", payloads[0])
        initial = bridge.subscribe(record.run_id)
        try:
            cursor = await anext(initial)
        finally:
            await initial.aclose()
        for index in (1, 2):
            await bridge.publish(record.run_id, "messages", payloads[index])
        await bridge.publish_end(record.run_id)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/stream", headers={"Last-Event-ID": cursor.id})
        assert response.status_code == 200
        decoder = SSEDecoder()
        frames = []
        async for line in aiter_lines_raw(response):
            decoded = decoder.decode(line)
            if decoded is not None:
                frames.append(decoded)
        assert [(frame.event, frame.data) for frame in frames] == [
            ("messages", payloads[1]),
            ("messages", payloads[2]),
            ("end", None),
        ]
        assert [frame.id for frame in frames[:-1]] == [entry.id for entry in bridge._streams[record.run_id].events]
    finally:
        await manager.shutdown()
        await bridge.close()
