"""In restricted mode only the stop that ends a container waits for Docker's own removal, and shortly."""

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

from deerflow.community.aio_sandbox.aio_sandbox_provider import SandboxBeingDestroyedError
from deerflow.community.aio_sandbox.local_backend import _native_inspection
from deerflow.community.aio_sandbox.sandbox_info import SandboxInfo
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
