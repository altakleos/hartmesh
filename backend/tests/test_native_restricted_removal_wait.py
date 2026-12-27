"""In restricted mode only the stop that ends a container waits for Docker's own removal, and shortly."""

import asyncio
import json
import threading
import time
from copy import deepcopy
from types import SimpleNamespace

import pytest
from test_native_create_provider import fixture as fixture
from test_native_removal_wait import took
from test_native_resource_set import CID, EGRESS, INTERNAL, PROXY, SLOT
from test_native_restricted_teardown import Engine

from deerflow.community.aio_sandbox import aio_sandbox_provider as aio
from deerflow.community.aio_sandbox.aio_sandbox_provider import SandboxBeingDestroyedError
from deerflow.community.aio_sandbox.local_backend import _native_inspection
from deerflow.community.aio_sandbox.sandbox_info import SandboxInfo
from deerflow.sandbox.acquisition_stop import stoppable_acquisition
from deerflow.sandbox.lease import discard_sandbox_lease_manager

SECOND_SLOT = "b" * 32
SECOND = {CID: "7" * 64, PROXY: "6" * 64, INTERNAL: "3" * 64, EGRESS: "0" * 64}
STATE = "Native container of native is still present: removing"


class RestrictedDaemon(Engine):
    """`docker stop` returns while Docker still removes `slow`; everything else goes at once.

    With `neighbour`, somebody else has a healthy sandbox with its own relay and networks.
    """

    def __init__(self, fixture, *, seconds, slow=CID, neighbour=False):
        super().__init__(fixture)
        self.objects[("container", CID)]["HostConfig"]["AutoRemove"] = True
        self.slow, self.seconds, self.until, self.view = slow, seconds, None, None
        self.inspect_now, self.inspect = self.inspect, self.reported
        self.parked = [self.info]
        if neighbour:
            self.add_neighbour()
        for age, info in enumerate(self.parked):
            self.provider._warm_pool[info.sandbox_id] = (info, age)
            self.provider._warm_pool_identity[info.sandbox_id] = info.owner

    def add_neighbour(self):
        for (kind, _identity), entry in list(self.objects.items()):
            raw = json.dumps(entry)
            for old, new in (*SECOND.items(), (SLOT, SECOND_SLOT), ("foreign-prefix-native", "second"), ("retained-", "second-"), ('"native"', '"neighbour"'), ('"chat"', '"other"'), ('"alice"', '"bob"')):
                raw = raw.replace(old, new)
            second = json.loads(raw)
            self.objects[(kind, second["Id"])] = second
        self.allowed_containers.update((SECOND[CID], SECOND[PROXY]))
        self.allowed_networks.update((SECOND[INTERNAL], SECOND[EGRESS]))
        self.expected_sets[SECOND[CID]] = {SECOND[PROXY], SECOND[INTERNAL], SECOND[EGRESS]}
        actual = _native_inspection(self.objects[("container", SECOND[CID])], SECOND[CID], "daemon-A", slot_id=SECOND_SLOT)
        self.parked.append(SandboxInfo(actual.sandbox_id, "", container_id=actual.container_id, container_name=actual.container_name, owner=actual.owner, native_slots=actual.slots, chat_storage_enabled=True))

    def run(self, command, **kwargs):
        if command == ["docker", "stop", "-t", "1", self.slow] and self.until is None:
            self.view = deepcopy(self.objects[("container", self.slow)])
            self.view["State"].update(Running=False, Status="removing")
            for link in self.view["NetworkSettings"]["Networks"].values():
                link.update(NetworkID="", EndpointID="")
            self.until = time.monotonic() + self.seconds
        return super().run(command, **kwargs)

    def reported(self, command, **kwargs):
        if command[1] == "inspect" and self.until is not None and time.monotonic() < self.until and command[-1] in (self.slow, self.view["Name"][1:]):
            return SimpleNamespace(returncode=0, stdout=json.dumps([self.view]), stderr="")
        return self.inspect_now(command, **kwargs)

    def idle(self):
        """The idle pass, over a pool where everything has expired."""
        self.provider._reconcile_orphans = lambda: None
        self.provider._cleanup_idle_resources(0.001)

    def finish(self):
        self.until = 0.0

    def counted(self):
        with self.provider._lock:
            return sum(self.provider._counted_slots_locked()[1:])

    @property
    def stopped(self):
        return [command[-1] for command in self.calls if command[1] == "stop"]


@pytest.fixture
def daemon(fixture, monkeypatch):
    monkeypatch.setattr("os.fsync", lambda _fd: None)  # The times below are about waiting, not about this disk.
    made = []

    def make(**kwargs):
        made.append(RestrictedDaemon(fixture, **kwargs))
        return made[0]

    yield make
    for engine in made:
        discard_sandbox_lease_manager(engine.provider)


@pytest.fixture
def stuck(daemon):
    """Docker never finishes removing the first sandbox; the second one is healthy."""
    return daemon(seconds=600, neighbour=True)


def test_an_eviction_waits_shortly_once_and_its_retry_does_not(stuck):
    seconds, evicted = took(stuck.provider._evict_oldest_warm)
    assert evicted == "neighbour" and seconds < 3.0
    assert set(stuck.provider._warm_pool) == {"native"} and stuck.counted() == 1
    seconds, evicted = took(stuck.provider._evict_oldest_warm)
    assert evicted is None and seconds < 1.0, "It is known to be stuck"
    stuck.finish()
    seconds, evicted = took(stuck.provider._evict_oldest_warm)
    assert evicted == "native" and seconds < 1.0
    assert not stuck.objects and stuck.counted() == 0 and stuck.bridge.evidence.snapshot().teardowns == ()


@pytest.mark.parametrize("slow", [CID, PROXY])
def test_a_normal_removal_still_finishes_the_whole_set_in_one_pass(daemon, slow):
    engine = daemon(seconds=1.6, slow=slow)
    seconds, evicted = took(engine.provider._evict_oldest_warm)
    assert evicted == "native" and 1.6 <= seconds < 2.6
    assert not engine.objects and engine.counted() == 0
    assert engine.stopped == [CID, PROXY], "The relay goes only after its primary is gone"


def test_a_quick_removal_is_noticed_quickly(daemon):
    seconds, evicted = took(daemon(seconds=0.05).provider._evict_oldest_warm)
    assert evicted == "native" and seconds < 0.45, "Somebody waits for this slot"


def test_a_stuck_removal_says_its_state_right_after_the_stop_and_on_a_retry(stuck, caplog):
    stuck.provider._evict_oldest_warm()
    assert caplog.text.count(STATE) == 1
    assert ("container", PROXY) in stuck.objects and len(stuck.bridge.evidence.snapshot().teardowns) == 1
    caplog.clear()
    stuck.provider._evict_oldest_warm()
    assert caplog.text.count(STATE) == 1


def test_shutdown_does_not_wait_for_a_container_known_to_be_stuck(stuck):
    stuck.provider._destroy_warm_entry("native", stuck.info, reason="replica_enforcement", still_reapable=lambda: True)

    def stop():
        with pytest.raises(RuntimeError, match="Failed to destroy 1 sandbox"):
            stuck.provider.shutdown()

    assert took(stop)[0] < 1.0
    assert set(stuck.provider._warm_pool) == {"native"} and ("container", SECOND[PROXY]) not in stuck.objects
    assert stuck.provider._ownership.owner("native") is None, "A lease left behind refuses the next Gateway's recovery"


def test_shutdown_gives_its_own_stop_a_short_time(stuck):
    def stop():
        with pytest.raises(RuntimeError, match="Failed to destroy 1 sandbox"):
            stuck.provider.shutdown()

    assert took(stop)[0] < 3.0 and set(stuck.provider._warm_pool) == {"native"}


def test_shutdown_ends_the_wait_of_the_idle_checker_and_still_removes_the_others(stuck):
    provider = stuck.provider
    checker = provider._idle_checker_thread = threading.Thread(target=stuck.idle, daemon=True)
    checker.start()
    while not stuck.stopped:
        time.sleep(0.01)
    time.sleep(0.1)
    assert checker.is_alive()

    def stop():
        with pytest.raises(RuntimeError, match="Failed to destroy 1 sandbox"):
            provider.shutdown()

    assert took(stop)[0] < 1.0
    assert set(provider._warm_pool) == {"native"} and ("container", SECOND[CID]) not in stuck.objects


def test_the_idle_pass_waits_once_and_its_retry_does_not(stuck):
    seconds, _ = took(stuck.idle)
    assert 1.5 <= seconds < 3.0 and set(stuck.provider._warm_pool) == {"native"}
    assert took(stuck.idle)[0] < 1.0 and stuck.counted() == 1
    stuck.finish()
    stuck.idle()
    assert not stuck.provider._warm_pool and not stuck.objects


def test_opening_the_chat_again_does_not_wait(stuck):
    stuck.provider._evict_oldest_warm()

    def reopen():
        with pytest.raises(SandboxBeingDestroyedError):
            stuck.provider._reclaim_warm_pool_sandbox("chat", "native", user_id="alice")

    assert took(reopen)[0] < 1.0
    stuck.finish()
    assert stuck.provider._reclaim_warm_pool_sandbox("chat", "native", user_id="alice") is None
    assert "native" not in stuck.provider._warm_pool


def test_the_inventory_of_a_slot_does_not_wait_for_a_stuck_container(stuck):
    from deerflow.spaces.docker import StorageHostUnqualified

    stuck.provider._evict_oldest_warm()
    stuck.objects[("container", CID)] = stuck.view

    def look():
        with pytest.raises(StorageHostUnqualified):
            stuck.local._slot_containers(SLOT)

    assert took(look)[0] < 1.0


def test_the_census_of_a_start_still_waits_out_a_removal(daemon):
    """Nobody is admitted before it is complete, and only the next maintenance pass repeats a refused one."""
    engine = daemon(seconds=600)
    engine.provider._evict_oldest_warm()
    engine.objects[("container", CID)] = engine.view
    engine.finish()
    gone = threading.Timer(0.5, lambda: engine.objects.pop(("container", CID)))
    gone.start()
    try:
        (actual,) = engine.local._bootstrap_primary_inventory(known_slots=(SLOT,))
    finally:
        gone.join()
    assert actual.container_id == CID and len(actual.resources) == 3


class Person:
    """Somebody who opens a new chat while every place is taken, in a thread, on an event loop, or for an environment the host owns."""

    def __init__(self, provider, variant, *, chat="new"):
        self.provider, self.chat, self.stop, self.external = provider, chat, None, variant == "external"
        self.seconds = self.answer = None
        self.waiting = threading.Event()
        self.thread = threading.Thread(target=self.in_a_thread if variant == "thread" else self.on_a_loop, daemon=True)
        self.thread.start()
        assert self.waiting.wait(5)

    def in_a_thread(self):
        stopped = threading.Event()

        def stop():
            stopped.set()
            self.provider._wake_stopped_acquisition()

        self.stop = stop
        aio._ACQUISITION_CANCELLED.set(stopped)
        self.waiting.set()
        self.seconds, self.answer = took(lambda: self.told(lambda: self.provider._admit_create(self.chat, allow_eviction=True)))

    def on_a_loop(self):
        async def ask():
            with stoppable_acquisition() as stop:
                loop = asyncio.get_running_loop()
                self.stop = lambda: loop.call_soon_threadsafe(stop)
                self.waiting.set()
                if self.external:
                    await self.provider.admit_external_async(self.chat, lambda: self.provider._starting.add(self.chat), wait=True)
                else:
                    await self.provider._admit_create_async(self.chat)

        self.seconds, self.answer = took(lambda: self.told(lambda: asyncio.run(ask())))

    def told(self, ask):
        try:
            ask()
        except (Exception, asyncio.CancelledError) as error:
            return type(error).__name__
        return "place"

    def wait(self):
        self.thread.join(20)
        assert not self.thread.is_alive()
        return self


STOPPED = {"_AcquisitionCancelledError", "CancelledError"}
every_variant = pytest.mark.parametrize("variant", ["thread", "loop", "external"])


@pytest.fixture
def full(daemon):
    def make(*, budget=5, places=1, **kwargs):
        engine = daemon(**kwargs)
        engine.provider._config.update(replicas=places, capacity_wait_timeout=budget)
        return engine

    return make


def until(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


@every_variant
def test_a_new_chat_gets_its_place_as_soon_as_a_slow_removal_ends(full, variant):
    engine = full(seconds=4)
    person = Person(engine.provider, variant).wait()
    assert person.answer == "place" and 4 <= person.seconds < 4.8
    assert not engine.objects and engine.counted() == 1


@every_variant
def test_a_new_chat_gets_the_place_of_a_removal_the_idle_pass_gave_up(full, variant):
    engine = full(seconds=4)
    idle = threading.Thread(target=engine.idle, daemon=True)
    idle.start()
    until(lambda: engine.stopped)
    person = Person(engine.provider, variant).wait()
    idle.join()
    assert person.answer == "place" and 3.5 <= person.seconds < 4.8
    assert engine.stopped == [CID, PROXY], "Nothing is stopped twice"


@every_variant
@pytest.mark.parametrize("budget", [0, 1])
def test_a_short_budget_keeps_the_short_wait(full, variant, budget):
    engine = full(seconds=1.3, budget=budget)
    person = Person(engine.provider, variant).wait()
    assert person.answer == "place" and person.seconds < 2.2
    assert not engine.objects, "Giving up at once would strand the relay and the networks"


@every_variant
def test_a_new_chat_is_refused_at_the_end_of_its_budget(full, variant):
    engine = full(seconds=600, budget=3)
    person = Person(engine.provider, variant).wait()
    assert person.answer == "SandboxCapacityExceededError" and 3 <= person.seconds < 4
    assert engine.stopped == [CID] and engine.counted() == 1


@every_variant
@pytest.mark.parametrize("known", [False, True])
def test_stop_ends_the_wait_and_stops_nobody_else(full, variant, known):
    engine = full(seconds=600, places=2, neighbour=not known)
    if known:
        engine.provider._config["replicas"] = 1
        engine.provider._evict_oldest_warm()
    person = Person(engine.provider, variant)
    until(lambda: CID in engine.stopped)
    time.sleep(0.5)
    started = time.monotonic()
    person.stop()
    person.wait()
    assert person.answer in STOPPED and time.monotonic() - started < 0.5
    assert SECOND[CID] not in engine.stopped and engine.counted() == (1 if known else 2)


@every_variant
def test_somebody_else_gets_another_place_meanwhile(full, variant):
    engine = full(seconds=600, places=2, neighbour=True, budget=4)
    first = Person(engine.provider, variant)
    until(lambda: engine.stopped)
    second = Person(engine.provider, variant, chat="second").wait()
    assert second.answer == "place" and second.seconds < 1.0
    assert first.wait().answer == "SandboxCapacityExceededError"


@every_variant
def test_a_place_that_comes_free_elsewhere_ends_the_wait_for_a_known_removal(full, variant):
    engine = full(seconds=600)
    engine.provider._evict_oldest_warm()
    person = Person(engine.provider, variant)
    time.sleep(0.5)
    with engine.provider._lock:
        engine.provider._config["replicas"] = 2
        engine.provider._wake_capacity_waiters_locked()
    assert person.wait().answer == "place" and person.seconds < 1.5
