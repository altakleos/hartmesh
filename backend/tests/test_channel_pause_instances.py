"""A pause across instances, slow databases and slow connections.

The stored switch is the only authority. Two services share one database, as
two Gateway instances do; their transports are fakes and supervision rounds
are driven by hand.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_channel_service_leader_lease import _lease, _round, _running, _service

from app.channels.base import Channel, ChannelUnavailable
from app.channels.message_bus import OutboundMessage
from app.channels.service import ChannelService
from app.channels.store import JsonChannelStore
from deerflow import reflection
from deerflow.persistence.base import Base
from deerflow.persistence.channel_connections.model import ChannelOAuthStateRow
from deerflow.persistence.channel_leases import ChannelLeaseRow
from deerflow.persistence.channel_runtime_configs import ChannelRuntimeConfigRow, switches
from deerflow.persistence.channel_runtime_configs.switches import ChannelSwitchRow, set_switch
from deerflow.persistence.engine import SQLITE_CONNECT_ARGS

pytestmark = pytest.mark.asyncio

KEYS = {"enabled": True, "bot_token": "first", "app_token": "first"}


class Transport(Channel):
    started: list[Transport] = []

    def __init__(self, *, bus, config):
        super().__init__("slack", bus, config)
        self.answers: list[str] = []

    async def start(self):
        self._running = True
        self.bus.subscribe_outbound(self._on_outbound)
        Transport.started.append(self)

    async def stop(self):
        self.bus.unsubscribe_outbound(self._on_outbound)
        self._running = False

    async def send(self, msg):
        self.answers.append(msg.text)


@pytest.fixture(autouse=True)
def transports(monkeypatch):
    Transport.started = []
    monkeypatch.setattr(reflection, "resolve_class", lambda *args, **kwargs: Transport)
    monkeypatch.setattr("app.channels.slack.check_sign_in", AsyncMock(return_value=("bot", None, "wss://example.invalid")))


@pytest_asyncio.fixture
async def engine(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/apps.db", connect_args=SQLITE_CONNECT_ARGS)
    async with engine.begin() as db:
        await db.run_sync(Base.metadata.create_all, tables=[model.__table__ for model in (ChannelLeaseRow, ChannelRuntimeConfigRow, ChannelSwitchRow, ChannelOAuthStateRow)])
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def sessions(engine):
    return async_sessionmaker(engine, expire_on_commit=False)


def _managed(service, sessions):
    service.catalog_apps = frozenset({"slack"})
    service._connection_repo = SimpleNamespace(session_factory=sessions)
    return service


def _instance(engine, sessions, tmp_path, owner):
    return _managed(_service(engine, owner, tmp_path, channels={"slack": KEYS}), sessions)


def _single(sessions, tmp_path):
    service = _managed(ChannelService({"slack": dict(KEYS)}, store=JsonChannelStore(tmp_path / "store.json")), sessions)
    service.manager.start = service.manager.stop = AsyncMock()
    return service


async def _switch(sessions, enabled):
    return await set_switch(sessions, "slack", enabled, "admin", configured=True)


async def _until(condition):
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.01)


async def test_an_instance_that_has_not_seen_the_pause_does_not_reconnect_the_app(engine, sessions, tmp_path):
    a, b = (_instance(engine, sessions, tmp_path, owner) for owner in "AB")
    await a.start()
    await _until(lambda: _running(a))
    await b.start()
    await _round(b)
    try:
        await _switch(sessions, False)
        await a.refresh_switch("slack")
        assert not _running(a)
        for _ in range(2):
            await _round(b)  # the freed lease is there to take, before B's own look at the switches
            assert not b._channels
        assert len(Transport.started) == 1
        assert (await _lease(engine, "slack")).lease_expires_at == 0.0
        assert await b._claim_transport("slack") is False

        await _switch(sessions, True)
        await b.refresh_switch("slack")
        await _round(b)
        assert _running(b) == {"slack"}
    finally:
        await a.stop()
        await b.stop()


async def test_keys_saved_on_an_instance_that_has_not_seen_the_pause_leave_the_app_off(engine, sessions, tmp_path):
    service = _instance(engine, sessions, tmp_path, "A")
    await service.start()
    await _until(lambda: _running(service))
    persist = AsyncMock()
    try:
        await _switch(sessions, False)
        assert await service.configure_channel("slack", dict(KEYS, app_token="second"), persist=persist)
        persist.assert_awaited_once()
        assert service._config["slack"]["app_token"] == "second"
        assert not service._channels and len(Transport.started) == 1
    finally:
        await service.stop()


async def test_keys_are_refused_as_unavailable_while_the_switch_cannot_be_read(sessions, tmp_path, monkeypatch):
    service = _single(sessions, tmp_path)
    persist = AsyncMock()
    monkeypatch.setattr(switches, "current", AsyncMock(side_effect=ConnectionError("no database")))
    with pytest.raises(ChannelUnavailable):
        await service.configure_channel("slack", dict(KEYS, app_token="second"), persist=persist)
    persist.assert_not_awaited()
    assert service._config["slack"] == KEYS


@pytest.mark.parametrize("paused", [False, True])
@pytest.mark.parametrize("arbitrated", [False, True])
async def test_startup_goes_on_without_the_switches_and_starts_nothing_until_they_are_read(engine, sessions, tmp_path, monkeypatch, arbitrated, paused):
    if paused:
        await _switch(sessions, False)
    read, broken, asked = switches.current, True, 0

    async def current(factory):
        nonlocal asked
        asked += 1
        if broken:
            raise ConnectionError("no database")
        return await read(factory)

    monkeypatch.setattr(switches, "current", current)
    service = _instance(engine, sessions, tmp_path, "A") if arbitrated else _single(sessions, tmp_path)
    await service.start()
    try:
        assert service._running
        await _until(lambda: asked >= 2)  # startup, then the start of the app itself
        if arbitrated:
            await asyncio.gather(*service._lease_actions.values())
        assert not service._channels
        broken = False
        if arbitrated:
            service._lease_start_backoff.clear()
            await _round(service)
        if paused:
            await _until(lambda: service._paused("slack"))
            assert not service._channels and not Transport.started
        else:
            await _until(lambda: _running(service))
    finally:
        await service.stop()


async def test_a_stalled_read_of_the_switches_does_not_hold_up_the_administrator(sessions, tmp_path, monkeypatch):
    service = _single(sessions, tmp_path)
    monkeypatch.setattr("app.channels.service._SWITCH_READ_TIMEOUT_SECONDS", 0.05)
    await service.start()
    await _until(lambda: _running(service))
    read, stalled = switches.current, asyncio.Event()

    async def hang(factory):
        stalled.set()
        await asyncio.Event().wait()

    try:
        monkeypatch.setattr(switches, "current", hang)
        poll = asyncio.create_task(service.refresh_switch(wait=False))
        await asyncio.wait_for(stalled.wait(), 5)
        monkeypatch.setattr(switches, "current", read)
        await _switch(sessions, False)
        await asyncio.wait_for(service.refresh_switch("slack"), 5)
        assert not _running(service)
        with pytest.raises(TimeoutError):
            await poll
    finally:
        await service.stop()


async def test_a_connection_that_does_not_close_does_not_hold_up_the_administrator(sessions, tmp_path, monkeypatch):
    service = _single(sessions, tmp_path)
    monkeypatch.setattr("app.channels.service._SWITCH_WAIT_SECONDS", 0.05)
    await service.start()
    await _until(lambda: _running(service))
    transport, closing = service._channels["slack"], asyncio.Event()
    stop = transport.stop

    async def slow():
        await closing.wait()
        await stop()

    transport.stop = slow
    try:
        await _switch(sessions, False)
        await asyncio.wait_for(service.refresh_switch("slack"), 5)
        assert service._paused("slack")
        assert not transport.accepts_message(None)
        assert service._channels["slack"] is transport  # still owned while it closes
        closing.set()
        await _until(lambda: not service._channels)
    finally:
        closing.set()
        await service.stop()


async def test_a_pause_and_resume_between_two_reads_keeps_what_was_written_after_it(sessions, tmp_path):
    service = _single(sessions, tmp_path)
    service.manager._get_bound_identity_rejection = AsyncMock(return_value=None)
    service.manager._handle_chat = AsyncMock()
    await service.start()
    await _until(lambda: _running(service))
    transport = service._channels["slack"]

    def written(at=None):
        return transport._make_inbound("D1", "U1", "Question", sent=at)

    def answer(inbound, text):
        return OutboundMessage("slack", "D1", "thread", text, metadata=inbound.metadata)

    try:
        before = written()
        off = await _switch(sessions, False)
        await _switch(sessions, True)
        during, after = written(off.changed_at), written()
        await service.refresh_switch("slack")

        # The connection the answer depends on stays, and only times decide.
        assert service._channels["slack"] is transport and _running(service) == {"slack"}
        for inbound, text in ((before, "before"), (during, "during"), (after, "after")):
            await service.manager._dispatch_message(inbound)
            await service.bus.publish_outbound(answer(inbound, text))
        assert transport.answers == ["after"]
        assert [call.args[0] for call in service.manager._handle_chat.await_args_list] == [after]
        assert not transport.accepts_message(off.changed_at)
        assert transport.accepts_message(datetime.now(UTC))
    finally:
        await service.stop()


@pytest.mark.parametrize("arbitrated", [False, True])
async def test_the_other_instance_follows_the_switch_by_itself(engine, sessions, tmp_path, monkeypatch, arbitrated):
    """Nobody calls ``refresh_switch`` here: each instance looks again on its own, at least every 15 seconds."""
    sleep, asked = asyncio.sleep, []

    async def shortened(delay, *args):
        if asyncio.current_task().get_name() != "channel-switches":
            return await sleep(delay, *args)
        asked.append(delay)
        await sleep(0.02)

    monkeypatch.setattr(asyncio, "sleep", shortened)
    if arbitrated:
        services = [_instance(engine, sessions, tmp_path, owner) for owner in "AB"]
    else:
        services = [_single(sessions, tmp_path) for _ in range(2)]
    try:
        for service in services:
            await service.start()
        running = [service for service in services if not arbitrated or service is services[0]]
        await _until(lambda: all(_running(service) for service in running))
        await _switch(sessions, False)
        await _until(lambda: all(not service._channels and service._paused("slack") for service in services))
        renew = services[0]._leadership.renew_interval if arbitrated else 15
        assert set(asked) == {min(renew, 15)}
    finally:
        # Bounded and silent: after a failure above, that error is the one to see.
        if work := [task for service in services for task in (*service._switch_actions.values(), *service._lease_actions.values())]:
            await asyncio.wait(work, timeout=5)
        for service in services:
            await service.stop()


async def _unwinding(release, cancels, work=None):
    """Work whose clean-up takes until ``release`` and notes each cancellation that reaches it."""
    try:
        await (work or asyncio.Event().wait())
    except asyncio.CancelledError:
        cancels.append(1)
        while not release.is_set():
            try:
                await release.wait()
            except asyncio.CancelledError:
                cancels.append(1)
        raise


async def _turns():
    for _ in range(10):
        await asyncio.sleep(0)


@pytest.mark.parametrize("first", ["the switch", "a preempting action", "an expired time limit"])
@pytest.mark.parametrize("deadline", [False, True])
async def test_stopping_waits_for_work_that_is_already_being_cancelled(sessions, tmp_path, first, deadline):
    """A second cancellation can cut a clean-up off, and SQLite then never finishes closing."""
    service = _single(sessions, tmp_path)
    release, cancels = asyncio.Event(), []
    if first == "an expired time limit":

        async def limited():
            async with asyncio.timeout(0):
                await _unwinding(release, cancels)

        service._switch_task = work = asyncio.create_task(limited())
    else:
        service._schedule_lease_action("slack", lambda: _unwinding(release, cancels), preempt=False)
        work = service._lease_actions["slack"]
        await _turns()
        if first == "the switch":
            service._switch_actions["slack"] = asyncio.create_task(service._interrupt_app("slack"))
        else:
            service._schedule_lease_action("slack", AsyncMock(), preempt=True)
    try:
        await _turns()
        assert cancels == [1]
        stopping = asyncio.create_task(asyncio.wait_for(service._stop_supervisor(), 0.05 if deadline else None))
        if deadline:
            await asyncio.wait({stopping}, timeout=5)
            assert stopping.done() and isinstance(stopping.exception(), TimeoutError)
        else:
            await _turns()
            assert not stopping.done()
        assert cancels == [1] and not work.done()
    finally:
        release.set()
    await asyncio.wait({work, stopping}, timeout=5)
    assert work.done() and stopping.done()


async def test_work_that_goes_on_after_an_expired_time_limit_is_still_stopped(sessions, tmp_path):
    service = _single(sessions, tmp_path)
    release, cancels = asyncio.Event(), []

    async def goes_on():
        try:
            async with asyncio.timeout(0):
                await _unwinding(release, cancels)
        except TimeoutError:
            pass
        await asyncio.Event().wait()

    service._switch_task = work = asyncio.create_task(goes_on())
    try:
        await _turns()
        stopping = asyncio.create_task(service._stop_supervisor())
        await _turns()
        assert cancels == [1]
    finally:
        release.set()
    await asyncio.wait({stopping}, timeout=5)
    assert stopping.done() and work.cancelled() and cancels == [1]


async def test_stopping_cancels_a_timed_out_lease_call_only_once(engine, sessions, tmp_path):
    service = _instance(engine, sessions, tmp_path, "A")
    release, cancels = asyncio.Event(), []
    service._config = {}
    service._leadership.operation_timeout = 0.01
    service._leadership._repo.list_all = lambda: _unwinding(release, cancels)
    service._supervisor_task = work = asyncio.create_task(service._supervise_once())
    stopping = None
    try:
        await _until(lambda: cancels)
        stopping = asyncio.create_task(service._stop_supervisor())
        await _turns()
        assert cancels == [1] and not work.done() and not stopping.done()
    finally:
        release.set()
    await asyncio.wait({work, stopping}, timeout=5)
    assert work.cancelled() and stopping.done() and cancels == [1]


@pytest.mark.parametrize("then", ["a second preemption", "a stop"])
async def test_a_replacement_cancelled_before_it_began_still_waits_for_the_work_it_replaced(sessions, tmp_path, then):
    service = _single(sessions, tmp_path)
    release, cancels, skipped, last = asyncio.Event(), [], AsyncMock(), AsyncMock()
    service._schedule_lease_action("slack", lambda: _unwinding(release, cancels), preempt=False)
    old = service._lease_actions["slack"]
    await _turns()
    try:
        # No loop turn between the replacement and what cancels it.
        service._schedule_lease_action("slack", skipped, preempt=True)
        if then == "a stop":
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(service._stop_supervisor(), 0.3)
        else:
            service._schedule_lease_action("slack", last, preempt=True)
            await asyncio.sleep(0.3)
        last.assert_not_awaited()
        assert cancels == [1] and not old.done()
    finally:
        release.set()
    await _until(lambda: old.done() and not service._lease_actions)
    skipped.assert_not_awaited()
    assert last.await_count == (then != "a stop")


async def test_losing_the_lease_of_an_app_being_switched_off_does_not_cancel_its_work_again(sessions, tmp_path):
    service = _single(sessions, tmp_path)
    release, cancels, stop_transport = asyncio.Event(), [], AsyncMock()
    service._schedule_lease_action("slack", lambda: _unwinding(release, cancels), preempt=False)
    await _turns()
    switched_off = asyncio.create_task(service._interrupt_app("slack"))
    try:
        await _turns()
        assert cancels == [1]
        service._schedule_lease_action("slack", stop_transport, preempt=True)
        lost = service._lease_actions["slack"]
        await _turns()
        assert cancels == [1]
        stop_transport.assert_not_awaited()
    finally:
        release.set()
    await asyncio.wait({switched_off, lost}, timeout=5)
    assert switched_off.done() and lost.done()
    stop_transport.assert_awaited_once()


async def test_a_scheduled_message_for_a_switched_off_app_is_not_sent(sessions, tmp_path):
    from app.scheduler.notification_delivery import NotificationDeliveryWorker

    # An app that sends unasked messages: for others the worker ends the row before it asks about the switch.
    service = _single(sessions, tmp_path)
    service.catalog_apps = frozenset({"feishu"})
    repo, channel = AsyncMock(), Mock(is_running=True, send_notification_for_owner=AsyncMock())
    repo.is_active_claim.return_value = True
    worker = NotificationDeliveryWorker(delivery_repo=repo, resolve_channel=lambda _: channel, delivery_allowed=service.delivery_allowed)
    queued = datetime.now(UTC)

    async def deliver(created):
        repo.reset_mock()
        channel.reset_mock()
        await worker._deliver({"provider": "feishu", "id": "queued", "claim_token": "claim", "created_at": created, "payload": {}})
        return channel.send_notification_for_owner.await_count

    async def switch(enabled):
        return await set_switch(sessions, "feishu", enabled, "admin", configured=True)

    assert await service.delivery_allowed("feishu", queued), "no stored switch: the app is on"
    assert await deliver(queued) == 1
    await switch(False)
    assert await deliver(queued) == 0
    assert repo.mark_failed.await_args.kwargs["terminal"] is True
    state = await switch(True)
    assert await deliver(queued) == 0, "what waited through the pause is not sent afterwards"
    assert await service.delivery_allowed("feishu", state.changed_at)
    assert await service.delivery_allowed("feishu", state.changed_at.replace(tzinfo=None)), "the outbox reads times without a zone from SQLite"
    assert not await service.delivery_allowed("feishu", None)
    assert await service.delivery_allowed("github", None), "apps without a switch are untouched"
