"""How long a cleanup in restricted mode waits for Docker's own removal, by who waits for it, and who finishes the rest."""

import ast
import asyncio
import json
import threading
import time
from copy import deepcopy
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_native_create_provider import fixture as fixture
from test_native_removal_wait import took
from test_native_resource_set import CID, EGRESS, INTERNAL, PROXY, SLOT
from test_native_restricted_teardown import Engine

from deerflow.community.aio_sandbox import aio_sandbox_provider as aio
from deerflow.community.aio_sandbox import local_backend, native_removal_wait, native_teardown_execution
from deerflow.community.aio_sandbox.aio_sandbox_provider import SandboxBeingDestroyedError
from deerflow.community.aio_sandbox.local_backend import _native_inspection
from deerflow.community.aio_sandbox.native_removal_wait import Background, CapacityWait, removal_rule
from deerflow.community.aio_sandbox.native_teardown_execution import TeardownFinisher
from deerflow.community.aio_sandbox.sandbox_info import SandboxInfo
from deerflow.sandbox.acquisition_stop import stoppable_acquisition
from deerflow.sandbox.lease import discard_sandbox_lease_manager
from deerflow.spaces.docker import StorageHostUnqualified

SECOND_SLOT = "b" * 32
SECOND = {CID: "7" * 64, PROXY: "6" * 64, INTERNAL: "3" * 64, EGRESS: "0" * 64}
SHORT_WAIT = 0.4  # Two seconds in a Gateway; what counts here is which wait a cleanup gets.
STATE = "Native container of native is still present: removing"
LOOK_SECONDS = TeardownFinisher.LOOK_SECONDS  # As shipped: the fixtures below change it.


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
        if command[:4] == ["docker", "stop", "-t", "0"] and self.slow in command and self.until is None:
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

    def evict(self):
        """An eviction for somebody who does not wait for a place."""
        with removal_rule(CapacityWait(time.monotonic())):
            return self.provider._evict_oldest_warm()

    def finish(self):
        self.until = 0.0

    def other_chat_refused(self):
        """Whether the same person's other chat may use its sandbox now."""
        other = SandboxInfo("elsewhere", "", container_id="9" * 64, container_name="foreign-prefix-elsewhere", owner=(self.info.owner[0], "elsewhere"), native_slots=(SLOT,), chat_storage_enabled=True)
        try:
            self.bridge.assert_candidate_current(other)
        except StorageHostUnqualified:
            return True
        return False

    def counted(self):
        with self.provider._lock:
            return sum(self.provider._counted_slots_locked()[1:])

    @property
    def stopped(self):
        return [identity for command in self.calls if command[1] == "stop" for identity in command[4:]]


@pytest.fixture
def daemon(fixture, monkeypatch):
    monkeypatch.setattr("os.fsync", lambda _fd: None)  # The times below are about waiting, not about this disk.
    monkeypatch.setattr(local_backend, "_OPEN_REMOVAL_SECONDS", SHORT_WAIT)
    monkeypatch.setattr(TeardownFinisher, "LOOK_SECONDS", 600)  # Tests of a retry make it themselves; `finishing` turns this on.
    made = []

    def make(**kwargs):
        made.append(RestrictedDaemon(fixture, **kwargs))
        return made[0]

    yield make
    for engine in made:
        engine.provider._stop_teardown_finisher()
        discard_sandbox_lease_manager(engine.provider)


@pytest.fixture
def finishing(daemon, monkeypatch):
    """What a cleanup gives up is finished in the background, as in a Gateway."""
    monkeypatch.setattr(TeardownFinisher, "LOOK_SECONDS", 0.3)
    return daemon


@pytest.fixture
def stuck(daemon):
    """Docker never finishes removing the first sandbox; the second one is healthy."""
    return daemon(seconds=600, neighbour=True)


def test_an_eviction_waits_shortly_once_and_its_retry_does_not(stuck):
    seconds, evicted = took(stuck.evict)
    assert evicted == "neighbour" and seconds < 1.6
    assert set(stuck.provider._warm_pool) == {"native"} and stuck.counted() == 1
    seconds, evicted = took(stuck.evict)
    assert evicted is None and seconds < 1.0, "It is known to be stuck"
    stuck.finish()
    seconds, evicted = took(stuck.evict)
    assert evicted == "native" and seconds < 1.0
    assert not stuck.objects and stuck.counted() == 0 and stuck.bridge.evidence.snapshot().teardowns == ()


@pytest.mark.parametrize("slow", [CID, PROXY])
def test_a_normal_removal_still_finishes_the_whole_set_in_one_pass(daemon, slow):
    engine = daemon(seconds=0.25, slow=slow)
    seconds, evicted = took(engine.evict)
    assert evicted == "native" and 0.25 <= seconds < 1.4
    assert not engine.objects and engine.counted() == 0
    assert [command[4:] for command in engine.calls if command[1] == "stop"] == [[CID, PROXY]], "One command ends both"


def test_a_quick_removal_is_noticed_quickly(daemon):
    seconds, evicted = took(daemon(seconds=0.05).evict)
    assert evicted == "native" and seconds < 0.45, "Somebody waits for this slot"


def test_a_stuck_removal_says_its_state_right_after_the_stop_and_on_a_retry(stuck, caplog):
    stuck.evict()
    assert caplog.text.count(STATE) == 1
    assert {("network", INTERNAL), ("network", EGRESS)} <= set(stuck.objects) and len(stuck.bridge.evidence.snapshot().teardowns) == 1
    caplog.clear()
    stuck.evict()
    assert caplog.text.count(STATE) == 1


def test_shutdown_does_not_wait_for_a_container_known_to_be_stuck(stuck):
    stuck.idle()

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

    assert took(stop)[0] < 1.6 and set(stuck.provider._warm_pool) == {"native"}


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
    assert SHORT_WAIT <= seconds < 1.6 and set(stuck.provider._warm_pool) == {"native"}
    assert took(stuck.idle)[0] < 1.0 and stuck.counted() == 1
    stuck.finish()
    stuck.idle()
    assert not stuck.provider._warm_pool and not stuck.objects


def test_opening_the_chat_again_does_not_wait(stuck):
    stuck.evict()

    def reopen():
        with pytest.raises(SandboxBeingDestroyedError):
            stuck.provider._reclaim_warm_pool_sandbox("chat", "native", user_id="alice")

    assert took(reopen)[0] < 1.0
    stuck.finish()
    assert stuck.provider._reclaim_warm_pool_sandbox("chat", "native", user_id="alice") is None
    assert "native" not in stuck.provider._warm_pool


def test_the_inventory_of_a_slot_does_not_wait_for_a_stuck_container(stuck):
    stuck.evict()
    stuck.objects[("container", CID)] = stuck.view

    def look():
        with pytest.raises(StorageHostUnqualified), removal_rule(Background()):
            stuck.local._slot_containers(SLOT)

    assert took(look)[0] < 1.0


def test_the_census_of_a_start_still_waits_out_a_removal(daemon):
    """Nobody is admitted before it is complete, and only the next maintenance pass repeats a refused one."""
    engine = daemon(seconds=600)
    engine.evict()
    engine.objects[("container", CID)] = engine.view
    engine.finish()
    gone = threading.Timer(0.3, lambda: engine.objects.pop(("container", CID)))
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
                self.cancel = partial(loop.call_soon_threadsafe, asyncio.current_task().cancel)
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


def until(condition, seconds=5):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


@every_variant
def test_a_new_chat_gets_its_place_as_soon_as_a_slow_removal_ends(full, variant):
    engine = full(seconds=0.8)
    person = Person(engine.provider, variant).wait()
    assert person.answer == "place" and 0.8 <= person.seconds < 1.8
    assert not engine.objects and engine.counted() == 1


@every_variant
def test_a_new_chat_gets_the_place_of_a_removal_the_idle_pass_gave_up(full, variant):
    engine = full(seconds=0.9)
    idle = threading.Thread(target=engine.idle, daemon=True)
    idle.start()
    until(lambda: engine.stopped)
    person = Person(engine.provider, variant).wait()
    idle.join()
    assert person.answer == "place" and 0.5 <= person.seconds < 1.9
    assert engine.stopped == [CID, PROXY], "Nothing is stopped twice"


@pytest.mark.parametrize(("variant", "budget"), [("thread", 0), ("loop", 0), ("external", 0), ("thread", 0.1)])
def test_a_short_budget_keeps_the_short_wait(full, variant, budget):
    engine = full(seconds=0.25, budget=budget)
    person = Person(engine.provider, variant).wait()
    assert person.answer == "place" and person.seconds < 1.4
    assert not engine.objects, "Giving up at once would strand the relay and the networks"


@every_variant
def test_a_new_chat_is_refused_at_the_end_of_its_budget(full, variant):
    engine = full(seconds=600, budget=0.8)
    person = Person(engine.provider, variant).wait()
    assert person.answer == "SandboxCapacityExceededError" and 0.8 <= person.seconds < 1.8
    assert engine.stopped == [CID, PROXY] and engine.counted() == 1


@pytest.mark.parametrize(("variant", "how"), [("thread", "stop"), ("loop", "stop"), ("external", "stop"), ("loop", "cancel"), ("external", "cancel")])
@pytest.mark.parametrize("known", [False, True])
def test_stop_ends_the_wait_and_stops_nobody_else(full, variant, how, known):
    engine = full(seconds=600, places=2, neighbour=not known)
    if known:
        engine.provider._config["replicas"] = 1
        engine.evict()
    person = Person(engine.provider, variant)
    until(lambda: CID in engine.stopped)
    time.sleep(0.2)
    seconds, _ = took(lambda: (getattr(person, how)(), person.wait()))
    assert person.answer in STOPPED and seconds < 1.0
    assert SECOND[CID] not in engine.stopped and engine.counted() == (1 if known else 2)


@every_variant
def test_somebody_else_gets_another_place_meanwhile(full, variant):
    engine = full(seconds=600, places=2, neighbour=True, budget=1.2)
    first = Person(engine.provider, variant)
    until(lambda: engine.stopped)
    second = Person(engine.provider, variant, chat="second").wait()
    assert second.answer == "place" and second.seconds < 0.9
    assert first.wait().answer == "SandboxCapacityExceededError"


@every_variant
def test_a_place_that_comes_free_elsewhere_ends_the_wait_for_a_known_removal(full, variant):
    engine = full(seconds=600)
    engine.evict()
    person = Person(engine.provider, variant)
    time.sleep(0.2)
    with engine.provider._lock:
        engine.provider._config["replicas"] = 2
        engine.provider._wake_capacity_waiters_locked()
    assert person.wait().answer == "place" and person.seconds < 1.5


@every_variant
def test_a_sandbox_parked_meanwhile_is_taken_at_once(full, variant):
    """It frees no place by itself; the person has to look again."""
    engine = full(seconds=600, places=2, neighbour=True)
    provider = engine.provider
    parked, identity = provider._warm_pool.pop("neighbour"), provider._warm_pool_identity.pop("neighbour")
    provider._starting.add("neighbour")
    engine.evict()
    person = Person(provider, variant)
    time.sleep(0.2)
    with provider._lock:
        provider._starting.discard("neighbour")
        provider._warm_pool["neighbour"], provider._warm_pool_identity["neighbour"] = parked, identity
        provider._wake_capacity_waiters_locked()
    assert person.wait().answer == "place" and person.seconds < 1.5 and SECOND[CID] in engine.stopped


@every_variant
def test_waiting_for_a_known_removal_asks_docker_at_a_steady_pace(full, variant):
    """A person's own failed attempt must not wake that person again."""
    engine = full(seconds=600, budget=0.6)
    engine.evict()
    before = len(engine.calls)
    assert Person(engine.provider, variant).wait().answer == "SandboxCapacityExceededError"
    assert len(engine.calls) - before < 45


def finisher(engine):
    return engine.provider._teardown_finisher


def give_up(engine, how):
    if how == "stop":
        engine.provider._config.update(replicas=1, capacity_wait_timeout=5)
        person = Person(engine.provider, "loop")
        until(lambda: engine.stopped)
        time.sleep(0.2)
        person.stop()
        assert person.wait().answer in STOPPED
    elif how == "shutdown before":
        # A new Gateway knows an earlier one's set only by its record, and has no idle pass to finish it.
        engine.idle()
        provider = engine.provider
        provider._stop_teardown_finisher()
        del provider._teardown_finisher
        provider._warm_pool.clear(), provider._warm_pool_identity.clear(), provider._cleanup_pending.clear()
        permit = object()
        provider._bootstrap_accounting = (permit, SimpleNamespace(has_opened=lambda: True), None, None, 0)
        provider._end_bootstrap_accounting(permit)
    else:
        getattr(engine, how)()


@pytest.mark.parametrize("how", ["idle", "evict", "stop", "shutdown before"])
def test_the_owners_other_chat_works_soon_after_docker_is_done(finishing, how):
    engine = finishing(seconds=1.0)
    engine.provider._config["idle_timeout"] = 0
    give_up(engine, how)
    assert engine.other_chat_refused() and time.monotonic() < engine.until
    until(lambda: not engine.other_chat_refused())
    assert 0 <= time.monotonic() - engine.until < 1.0
    until(lambda: finisher(engine).thread is None)
    assert not engine.objects and engine.counted() == 0 and engine.bridge.evidence.snapshot().teardowns == ()
    assert engine.stopped == [CID, PROXY] and not engine.provider._cleanup_pending


def test_a_cleanup_that_ends_in_one_pass_needs_no_thread(finishing):
    engine = finishing(seconds=0.3)
    assert engine.evict() == "native" and getattr(engine.provider, "_teardown_finisher", None) is None


def test_a_stuck_set_is_looked_at_less_often_and_shutdown_ends_the_thread(stuck, monkeypatch, caplog):
    monkeypatch.setattr(TeardownFinisher, "LOOK_SECONDS", 0.1)
    monkeypatch.setattr(TeardownFinisher, "STUCK_AFTER_SECONDS", 0.8)
    stuck.idle()
    caplog.clear()
    thread, before = finisher(stuck).thread, len(stuck.calls)
    time.sleep(0.6)
    soon = len(stuck.calls) - before
    assert 3 <= soon <= 6, "One quick look each time"
    time.sleep(0.6)
    before = len(stuck.calls)
    time.sleep(1.0)
    assert len(stuck.calls) == before and thread.is_alive()
    assert STATE not in caplog.text, "Looking does not repeat the message of a retry"
    stuck.evict()
    assert finisher(stuck).thread is thread, "One thread for all of them"

    def stop():
        with pytest.raises(RuntimeError, match="Failed to destroy 1 sandbox"):
            stuck.provider.shutdown()

    assert took(stop)[0] < 1.0 and not thread.is_alive()
    stuck.idle()
    assert not thread.is_alive() and finisher(stuck).thread is None, "Nothing starts after a shutdown"


class Scripted:
    """A finisher of its own, run here, whose clock moves only when it waits."""

    def __init__(self, engine, monkeypatch, *, seconds):
        self.now, self.seconds, self.on_wait = 0.0, seconds, lambda: None
        monkeypatch.setattr(native_teardown_execution, "time", SimpleNamespace(monotonic=lambda: self.now))
        self.finisher = TeardownFinisher(engine.provider)
        self.finisher.LOOK_SECONDS = LOOK_SECONDS
        self.finisher.stopping = SimpleNamespace(wait=self.wait, is_set=lambda: False)

    def wait(self, seconds):
        self.now += seconds
        self.on_wait()
        return self.now > self.seconds

    def run(self):
        self.finisher._run()


def gaps(times):
    return [later - earlier for earlier, later in zip(times, times[1:])]


def test_a_set_is_looked_at_ten_times_a_second_until_it_counts_as_stuck(stuck, monkeypatch):
    """Somebody can be waiting for it: a look is one read, so often for as long as Docker may still be done."""
    stuck.idle()
    scripted, looks = Scripted(stuck, monkeypatch, seconds=75), []
    scripted.finisher._removing = lambda record: looks.append(scripted.now) or True
    scripted.run()
    soon, late = [at for at in looks if at < 30.5], [at for at in looks if at > 30.5]
    assert looks[0] <= 0.2 and max(gaps(soon)) <= 0.15
    assert len(late) == 4 and gaps([soon[-1], *late]) == pytest.approx([10] * 4, abs=0.2)


def test_a_finishing_that_fails_is_tried_again_at_doubling_intervals(stuck, monkeypatch):
    stuck.idle()
    scripted, tries = Scripted(stuck, monkeypatch, seconds=240), []
    scripted.finisher._removing = lambda record: False
    scripted.finisher._finish = lambda record: tries.append(scripted.now)
    scripted.run()
    assert gaps(tries) == pytest.approx([min(LOOK_SECONDS * 2**step, 60) for step in range(len(tries) - 1)], abs=0.15)
    assert gaps(tries)[-1] == pytest.approx(60, abs=0.15)


def test_a_busy_set_is_left_alone_and_finished_as_soon_as_it_is_free(stuck, monkeypatch):
    stuck.idle()
    provider = stuck.provider
    scripted, looks, tries = Scripted(stuck, monkeypatch, seconds=2), [], []
    scripted.finisher._removing = lambda record: looks.append(scripted.now) or False
    scripted.finisher._finish = lambda record: tries.append(scripted.now)
    assert provider._reserve_local_teardown("native", lambda: True)
    scripted.on_wait = lambda: scripted.now >= 1 and provider._finish_local_teardown("native")
    scripted.run()
    assert looks[0] == tries[0] == pytest.approx(1, abs=0.15)


def test_a_set_that_is_still_pending_is_finished_by_its_retry(daemon, monkeypatch):
    engine = daemon(seconds=0.8)
    engine.idle()
    engine.finish()
    provider = engine.provider
    retry = Mock(wraps=provider._retry_pending_cleanup)
    monkeypatch.setattr(provider, "_retry_pending_cleanup", retry)
    Scripted(engine, monkeypatch, seconds=2).run()
    retry.assert_called_once_with("native", reason="cleanup_retry")
    assert not engine.objects and not provider._warm_pool and not provider._cleanup_pending


@pytest.mark.parametrize("how", ["reset", "shutdown"])
def test_the_thread_ends_with_a_provider_that_is_detached_or_shut_down(finishing, how):
    engine = finishing(seconds=600)
    engine.idle()
    thread = finisher(engine).thread
    assert thread.is_alive()
    if how == "reset":
        engine.provider.reset()
    else:
        with pytest.raises(RuntimeError, match="Failed to destroy 1 sandbox"):
            engine.provider.shutdown()
    thread.join(2)
    assert not thread.is_alive()


def test_a_set_that_cannot_be_finished_is_tried_less_and_less(finishing, monkeypatch):
    engine = finishing(seconds=0.8)
    monkeypatch.setattr(TeardownFinisher, "LOOK_SECONDS", 0.05)
    engine.fail_proxy = True
    engine.idle()
    time.sleep(1)
    tries = engine.stopped.count(PROXY)
    assert 2 <= tries <= 6
    engine.fail_proxy = False
    until(lambda: finisher(engine).thread is None)
    assert not engine.objects


def test_deleting_a_conversation_waits_as_long_as_docker_needs(daemon):
    engine = daemon(seconds=0.8)
    engine.local.list_running = lambda *, strict: []
    seconds, _ = took(lambda: engine.provider._retire_conversation_containers(engine.info.owner))
    assert 0.8 <= seconds < 1.8 and not engine.objects and engine.counted() == 0


def test_deleting_a_conversation_whose_set_was_given_up_waits_too(daemon):
    engine = daemon(seconds=0.8)
    engine.local.list_running = lambda *, strict: []
    engine.idle()
    engine.provider._retire_conversation_containers(engine.info.owner)
    assert not engine.objects and engine.counted() == 0


def test_a_chat_whose_sandbox_must_be_replaced_waits_as_long_as_docker_needs(daemon):
    engine = daemon(seconds=0.8)
    engine.info.requires_replacement = True
    seconds, found = took(lambda: engine.provider._reclaim_warm_pool_sandbox("chat", "native", user_id="alice"))
    assert found is None and 0.8 <= seconds < 1.8 and not engine.objects


def test_a_cleanup_that_raises_still_tells_who_waits_for_a_place(stuck):
    before = stuck.provider._capacity_changes = 0
    stuck.provider._remove_tracked_sandbox = Mock(side_effect=RuntimeError("injected"))
    stuck.provider._cleanup_pending = {"native": aio.DestroyOutcome.UNKNOWN}
    with pytest.raises(RuntimeError, match="injected"):
        stuck.provider._destroy_tracked("native", still_reapable=lambda: True)
    between = stuck.provider._capacity_changes
    with pytest.raises(RuntimeError, match="injected"):
        stuck.provider._retire_unheld_container("native", None, stuck.info.owner)
    assert before < between < stuck.provider._capacity_changes


@every_variant
@pytest.mark.parametrize("known", [False, True])
def test_a_shutdown_ends_the_wait_of_somebody_and_keeps_no_lease(full, variant, known):
    """It fails for the set in use and clears its own flag again, for a retry."""
    engine = full(seconds=600)
    if known:
        engine.evict()
    person = Person(engine.provider, variant)
    until(lambda: engine.stopped)
    time.sleep(0.2)

    def stop():
        with pytest.raises(RuntimeError, match="Failed to destroy 1 sandbox"):
            engine.provider.shutdown()
        person.wait()

    assert took(stop)[0] < 1.5 and person.answer == "RuntimeError"
    assert engine.provider._ownership.owner("native") is None, "It would refuse the next Gateway's recovery"
    assert not any(thread.name == "sandbox-teardown-finisher" for thread in threading.enumerate())


def test_the_reaper_of_unclaimed_prewarms_is_background_work(daemon):
    provider = daemon(seconds=0).provider
    provider._prewarm_reaper_stop = Mock(wait=Mock(side_effect=[False, True]))
    rules = []
    provider._reap_unclaimed_prewarms = lambda: rules.append(native_removal_wait._RULE.get())
    provider._prewarm_reaper_loop()
    assert [type(rule) for rule in rules] == [Background]


# Everything that starts a teardown, and the rule of `native_removal_wait` it runs under. A
# step runs under its caller's rule. A new caller needs a decision here.
MAIN, BUDGET, SHORT, STEP = "a person waits: to the reader's deadline", "a person's capacity budget", "background: 2 s", "step"
CALLERS = {
    "_admit_create": BUDGET,
    "_admit_create_async": BUDGET,
    "admit_external_async": BUDGET,
    "_cleanup_idle_sandboxes": SHORT,
    "_reconcile_orphans": SHORT,
    "_prewarm_reaper_loop": SHORT,
    "_finish": SHORT,
    "shutdown": SHORT,
    "_reclaim_warm_pool_sandbox_in_owner": MAIN + "; a set already pending is refused at once",
    "_reuse_in_process_sandbox_in_owner": MAIN,
    "_recycle_fenced_tracked_sandbox": MAIN,
    "_recheck_remote_thread_data": MAIN,
    "_retire_missing_local_warm_entry": MAIN,
    "_recover_local_client": MAIN,
    "_retire_chat_candidate": MAIN,
    "_rollback_chat_admission": MAIN,
    "_discover_or_create_with_lock": MAIN,
    "_discover_or_create_with_lock_async": MAIN,
    "_cleanup_failed_creation": MAIN,
    "_create_sandbox_in_owner": MAIN,
    "_create_sandbox_async_in_owner": MAIN,
    "_rollback_unready_after_cancellation": MAIN,
    "_prewarm_in_scope": MAIN,
    "_release_idle_sandbox": MAIN,
    "destroy": MAIN,
    "_retire_conversation_containers": MAIN,
    "conversation_cleanup_scope": MAIN,
    "stop_for_user": MAIN,
    "_retire_native_owner_in_scope": MAIN,
    "_retire_absent_quarantine": MAIN,
    **dict.fromkeys(
        (
            "_backend_destroy",
            "_complete_quarantined_teardown",
            "_destroy_reserved",
            "_destroy_tracked",
            "_destroy_unready_sandbox",
            "_destroy_warm_entry",
            "_drop_unhealthy_reserved",
            "_drop_unhealthy_sandbox",
            "_evict_oldest_warm",
            "_evict_when_removed",
            "_reap_expired_warm",
            "_reap_unclaimed_prewarms",
            "_replace_incompatible_sandbox",
            "_replace_incompatible_sandbox_in_owner",
            "_retire_unheld_container",
            "_retry_all_pending_cleanup",
            "_retry_pending_cleanup",
            "recover_teardowns",
        ),
        STEP,
    ),
}


# The names looked for: the steps, and these, which start a teardown themselves.
STARTS = {"destructive_scope", "destroy", "stop_for_user", "_retire_chat_candidate", "_retire_conversation_containers"}


def test_every_caller_of_a_teardown_has_a_rule():
    """Every function in `community/aio_sandbox` that mentions one of the names, so also one that only passes it on.

    It goes by the name alone, on any object. It does not see callers outside that folder.
    """
    names = {name for name, rule in CALLERS.items() if rule == STEP} | STARTS
    found = set()

    def visit(node, function):
        for child in ast.iter_child_nodes(node):
            name = child.attr if isinstance(child, ast.Attribute) else child.id if isinstance(child, ast.Name) else None
            if function is not None and name in names:
                found.add(function)
            visit(child, function or (child.name if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) else None))

    for path in Path(aio.__file__).parent.rglob("*.py"):
        visit(ast.parse(path.read_text(encoding="utf-8")), None)
    assert found == set(CALLERS)
