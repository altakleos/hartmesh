"""An established subscriber must not idle forever after retained data is deleted."""

import asyncio
import json
from contextlib import aclosing
from uuid import uuid4

import anyio
import httpx
import pytest
from _router_auth_helpers import make_authed_test_app
from langgraph.store.memory import InMemoryStore
from test_stream_bridge import REDIS_TEST_URL, _DelayedBlockingReadRedis, _FakeRedis, _redis_available

from app.gateway.auth.models import User
from app.gateway.routers import thread_runs
from deerflow.persistence.thread_meta.memory import MemoryThreadMetaStore
from deerflow.runtime import (
    ORPHAN_RECOVERY_STOP_REASON,
    MemoryStreamBridge,
    RunManager,
    RunStatus,
    StreamEvent,
    StreamGap,
    ThreadOperationKind,
)
from deerflow.runtime.stream_bridge.base import END_SENTINEL, HEARTBEAT_SENTINEL
from deerflow.runtime.stream_bridge.redis import RedisStreamBridge


class _ConnectedRequest:
    """A live client whose body was read: ``receive`` blocks until disconnect."""

    headers = {}

    async def is_disconnected(self):
        return False

    async def receive(self):
        await asyncio.Event().wait()


class _AfterFirstEntryBridge:
    """Proxy that awaits *hook* once, when the consumer asks for the second entry."""

    def __init__(self, bridge, hook):
        self._bridge = bridge
        self._hook = hook

    def __getattr__(self, name):
        return getattr(self._bridge, name)

    def subscribe(self, run_id, **kwargs):
        async def _entries():
            hooked = False
            async for entry in self._bridge.subscribe(run_id, **kwargs):
                yield entry
                if not hooked:
                    hooked = True
                    await self._hook()

        return _entries()


class _ProducerLeaseBridge:
    """Retained stream with a controlled cross-process producer state."""

    producer_lease_recovery_enabled = True

    def __init__(self, state="expired"):
        self.state = state
        self.expired_producer_cleanup_calls: list[str] = []

    async def stream_exists(self, run_id):
        return True

    async def producer_lease_state(self, run_id):
        return self.state

    async def cleanup_expired_producer(self, run_id):
        self.expired_producer_cleanup_calls.append(run_id)
        return self.state == "expired"

    async def subscribe(self, run_id, *, last_event_id=None):
        yield HEARTBEAT_SENTINEL
        yield HEARTBEAT_SENTINEL
        await asyncio.Event().wait()


class _TailAfterExpiredHeartbeatBridge(_ProducerLeaseBridge):
    def __init__(self):
        super().__init__("expired")
        self.tail_consumed = asyncio.Event()

    async def subscribe(self, run_id, *, last_event_id=None):
        yield HEARTBEAT_SENTINEL
        yield StreamEvent(id="2-0", event="values", data={"tail": True})
        self.tail_consumed.set()
        yield END_SENTINEL


class _ReactivatedProducerBridge(_ProducerLeaseBridge):
    async def cleanup_expired_producer(self, run_id):
        self.expired_producer_cleanup_calls.append(run_id)
        self.state = "active"
        return False


class _FailingProducerCleanupBridge(_ProducerLeaseBridge):
    async def cleanup_expired_producer(self, run_id):
        self.expired_producer_cleanup_calls.append(run_id)
        raise TimeoutError("producer cleanup unavailable")


class _MissingActiveProducerBridge(_ProducerLeaseBridge):
    def __init__(self):
        super().__init__("active")

    async def stream_exists(self, run_id):
        return False


class _MissingThenTailBridge(_TailAfterExpiredHeartbeatBridge):
    def __init__(self):
        super().__init__()
        self.exists_calls = 0

    async def stream_exists(self, run_id):
        self.exists_calls += 1
        return self.exists_calls > 1

    async def subscribe(self, run_id, *, last_event_id=None):
        yield StreamEvent(id="2-0", event="values", data={"tail": True})
        self.tail_consumed.set()
        yield END_SENTINEL


@pytest.fixture
async def cleanup_bridge(request):
    if request.param == "memory":
        bridge = MemoryStreamBridge(heartbeat_interval=0.01)
        try:
            yield bridge
        finally:
            await bridge.close()
        return
    real = request.param == "redis"
    # HartMesh probes Redis lazily (a fixture, not an import-time skipif), and
    # pytest.param cannot carry a usefixtures mark, so skip the real case here.
    if real and not _redis_available():
        pytest.skip(f"Redis not reachable at {REDIS_TEST_URL}")
    bridge = RedisStreamBridge(
        redis_url=REDIS_TEST_URL if real else "redis://fake",
        key_prefix="test-cleanup-gap",
        heartbeat_interval=0.01,
        client=None if real else _FakeRedis(),
    )
    try:
        yield bridge
    finally:
        await bridge.cleanup("cleanup-gap")
        await bridge.close()


BACKENDS = ["fake", pytest.param("redis", marks=[pytest.mark.integration])]


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
@pytest.mark.parametrize("consumed", [1, 64, 65])
async def test_deleted_observed_stream_reports_gap(cleanup_bridge, consumed):
    bridge = cleanup_bridge
    for index in range(130):
        await bridge.publish("cleanup-gap", "messages", {"index": index})
    await bridge.publish_end("cleanup-gap")
    stream = bridge.subscribe("cleanup-gap")
    try:
        cursor = None
        for _ in range(consumed):
            cursor = await anext(stream)
        await bridge.cleanup("cleanup-gap")
        # The already-fetched batch may drain, but the absent next batch is a gap.
        with anyio.fail_after(2):
            while True:
                entry = await anext(stream)
                assert entry is not HEARTBEAT_SENTINEL
                assert entry is not END_SENTINEL
                if isinstance(entry, StreamGap):
                    break
                cursor = entry
        assert entry == StreamGap(cursor.id, None, None)
        with pytest.raises(StopAsyncIteration):
            await anext(stream)
    finally:
        await stream.aclose()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
async def test_unpublished_stream_still_waits_for_its_producer(cleanup_bridge):
    bridge = cleanup_bridge
    stream = bridge.subscribe("cleanup-gap")
    try:
        with anyio.fail_after(2):
            assert await anext(stream) is HEARTBEAT_SENTINEL
            await bridge.publish("cleanup-gap", "messages", {"index": 0})
            await bridge.publish_end("cleanup-gap")
            entries = [entry async for entry in stream]
        assert entries[0].data == {"index": 0}
        assert entries[-1] is END_SENTINEL
    finally:
        await stream.aclose()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
async def test_deleted_stream_after_initial_wakeup_reports_gap(cleanup_bridge):
    bridge = cleanup_bridge
    delayed = _DelayedBlockingReadRedis(bridge._redis)
    bridge._redis = delayed
    stream = bridge.subscribe("cleanup-gap", heartbeat_interval=1)
    pending = asyncio.create_task(anext(stream))
    try:
        with anyio.fail_after(2):
            await delayed.blocking_read_started.wait()
            await bridge.publish("cleanup-gap", "messages", {"index": 0})
            await delayed.wake_response_captured.wait()
            await bridge.cleanup("cleanup-gap")
            delayed.release_wake_response.set()
            assert await pending == StreamGap(None, None, None)
        with pytest.raises(StopAsyncIteration):
            await anext(stream)
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        await stream.aclose()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
async def test_gateway_emits_recovery_gap_after_stream_cleanup(cleanup_bridge):
    from app.gateway.services import sse_consumer

    bridge = cleanup_bridge
    manager = RunManager()
    record = await manager.create("cleanup-gap-thread")
    run_id = record.run_id
    try:
        await manager.set_status(run_id, RunStatus.success)
        for index in range(70):
            await bridge.publish(run_id, "messages", {"index": index})
        await bridge.publish_end(run_id)
        stream = sse_consumer(bridge, record, _ConnectedRequest(), manager, apply_on_disconnect=False)
        try:
            assert (await anext(stream)).startswith("event: messages\n")
            await bridge.cleanup(run_id)
            with anyio.fail_after(2):
                frames = [frame async for frame in stream]
            assert frames[-1].startswith("event: gap\n")
            data = json.loads(frames[-1].split("data: ", 1)[1])
            assert data["recovery"] == "reload_durable_state"
            assert data["latest_available_event_id"] is None
            assert not any(frame.startswith("event: end\n") for frame in frames)
            assert record.status == RunStatus.success
        finally:
            await stream.aclose()
    finally:
        await bridge.cleanup(run_id)
        await manager.shutdown()


def _run_client(manager, bridge, router=thread_runs):
    app = make_authed_test_app()
    app.include_router(router.router)
    app.state.run_manager = manager
    app.state.stream_bridge = bridge
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _publish_finished_run(manager, bridge, record):
    await bridge.publish(record.run_id, "messages", "first")
    async with aclosing(bridge.subscribe(record.run_id)) as subscription:
        cursor = (await anext(subscription)).id
    await bridge.publish(record.run_id, "messages", "second")
    await manager.set_status(record.run_id, RunStatus.success)
    await bridge.publish_end(record.run_id)
    return cursor


@pytest.fixture
async def legacy_reader(request, cleanup_bridge):
    """A signed-in reader on a legacy thread, hitting the owner or a peer."""
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    viewer = User(id=uuid4(), email="viewer@example.com", password_hash="x", system_role="user")
    app = make_authed_test_app(user_factory=lambda: viewer, bind_current_user=True, signed_in=True)
    app.include_router(thread_runs.router)
    app.state.thread_store = MemoryThreadMetaStore(InMemoryStore())
    app.state.stream_bridge = cleanup_bridge
    store = MemoryRunStore()
    owner, peer = RunManager(store=store), RunManager(store=store)
    app.state.run_manager = peer if request.param == "peer" else owner
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield owner, app.state, viewer, client
    finally:
        await peer.shutdown()
        await owner.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", ["memory", *BACKENDS], indirect=True)
@pytest.mark.parametrize("legacy_reader", ["cached", "peer"], indirect=True)
@pytest.mark.parametrize("legacy", ["missing", "own"])
async def test_legacy_thread_observers_require_run_owner(cleanup_bridge, legacy_reader, legacy):
    owner, state, viewer, client = legacy_reader
    if legacy == "own":
        await state.thread_store.create("legacy", user_id=str(viewer.id))
    record = await owner.create("legacy", user_id=str(uuid4()), metadata={"subject": "private"})
    path = f"/api/threads/legacy/runs/{record.run_id}"
    try:
        cursor = await _publish_finished_run(owner, cleanup_bridge, record)
        assert (await state.run_manager.get(record.run_id)).store_only is (state.run_manager is not owner)
        for retained in (True, False):
            if not retained:
                await cleanup_bridge.cleanup(record.run_id)
            for method, suffix in (("GET", ""), ("GET", "/join"), ("GET", "/stream"), ("POST", "/stream")):
                response = await client.request(method, path + suffix, headers={"Last-Event-ID": cursor})
                assert response.status_code == 404, (method, suffix, response.text)
                assert response.json() == {"detail": f"Run {record.run_id} not found"}
    finally:
        await cleanup_bridge.cleanup(record.run_id)


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", ["memory", *BACKENDS], indirect=True)
@pytest.mark.parametrize("legacy_reader", ["cached", "peer"], indirect=True)
async def test_cancel_cannot_interrupt_or_drain_a_foreign_run(cleanup_bridge, legacy_reader):
    owner, state, viewer, client = legacy_reader
    await state.thread_store.create("legacy", user_id=str(viewer.id))
    record = await owner.create("legacy", user_id=str(uuid4()), metadata={"subject": "private"})
    path = f"/api/threads/legacy/runs/{record.run_id}"
    try:
        await owner.set_status(record.run_id, RunStatus.running)
        await cleanup_bridge.publish(record.run_id, "messages", "private")
        await cleanup_bridge.publish_end(record.run_id)
        assert (await client.get(path)).status_code == 404
        for endpoint in ("cancel", "stream"):
            for action in ("interrupt", "rollback"):
                response = await client.post(f"{path}/{endpoint}", params={"action": action})
                assert response.status_code == 404, response.text
                assert record.status == RunStatus.running and not record.abort_event.is_set()
    finally:
        await cleanup_bridge.cleanup(record.run_id)


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", ["memory", *BACKENDS], indirect=True)
@pytest.mark.parametrize("legacy_reader", ["cached", "peer"], indirect=True)
async def test_run_routes_cannot_control_or_stream_thread_operations(cleanup_bridge, legacy_reader):
    owner, state, viewer, client = legacy_reader
    await state.thread_store.create("legacy", user_id=str(viewer.id))
    async with owner.reserve_thread_operation("legacy", kind=ThreadOperationKind.checkpoint_write, user_id=str(viewer.id)) as record:
        assert (await state.run_manager.get(record.run_id)).store_only is (state.run_manager is not owner)
        try:
            await cleanup_bridge.publish(record.run_id, "messages", "must never be streamed")
            await cleanup_bridge.publish_end(record.run_id)
            for method, suffix in (("GET", ""), ("GET", "/join"), ("GET", "/stream"), ("POST", "/stream"), ("POST", "/cancel"), ("POST", "/stream?action=interrupt")):
                response = await client.request(method, f"/api/threads/legacy/runs/{record.run_id}{suffix}")
                assert response.status_code == 409, (method, suffix, response.text)
                assert not record.abort_event.is_set()
        finally:
            await cleanup_bridge.cleanup(record.run_id)


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", ["memory", *BACKENDS], indirect=True)
@pytest.mark.parametrize("method, endpoint", [("GET", "join"), ("GET", "stream"), ("POST", "stream")])
async def test_run_reconnect_after_cleanup_reports_gap(cleanup_bridge, method, endpoint):
    bridge = cleanup_bridge
    manager = RunManager()
    record = await manager.create("cleanup-gap-thread")
    run_id = record.run_id
    path = f"/api/threads/{record.thread_id}/runs/{run_id}/{endpoint}"
    try:
        cursor = await _publish_finished_run(manager, bridge, record)

        async with _run_client(manager, bridge) as client:
            headers = {"Last-Event-ID": cursor}
            with anyio.fail_after(2):
                retained = await client.request(method, path, headers=headers)
                assert retained.status_code == 200
                assert [line for line in retained.text.splitlines() if line.startswith("event: ")] == ["event: messages", "event: end"]
                assert 'event: messages\ndata: "second"' in retained.text

                await bridge.cleanup(run_id)
                for no_cursor in ({}, {"Last-Event-ID": "malformed"}):
                    fresh = await client.request(method, path, headers=no_cursor)
                    assert fresh.status_code == 200
                    assert fresh.text == "event: end\ndata: null\n\n"

                expired = await client.request(method, path, headers=headers)
                assert expired.status_code == 200
                assert [line for line in expired.text.splitlines() if line.startswith("event: ")] == ["event: gap"]
                data = next(line.removeprefix("data: ") for line in expired.text.splitlines() if line.startswith("data: "))
                assert json.loads(data) == {
                    "code": "stream_replay_gap",
                    "run_id": run_id,
                    "requested_event_id": cursor,
                    "earliest_available_event_id": None,
                    "latest_available_event_id": None,
                    "recovery": "reload_durable_state",
                }
    finally:
        await bridge.cleanup(run_id)
        await manager.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", ["memory", *BACKENDS], indirect=True)
@pytest.mark.parametrize("thread_scoped", [True, False], ids=["thread", "stateless"])
async def test_new_stream_ignores_old_cursor_and_keyed_retry_resumes(cleanup_bridge, thread_scoped, monkeypatch):
    from app.gateway.routers import runs
    from app.gateway.services import RunStart

    bridge = cleanup_bridge
    manager = RunManager()
    record = await manager.create("new-stream-thread")
    await manager.set_status(record.run_id, RunStatus.running)
    request_count = 0

    async def admit(*args, **kwargs):
        nonlocal request_count
        request_count += 1
        return RunStart(record, created=request_count == 1, reused=request_count > 1)

    entered = asyncio.Event()
    subscribe = bridge.subscribe

    async def entries(*args, **kwargs):
        entered.set()
        async for entry in subscribe(*args, **kwargs):
            yield entry

    monkeypatch.setattr(bridge, "subscribe", entries)
    router = thread_runs if thread_scoped else runs
    monkeypatch.setattr(router, "start_run_reporting_reuse", admit)
    path = f"/api/threads/{record.thread_id}/runs/stream" if thread_scoped else "/api/runs/stream"
    headers = {"Last-Event-ID": "1700000000000-0"}
    if thread_scoped:
        headers["Idempotency-Key"] = "retry"
    try:
        async with _run_client(manager, bridge, router) as client:
            with anyio.fail_after(2):
                async with asyncio.TaskGroup() as tasks:
                    fresh = tasks.create_task(client.post(path, json={}, headers=headers))
                    await entered.wait()
                    await bridge.publish(record.run_id, "messages", "first")
                    await bridge.publish(record.run_id, "messages", "second")
                    await manager.set_status(record.run_id, RunStatus.success)
                    await bridge.publish_end(record.run_id)
                response = fresh.result()
                assert response.status_code == 200
                assert [line for line in response.text.splitlines() if line.startswith("event: ")] == ["event: messages", "event: messages", "event: end"]
                if thread_scoped:
                    headers["Last-Event-ID"] = next(line.removeprefix("id: ") for line in response.text.splitlines() if line.startswith("id: "))
                    retry = await client.post(path, json={}, headers=headers)
                    assert retry.status_code == 200
                    assert [line for line in retry.text.splitlines() if line.startswith("event: ")] == ["event: messages", "event: end"]
                    assert 'data: "second"' in retry.text
    finally:
        await bridge.cleanup(record.run_id)
        await manager.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
@pytest.mark.parametrize("consumer", ["creator", "creator-after-status", "observer", "retry", "peer", "peer-malformed"])
async def test_first_error_after_terminal_status_is_not_lost_on_a_quiet_stream(cleanup_bridge, consumer):
    """The first Redis write can be a failure reported after status persistence."""
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    owner = RunManager(store=store)
    peer = RunManager(store=store)
    bridge = cleanup_bridge
    record = await owner.create("preflight")
    await owner.set_status(record.run_id, RunStatus.running)
    reader = peer if consumer.startswith("peer") else owner
    snapshot = await reader.get(record.run_id)
    assert snapshot.store_only == (reader is peer)
    request = _ConnectedRequest()
    creator = consumer.startswith("creator")
    request.method = "POST" if creator or consumer == "retry" else "GET"
    if consumer == "peer-malformed":
        request.headers = {"Last-Event-ID": "malformed"}

    commit, committed, publish = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def fail_before_metadata():
        await commit.wait()
        await owner.set_status(record.run_id, RunStatus.error, error="startup failed")
        committed.set()
        await publish.wait()
        await bridge.publish(record.run_id, "error", {"message": "startup failed"})
        await bridge.publish_end(record.run_id)

    record.task = asyncio.create_task(fail_before_metadata())
    stream = sse_consumer(bridge, snapshot, request, reader, apply_on_disconnect=creator, emit_gap_on_missing_stream=consumer == "retry")
    try:
        with anyio.fail_after(2):
            if consumer != "creator-after-status":
                assert await anext(stream) == ": heartbeat\n\n"
            commit.set()
            await committed.wait()
            assert not await bridge.stream_exists(record.run_id)
            assert await anext(stream) == ": heartbeat\n\n"
            publish.set()
            frames = [frame async for frame in stream if frame.startswith("event: ")]
        assert [frame.splitlines()[0] for frame in frames] == ["event: error", "event: end"]
        assert "startup failed" in frames[0]
    finally:
        commit.set()
        publish.set()
        await record.task
        await stream.aclose()
        await bridge.cleanup(record.run_id)
        await peer.shutdown()
        await owner.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
@pytest.mark.parametrize("dispatching", [False, True])
async def test_first_quiet_read_after_local_producer_and_buffer_are_gone(cleanup_bridge, dispatching):
    """A completed finalizer owns END even if its worker still dispatches queued input."""
    from app.gateway.services import sse_consumer

    manager = RunManager()
    record = await manager.create("finished-before-read")
    bridge = cleanup_bridge
    release = asyncio.Event()
    record.task = asyncio.create_task(release.wait())
    stream = sse_consumer(bridge, record, _ConnectedRequest(), manager, apply_on_disconnect=False)
    try:
        with anyio.fail_after(2):
            assert await anext(stream) == ": heartbeat\n\n"
            await _publish_finished_run(manager, bridge, record)
            if dispatching:
                record.finalization_task = asyncio.create_task(bridge.cleanup(record.run_id))
                await record.finalization_task
            else:
                release.set()
                await record.task
                await bridge.cleanup(record.run_id)
            assert await anext(stream) == "event: end\ndata: null\n\n"
            with pytest.raises(StopAsyncIteration):
                await anext(stream)
    finally:
        release.set()
        await record.task
        await stream.aclose()
        await bridge.cleanup(record.run_id)
        await manager.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
async def test_peer_reconnect_observes_cleanup_after_durable_completion(cleanup_bridge):
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    peer = RunManager(store=store)
    run_id = "cleanup-gap"
    await store.put(run_id, thread_id="thread", status="running")
    snapshot = await peer.get(run_id)
    assert snapshot.store_only and snapshot.status == RunStatus.running

    request = _ConnectedRequest()
    request.headers = {"Last-Event-ID": "1-0"}
    stream = sse_consumer(cleanup_bridge, snapshot, request, peer, apply_on_disconnect=False)
    try:
        with anyio.fail_after(1):
            assert await anext(stream) == ": heartbeat\n\n"
            # The owning worker finished and cleaned up while this peer was idle.
            await store.put(run_id, thread_id="thread", status="success")
            frames = [frame async for frame in stream]
        assert len(frames) == 1 and frames[0].startswith("event: gap\n")
        assert '"requested_event_id": "1-0"' in frames[0]
    finally:
        await stream.aclose()
        await peer.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
@pytest.mark.parametrize("cursor,retry", [(None, False), ("malformed", False), (None, True)])
@pytest.mark.parametrize("status", [RunStatus.success, RunStatus.error])
async def test_quiet_peer_misses_entire_completed_stream(cleanup_bridge, cursor, retry, status):
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    owner, peer = RunManager(store=store), RunManager(store=store)
    peer_bridge = RedisStreamBridge(redis_url=REDIS_TEST_URL, client=cleanup_bridge._redis, key_prefix=cleanup_bridge._key_prefix, heartbeat_interval=0.01)
    record = await owner.create("quiet", user_id="viewer")
    request = _ConnectedRequest()
    request.method = "POST" if retry else "GET"
    request.headers = {"Last-Event-ID": cursor} if cursor is not None else {}
    try:
        await owner.set_status(record.run_id, RunStatus.running)
        snapshot = await peer.get(record.run_id, user_id="viewer")
        assert snapshot.store_only and snapshot.status == RunStatus.running
        async with aclosing(sse_consumer(peer_bridge, snapshot, request, peer, apply_on_disconnect=False, emit_gap_on_missing_stream=retry)) as stream:
            with anyio.fail_after(2):
                assert await anext(stream) == ": heartbeat\n\n"
                if status == RunStatus.success:
                    await _publish_finished_run(owner, cleanup_bridge, record)
                else:
                    await owner.set_status(record.run_id, status, error="startup failed")
                    # An untracked worker may take multiple heartbeats to publish its first error.
                    for _ in range(3):
                        assert await anext(stream) == ": heartbeat\n\n"
                    await cleanup_bridge.publish(record.run_id, "error", {"message": "startup failed"})
                    await cleanup_bridge.publish_end(record.run_id)
                await cleanup_bridge.cleanup(record.run_id)
                if status == RunStatus.success:
                    # Emulate cleanup on a previous-version worker with no retirement marker.
                    await cleanup_bridge._redis.delete(cleanup_bridge._retired_key(record.run_id))
                assert not await cleanup_bridge.stream_exists(record.run_id)
                assert await cleanup_bridge.producer_lease_state(record.run_id) == "untracked"
                frames = [frame async for frame in stream if frame.startswith("event: ")]
        if retry:
            assert len(frames) == 1 and frames[0].startswith("event: gap\n")
            data = json.loads(frames[0].split("data: ", 1)[1])
            assert data["requested_event_id"] is None and data["recovery"] == "reload_durable_state"
        else:
            assert frames == ["event: end\ndata: null\n\n"]
    finally:
        await peer_bridge.close()
        await cleanup_bridge.cleanup(record.run_id)
        await peer.shutdown()
        await owner.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
@pytest.mark.parametrize("lease_recovery", [False, True])
async def test_quiet_peer_keeps_waiting_for_a_live_lease_until_cleanup(cleanup_bridge, lease_recovery):
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    bridge = cleanup_bridge
    bridge.producer_lease_recovery_enabled = lease_recovery
    store = MemoryRunStore()
    owner, peer = RunManager(store=store), RunManager(store=store)
    record = await owner.create("quiet", user_id="viewer")
    try:
        assert await bridge.start_producer_lease(record.run_id)
        await owner.set_status(record.run_id, RunStatus.running)
        snapshot = await peer.get(record.run_id, user_id="viewer")
        async with aclosing(sse_consumer(bridge, snapshot, _ConnectedRequest(), peer, apply_on_disconnect=False)) as stream:
            with anyio.fail_after(2):
                assert await anext(stream) == ": heartbeat\n\n"
                await owner.set_status(record.run_id, RunStatus.success)
                assert await anext(stream) == ": heartbeat\n\n"
                await bridge.publish_end(record.run_id)
                await bridge.cleanup(record.run_id)
                assert [frame async for frame in stream if frame.startswith("event: ")] == ["event: end\ndata: null\n\n"]
    finally:
        await bridge.cleanup(record.run_id)
        await peer.shutdown()
        await owner.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
async def test_peer_attaching_after_status_keeps_active_producers_first_error(cleanup_bridge):
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    peer = RunManager(store=store)
    run_id = "cleanup-gap"
    assert await cleanup_bridge.start_producer_lease(run_id)
    try:
        await store.put(run_id, thread_id="thread", status="error", user_id="viewer")
        snapshot = await peer.get(run_id, user_id="viewer")
        async with aclosing(sse_consumer(cleanup_bridge, snapshot, _ConnectedRequest(), peer, apply_on_disconnect=False)) as stream:
            with anyio.fail_after(2):
                assert await anext(stream) == ": heartbeat\n\n"
                await cleanup_bridge.publish(run_id, "error", {"message": "startup failed"})
                await cleanup_bridge.publish_end(run_id)
                assert [frame.splitlines()[0] async for frame in stream if frame.startswith("event: ")] == ["event: error", "event: end"]
    finally:
        await cleanup_bridge.cleanup(run_id)
        await peer.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
async def test_wait_peer_misses_entire_completed_stream(cleanup_bridge):
    from app.gateway.services import wait_for_run_completion
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    owner, peer = RunManager(store=store), RunManager(store=store)
    record = await owner.create("quiet", user_id="viewer")
    await owner.set_status(record.run_id, RunStatus.running)
    snapshot = await peer.get(record.run_id, user_id="viewer")

    async def finish():
        await _publish_finished_run(owner, cleanup_bridge, record)
        await cleanup_bridge.cleanup(record.run_id)

    try:
        with anyio.fail_after(2):
            assert await wait_for_run_completion(_AfterFirstEntryBridge(cleanup_bridge, finish), snapshot, _ConnectedRequest(), peer, apply_on_disconnect=False)
    finally:
        await cleanup_bridge.cleanup(record.run_id)
        await peer.shutdown()
        await owner.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
async def test_wait_rechecks_after_a_gap_and_cleanup_on_resubscription(cleanup_bridge):
    from app.gateway.services import wait_for_run_completion

    manager = RunManager()
    record = await manager.create("wait-resubscribe")
    await manager.set_status(record.run_id, RunStatus.running)
    first = StreamEvent(id="1-0", event="messages", data="first")

    class RacingBridge:
        def __getattr__(self, name):
            return getattr(cleanup_bridge, name)

        async def subscribe(self, run_id, *, last_event_id=None):
            if last_event_id is None:
                yield first
                yield StreamGap(first.id, "2-0", "3-0")
                return
            assert last_event_id == "3-0"
            await _publish_finished_run(manager, cleanup_bridge, record)
            await cleanup_bridge.cleanup(run_id)
            async for entry in cleanup_bridge.subscribe(run_id, last_event_id=last_event_id):
                yield entry

    try:
        with anyio.fail_after(2):
            assert await wait_for_run_completion(RacingBridge(), record, _ConnectedRequest(), manager, apply_on_disconnect=False)
        assert record.status == RunStatus.success
    finally:
        await cleanup_bridge.cleanup(record.run_id)
        await manager.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
@pytest.mark.parametrize("tracked", [True, False])
async def test_cleanup_evidence_expires_and_cannot_mask_a_successor(cleanup_bridge, tracked):
    bridge = cleanup_bridge
    run_id = "cleanup-gap"
    if tracked:
        assert await bridge.start_producer_lease(run_id)
    await bridge.publish(run_id, "error", {"message": "startup failed"})
    await bridge.publish_end(run_id)
    await bridge.cleanup(run_id)
    assert await bridge.stream_retired(run_id)
    key = bridge._retired_key(run_id)
    client = bridge._redis
    if isinstance(client, _FakeRedis):
        assert (key, 120) in client.expirations
    else:
        assert 0 < await client.ttl(key) <= 120
    try:
        if tracked:
            assert await bridge.start_producer_lease(run_id)
            assert not await bridge.stream_retired(run_id)
        await bridge.publish(run_id, "messages", "new stream")
        assert not await bridge.stream_retired(run_id)
        assert not await client.exists(key)
    finally:
        await bridge.cleanup(run_id)
        await client.delete(key)


class _CleanupAfterExistsBridge:
    """Proxy that deletes the stream right after the Gateway's first existence check."""

    def __init__(self, bridge):
        self._bridge = bridge
        self.exists_calls = 0

    def __getattr__(self, name):
        return getattr(self._bridge, name)

    async def stream_exists(self, run_id):
        self.exists_calls += 1
        exists = await self._bridge.stream_exists(run_id)
        if self.exists_calls == 1:
            await self._bridge.cleanup(run_id)
        return exists


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
@pytest.mark.parametrize("method, endpoint", [("GET", "join"), ("GET", "stream"), ("POST", "stream")])
@pytest.mark.parametrize("with_cursor", [True, False])
async def test_cleanup_between_existence_check_and_first_read(cleanup_bridge, method, endpoint, with_cursor):
    bridge = cleanup_bridge
    manager = RunManager()
    record = await manager.create("cleanup-gap-thread")
    run_id = record.run_id
    path = f"/api/threads/{record.thread_id}/runs/{run_id}/{endpoint}"
    try:
        cursor = await _publish_finished_run(manager, bridge, record)

        racing = _CleanupAfterExistsBridge(bridge)
        async with _run_client(manager, racing) as client:
            with anyio.fail_after(2):
                response = await client.request(method, path, headers={"Last-Event-ID": cursor} if with_cursor else {})
        assert response.status_code == 200
        assert racing.exists_calls >= 2
        events = [line for line in response.text.splitlines() if line.startswith("event: ")]
        if with_cursor:
            assert events == ["event: gap"]
            data = next(line.removeprefix("data: ") for line in response.text.splitlines() if line.startswith("data: "))
            assert json.loads(data)["requested_event_id"] == cursor
        else:
            assert events == ["event: end"]
    finally:
        await bridge.cleanup(run_id)
        await manager.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
async def test_wait_completes_after_cleanup_between_existence_check_and_first_read(cleanup_bridge):
    from app.gateway.services import wait_for_run_completion

    manager = RunManager()
    record = await manager.create("cleanup-gap-thread")
    racing = _CleanupAfterExistsBridge(cleanup_bridge)
    try:
        await cleanup_bridge.publish(record.run_id, "messages", "last update")
        await manager.set_status(record.run_id, RunStatus.success)
        await cleanup_bridge.publish_end(record.run_id)

        with anyio.fail_after(2):
            assert await wait_for_run_completion(racing, record, _ConnectedRequest(), manager, apply_on_disconnect=False)
        assert racing.exists_calls >= 2
        assert not await cleanup_bridge.stream_exists(record.run_id)
    finally:
        await cleanup_bridge.cleanup(record.run_id)
        await manager.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
async def test_wait_rechecks_store_only_run_after_cleanup_before_first_read(cleanup_bridge, monkeypatch):
    from app.gateway.services import wait_for_run_completion
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    owner = RunManager(store=store, worker_id="owner")
    peer = RunManager(store=store, worker_id="peer")
    record = await owner.create_or_reject("cleanup-thread", idempotency_key="retry")
    subscribe = cleanup_bridge.subscribe

    async def finish_before_first_read(run_id, **kwargs):
        await owner.set_status(run_id, RunStatus.success)
        await cleanup_bridge.publish_end(run_id)
        await cleanup_bridge.cleanup(run_id)
        async for entry in subscribe(run_id, **kwargs):
            yield entry

    try:
        await owner.set_status(record.run_id, RunStatus.running)
        await cleanup_bridge.publish(record.run_id, "messages", "last update")
        retry = await peer.create_or_reject("cleanup-thread", idempotency_key="retry")
        assert retry.run_id == record.run_id and retry.store_only and retry.status == RunStatus.running
        monkeypatch.setattr(cleanup_bridge, "subscribe", finish_before_first_read)

        with anyio.fail_after(2):
            assert await wait_for_run_completion(cleanup_bridge, retry, _ConnectedRequest(), peer, apply_on_disconnect=False)
        assert record.status == RunStatus.success
        assert not await cleanup_bridge.stream_exists(record.run_id)
    finally:
        await cleanup_bridge.cleanup(record.run_id)
        await peer.shutdown()
        await owner.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("store_only", [False, True])
async def test_wait_completes_when_gap_has_no_retained_tail(store_only):
    from app.gateway.services import wait_for_run_completion
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore() if store_only else None
    manager = RunManager(store=store)
    if store_only:
        await store.put("cleanup-gap", thread_id="cleanup-thread", status="running")
        record = await manager.get("cleanup-gap")
    else:
        record = await manager.create("cleanup-thread")
        await manager.set_status(record.run_id, RunStatus.running)

    class DeletedStreamBridge:
        async def stream_exists(self, run_id):
            return False

        async def subscribe(self, run_id, *, last_event_id=None):
            await asyncio.sleep(0)
            if store_only:
                await store.update_status(run_id, "success")
            else:
                await manager.set_status(run_id, RunStatus.success)
            yield StreamGap("123-0", None, None)
            # A new subscription must not wait on the already-deleted stream.
            await asyncio.Event().wait()

    try:
        with anyio.fail_after(2):
            assert await wait_for_run_completion(DeletedStreamBridge(), record, _ConnectedRequest(), manager, apply_on_disconnect=False)
    finally:
        await manager.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("cleanup_bridge", BACKENDS, indirect=True)
@pytest.mark.parametrize("store_only", [False, True])
async def test_wait_survives_cleanup_with_real_bridge(cleanup_bridge, store_only):
    from app.gateway.services import wait_for_run_completion
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore() if store_only else None
    manager = RunManager(store=store)
    if store_only:
        await store.put("cleanup-gap", thread_id="cleanup-thread", status="running")
        record = await manager.get("cleanup-gap")
    else:
        record = await manager.create("cleanup-thread")
        await manager.set_status(record.run_id, RunStatus.running)
    bridge = cleanup_bridge
    run_id = record.run_id

    cleanups: list[str] = []

    async def cleanup_after_first_message():
        cleanups.append(run_id)
        if store_only:
            await store.update_status(run_id, "success")
        else:
            await manager.set_status(run_id, RunStatus.success)
        await bridge.cleanup(run_id)

    try:
        for index in range(70):
            await bridge.publish(run_id, "messages", {"index": index})
        await bridge.publish_end(run_id)
        with anyio.fail_after(2):
            assert await wait_for_run_completion(_AfterFirstEntryBridge(bridge, cleanup_after_first_message), record, _ConnectedRequest(), manager, apply_on_disconnect=False)
        assert cleanups == [run_id]
    finally:
        await bridge.cleanup(run_id)
        await manager.shutdown()


@pytest.mark.anyio
async def test_sse_terminalizes_retained_stream_after_producer_lease_expires():
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    await store.put("expired-producer", thread_id="cleanup-thread", status="success")
    manager = RunManager(store=store)
    record = await manager.get("expired-producer")
    bridge = _ProducerLeaseBridge()
    stream = sse_consumer(
        bridge,
        record,
        _ConnectedRequest(),
        manager,
        apply_on_disconnect=False,
    )
    try:
        with anyio.fail_after(0.5):
            frames = [frame async for frame in stream]
        assert frames[0] == ": heartbeat\n\n"
        assert frames[1].startswith("event: end\n")
        assert bridge.expired_producer_cleanup_calls == ["expired-producer"]
    finally:
        await stream.aclose()
        await manager.shutdown()


@pytest.mark.anyio
async def test_wait_terminalizes_retained_stream_after_producer_lease_expires():
    from app.gateway.services import wait_for_run_completion
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    await store.put("expired-producer", thread_id="cleanup-thread", status="success")
    manager = RunManager(store=store)
    record = await manager.get("expired-producer")
    bridge = _ProducerLeaseBridge()
    try:
        with anyio.fail_after(0.5):
            assert await wait_for_run_completion(
                bridge,
                record,
                _ConnectedRequest(),
                manager,
                apply_on_disconnect=False,
            )
        assert bridge.expired_producer_cleanup_calls == ["expired-producer"]
    finally:
        await manager.shutdown()


@pytest.mark.anyio
async def test_sse_does_not_terminalize_when_producer_reactivates_before_cleanup():
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    await store.put("reactivated-producer", thread_id="cleanup-thread", status="success")
    manager = RunManager(store=store)
    record = await manager.get("reactivated-producer")
    bridge = _ReactivatedProducerBridge()
    stream = sse_consumer(
        bridge,
        record,
        _ConnectedRequest(),
        manager,
        apply_on_disconnect=False,
    )
    try:
        with anyio.fail_after(0.5):
            assert await anext(stream) == ": heartbeat\n\n"
            assert await anext(stream) == ": heartbeat\n\n"
        assert bridge.expired_producer_cleanup_calls == ["reactivated-producer"]
    finally:
        await stream.aclose()
        await manager.shutdown()


@pytest.mark.anyio
async def test_sse_does_not_terminalize_when_producer_cleanup_fails():
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    await store.put("cleanup-failed", thread_id="cleanup-thread", status="success")
    manager = RunManager(store=store)
    record = await manager.get("cleanup-failed")
    bridge = _FailingProducerCleanupBridge()
    stream = sse_consumer(
        bridge,
        record,
        _ConnectedRequest(),
        manager,
        apply_on_disconnect=False,
    )
    try:
        with anyio.fail_after(0.5):
            assert await anext(stream) == ": heartbeat\n\n"
            assert await anext(stream) == ": heartbeat\n\n"
        assert bridge.expired_producer_cleanup_calls == ["cleanup-failed"]
    finally:
        await stream.aclose()
        await manager.shutdown()


@pytest.mark.anyio
async def test_sse_orphan_recovery_waits_for_active_stream_producer():
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    await store.put(
        "orphan-active-producer",
        thread_id="cleanup-thread",
        status="error",
        stop_reason=ORPHAN_RECOVERY_STOP_REASON,
    )
    manager = RunManager(store=store)
    record = await manager.get("orphan-active-producer")
    bridge = _ProducerLeaseBridge("active")
    stream = sse_consumer(
        bridge,
        record,
        _ConnectedRequest(),
        manager,
        apply_on_disconnect=False,
    )
    try:
        with anyio.fail_after(0.5):
            assert await anext(stream) == ": heartbeat\n\n"
    finally:
        await stream.aclose()
        await manager.shutdown()


@pytest.mark.anyio
async def test_sse_drains_tail_published_after_expired_heartbeat():
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    await store.put("expired-tail", thread_id="cleanup-thread", status="success")
    manager = RunManager(store=store)
    record = await manager.get("expired-tail")
    bridge = _TailAfterExpiredHeartbeatBridge()
    stream = sse_consumer(
        bridge,
        record,
        _ConnectedRequest(),
        manager,
        apply_on_disconnect=False,
    )
    try:
        with anyio.fail_after(0.5):
            frames = [frame async for frame in stream]
        assert frames[0] == ": heartbeat\n\n"
        assert frames[1].startswith("event: values\n")
        assert frames[2].startswith("event: end\n")
        assert bridge.tail_consumed.is_set()
    finally:
        await stream.aclose()
        await manager.shutdown()


@pytest.mark.anyio
async def test_wait_drains_tail_published_after_expired_heartbeat():
    from app.gateway.services import wait_for_run_completion
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    await store.put("expired-tail", thread_id="cleanup-thread", status="success")
    manager = RunManager(store=store)
    record = await manager.get("expired-tail")
    bridge = _TailAfterExpiredHeartbeatBridge()
    try:
        with anyio.fail_after(0.5):
            assert await wait_for_run_completion(
                bridge,
                record,
                _ConnectedRequest(),
                manager,
                apply_on_disconnect=False,
            )
        assert bridge.tail_consumed.is_set()
    finally:
        await manager.shutdown()


@pytest.mark.anyio
async def test_missing_stream_does_not_terminalize_an_active_producer():
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    await store.put("active-missing", thread_id="cleanup-thread", status="success")
    manager = RunManager(store=store)
    record = await manager.get("active-missing")
    stream = sse_consumer(
        _MissingActiveProducerBridge(),
        record,
        _ConnectedRequest(),
        manager,
        apply_on_disconnect=False,
    )
    try:
        with anyio.fail_after(0.5):
            assert await anext(stream) == ": heartbeat\n\n"
    finally:
        await stream.aclose()
        await manager.shutdown()


@pytest.mark.anyio
async def test_missing_stream_rechecks_after_expiry_and_drains_new_tail():
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    await store.put("missing-then-tail", thread_id="cleanup-thread", status="success")
    manager = RunManager(store=store)
    record = await manager.get("missing-then-tail")
    bridge = _MissingThenTailBridge()
    stream = sse_consumer(
        bridge,
        record,
        _ConnectedRequest(),
        manager,
        apply_on_disconnect=False,
    )
    try:
        with anyio.fail_after(0.5):
            frames = [frame async for frame in stream]
        assert bridge.exists_calls == 2
        assert frames[0].startswith("event: values\n")
        assert frames[1].startswith("event: end\n")
        assert bridge.tail_consumed.is_set()
    finally:
        await stream.aclose()
        await manager.shutdown()


@pytest.mark.anyio
async def test_wait_rechecks_missing_stream_after_expiry_and_drains_new_tail():
    from app.gateway.services import wait_for_run_completion
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    await store.put("missing-then-tail", thread_id="cleanup-thread", status="success")
    manager = RunManager(store=store)
    record = await manager.get("missing-then-tail")
    bridge = _MissingThenTailBridge()
    try:
        with anyio.fail_after(0.5):
            assert await wait_for_run_completion(
                bridge,
                record,
                _ConnectedRequest(),
                manager,
                apply_on_disconnect=False,
            )
        assert bridge.exists_calls == 2
        assert bridge.tail_consumed.is_set()
    finally:
        await manager.shutdown()


@pytest.mark.anyio
@pytest.mark.parametrize("producer_state", ["active", "untracked"])
async def test_sse_keeps_waiting_for_nonexpired_terminal_producer(producer_state):
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    await store.put("live-producer", thread_id="cleanup-thread", status="success")
    manager = RunManager(store=store)
    record = await manager.get("live-producer")
    stream = sse_consumer(
        _ProducerLeaseBridge(producer_state),
        record,
        _ConnectedRequest(),
        manager,
        apply_on_disconnect=False,
    )
    try:
        with anyio.fail_after(0.5):
            assert await anext(stream) == ": heartbeat\n\n"
    finally:
        await stream.aclose()
        await manager.shutdown()


@pytest.mark.anyio
async def test_sse_keeps_waiting_for_uncommitted_local_terminal_status():
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    store = MemoryRunStore()
    manager = RunManager(store=store)
    record = await manager.create_or_reject("cleanup-thread")
    await manager.try_start(record.run_id)
    await manager.set_status(record.run_id, RunStatus.success, persist=False)
    assert record.terminal_status_persisted is False
    stream = sse_consumer(
        _ProducerLeaseBridge(),
        record,
        _ConnectedRequest(),
        manager,
        apply_on_disconnect=False,
    )
    try:
        with anyio.fail_after(0.5):
            assert await anext(stream) == ": heartbeat\n\n"
    finally:
        await stream.aclose()
        await manager.shutdown(timeout=0)


@pytest.mark.anyio
@pytest.mark.parametrize("terminal_with_retained_tail", [False, True])
async def test_empty_gap_does_not_complete_running_or_retained_run(terminal_with_retained_tail):
    from app.gateway.services import wait_for_run_completion

    manager = RunManager()
    record = await manager.create("cleanup-control")
    await manager.set_status(record.run_id, RunStatus.success if terminal_with_retained_tail else RunStatus.running)
    resumed = asyncio.Event()
    allow_end = asyncio.Event()

    class GapThenEndBridge:
        subscriptions = 0

        async def stream_exists(self, run_id):
            # Initial probe must not skip the subscription.
            return True if self.subscriptions == 0 else terminal_with_retained_tail

        async def subscribe(self, run_id, *, last_event_id=None):
            self.subscriptions += 1
            if self.subscriptions == 1:
                yield StreamGap("123-0", None, None)
                return
            resumed.set()
            await allow_end.wait()
            yield END_SENTINEL

    task = asyncio.create_task(wait_for_run_completion(GapThenEndBridge(), record, _ConnectedRequest(), manager, apply_on_disconnect=False))
    try:
        with anyio.fail_after(2):
            await resumed.wait()
            assert not task.done()
            allow_end.set()
            assert await task
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await manager.shutdown()


@pytest.mark.asyncio
async def test_redis_bridge_rejects_new_work_after_close_with_borrowed_client():
    class BorrowedRedis:
        def __init__(self):
            self.calls = []

        async def xadd(self, *args, **kwargs):
            self.calls.append(("xadd", args, kwargs))
            return "1-0"

    client = BorrowedRedis()
    bridge = RedisStreamBridge(redis_url="redis://unused", client=client)
    await bridge.close()
    await bridge.close()

    with pytest.raises(RuntimeError, match="closed"):
        await bridge.publish("closed-redis-bridge", "late-event", {})
    with pytest.raises(RuntimeError, match="closed"):
        await bridge.publish_end("closed-redis-bridge")
    with pytest.raises(RuntimeError, match="closed"):
        await anext(bridge.subscribe("new-redis-run"))
    assert client.calls == []


@pytest.mark.asyncio
async def test_redis_bridge_rechecks_close_after_initial_cursor_lookup():
    class BorrowedRedis:
        def __init__(self):
            self.lookup_started = asyncio.Event()
            self.release_lookup = asyncio.Event()

        async def xrevrange(self, *args, **kwargs):
            self.lookup_started.set()
            await self.release_lookup.wait()
            return []

    client = BorrowedRedis()
    bridge = RedisStreamBridge(redis_url="redis://unused", client=client)
    subscription = bridge.subscribe("closing-redis-run", last_event_id="not-a-stream-id")
    pending = asyncio.create_task(anext(subscription))
    try:
        await asyncio.wait_for(client.lookup_started.wait(), timeout=1)
        await bridge.close()
    finally:
        client.release_lookup.set()

    with pytest.raises(RuntimeError, match="closing"):
        await asyncio.wait_for(pending, timeout=1)
