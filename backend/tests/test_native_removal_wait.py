"""Cleanup waits shortly for a removal Docker is still doing, and never where somebody waits."""

import json
import subprocess
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_native_create_provider import fixture as fixture
from test_native_retirement_backend import prepare
from test_native_slot_inventory import CID, SLOT, entry

from deerflow.community.aio_sandbox.backend import DestroyOutcome
from deerflow.community.aio_sandbox.native_teardown_execution import removal_wait
from deerflow.community.aio_sandbox.sandbox_info import SandboxInfo


class RemovingDaemon:
    """`docker stop` returns while Docker still removes the `--rm` primary, and `docker rm` is refused.

    With `neighbour`, a second sandbox of somebody else stops and goes at once.
    """

    def __init__(self, fixture, *, seconds, ends="gone", neighbour=False):
        self.provider = fixture[0]
        self.local, self.bridge, self.info, state, self.calls = prepare(fixture)
        self.entry, self.seconds, self.ends = state["entry"], seconds, ends
        self.entry["State"] = {"Running": True, "Status": "running"}
        self.entry["HostConfig"]["AutoRemove"] = True
        self.info.native_container = replace(self.info.native_container, running=True, auto_remove=True)
        self.until = None
        self.neighbour = None
        self.local._runtime_runner = self.run
        if neighbour:
            self.neighbour = entry(NEIGHBOUR)
            self.neighbour["Name"] = "/foreign-prefix-neighbour"
            self.neighbour["State"]["Status"], self.neighbour["HostConfig"]["AutoRemove"] = "running", True
            labels = self.neighbour["Config"]["Labels"]
            labels.pop("hartmesh.storage.space." + SLOT)
            labels.update({"deerflow.owner_user_id": "bob", "deerflow.thread_id": "other", "deerflow.sandbox_id": "neighbour", "hartmesh.storage.space." + "b" * 32: "1"})
            (actual,) = self.local._slot_containers("b" * 32)
            self.neighbour_info = SandboxInfo("neighbour", "", container_name=actual.container_name, container_id=NEIGHBOUR, owner=actual.owner, chat_storage_enabled=True)
            self.neighbour_info.native_container = actual

    def park(self):
        """The stuck set is the oldest, so it is the first one looked at."""
        for age, info in enumerate([self.info, *([self.neighbour_info] if self.neighbour else [])]):
            self.provider._warm_pool[info.sandbox_id] = (info, age)
            self.provider._warm_pool_identity[info.sandbox_id] = info.owner

    def idle(self):
        """The idle pass, over a pool where everything has expired."""
        self.provider._reconcile_orphans = lambda: None
        self.provider._cleanup_idle_resources(0.001)

    def finish(self):
        self.until = 0.0

    def changed(self):
        raise RuntimeError("Original daemon no longer qualified")

    def run(self, command, **kwargs):
        self.calls.append(command)
        if command[1] == "ps" and "label=hartmesh.storage.space." + "b" * 32 + "=1" in command:
            return SimpleNamespace(stdout=NEIGHBOUR + "\n" if self.neighbour else "", stderr="", returncode=0)
        if command[-1] in (NEIGHBOUR, "foreign-prefix-neighbour"):
            if command[1] == "stop":
                self.neighbour = None
            elif self.neighbour is None:
                return SimpleNamespace(stdout="", stderr="error: no such object: " + command[-1], returncode=1)
            return SimpleNamespace(stdout=NEIGHBOUR if "-f" in command else json.dumps([self.neighbour]), stderr="", returncode=0)
        over = self.until is not None and time.monotonic() >= self.until
        if over and self.ends == "dead":
            self.entry["State"]["Status"] = "dead"
        if over and self.ends == "daemon-changed":
            self.bridge._check_daemon = self.changed
        gone = over and self.ends != "dead"
        if command[1] == "ps":
            return SimpleNamespace(stdout="" if gone else CID + "\n", stderr="", returncode=0)
        if command[1] == "stop":
            self.entry["State"] = {"Running": False, "Status": "removing"}
            if self.until is None:
                self.until = time.monotonic() + self.seconds
            return SimpleNamespace(stdout=CID, stderr="", returncode=0)
        if command[1] == "rm":
            raise subprocess.CalledProcessError(1, command, stderr="Error response from daemon: removal of container " + CID + " is already in progress")
        assert command[1] == "inspect"
        entry_ = self.entry
        if gone and self.ends == "replaced" and command[-1] == self.info.container_name:
            entry_ = {**entry_, "Id": "d" * 64}
        elif gone:
            return SimpleNamespace(stdout="" if "-f" in command else "[]", stderr="error: no such object: " + command[-1], returncode=1)
        return SimpleNamespace(stdout=entry_["Id"] if "-f" in command else json.dumps([entry_]), stderr="", returncode=0)

    @property
    def effects(self):
        return [command for command in self.calls if command[1] not in {"ps", "inspect"}]


NEIGHBOUR = "e" * 64
STOP_ONCE = [["docker", "stop", "-t", "1", CID], ["docker", "rm", CID]]


@pytest.fixture
def stuck(fixture):
    """Docker never finishes removing the first sandbox; the second one is healthy."""
    from deerflow.sandbox.lease import discard_sandbox_lease_manager

    daemon = RemovingDaemon(fixture, seconds=600, neighbour=True)
    daemon.park()
    yield daemon
    discard_sandbox_lease_manager(daemon.provider)


def took(work):
    started = time.monotonic()
    result = work()
    return time.monotonic() - started, result


@pytest.mark.parametrize(("ends", "expected"), [("gone", DestroyOutcome.ABSENT), ("replaced", DestroyOutcome.UNKNOWN), ("dead", DestroyOutcome.UNKNOWN), ("daemon-changed", DestroyOutcome.UNKNOWN)])
def test_a_stop_waits_while_docker_is_still_removing_its_primary(fixture, ends, expected):
    daemon = RemovingDaemon(fixture, seconds=0.4, ends=ends)
    with removal_wait(lambda: False):
        seconds, outcome = took(lambda: daemon.local.destroy(daemon.info))
    assert outcome is expected
    assert 0.4 <= seconds < 1.5, "Only the state `removing` is waited out"
    assert daemon.effects == STOP_ONCE


def test_a_removal_that_never_ends_is_not_absence_and_says_its_state(fixture, caplog):
    daemon = RemovingDaemon(fixture, seconds=600)
    with removal_wait(lambda: False):
        seconds, outcome = took(lambda: daemon.local.destroy(daemon.info))
    assert outcome is DestroyOutcome.UNKNOWN
    assert 1.0 <= seconds < 3.0
    assert daemon.effects == STOP_ONCE
    assert "is still present after its stop: removing" in caplog.text
    assert len(daemon.calls) < 25, "One wait must not flood Docker"


def test_the_wait_stays_within_the_cleanup_deadline(fixture):
    from deerflow.community.aio_sandbox.local_backend import _NATIVE_SLOT_INVENTORY_DEADLINE

    daemon = RemovingDaemon(fixture, seconds=600)
    token = _NATIVE_SLOT_INVENTORY_DEADLINE.set(time.monotonic() + 0.7)
    try:
        with removal_wait(lambda: False):
            seconds, outcome = took(lambda: daemon.local.destroy(daemon.info))
    finally:
        _NATIVE_SLOT_INVENTORY_DEADLINE.reset(token)
    assert outcome is DestroyOutcome.UNKNOWN and seconds < 0.8


def test_a_stopped_primary_that_stays_says_its_state(fixture, caplog):
    daemon = RemovingDaemon(fixture, seconds=0.0, ends="dead")
    with removal_wait(lambda: False):
        assert daemon.local.destroy(daemon.info) is DestroyOutcome.UNKNOWN
    assert "is still present after its stop: dead" in caplog.text


def test_an_eviction_beside_a_healthy_neighbour_does_not_wait(stuck):
    seconds, evicted = took(stuck.provider._evict_oldest_warm)
    assert evicted == "neighbour" and seconds < 0.4
    assert set(stuck.provider._warm_pool) == {"native"}


def test_the_idle_pass_waits_once_and_its_retry_does_not(stuck, caplog):
    seconds, _ = took(stuck.idle)
    assert 1.0 <= seconds < 3.0 and set(stuck.provider._warm_pool) == {"native"}
    caplog.clear()
    seconds, _ = took(stuck.idle)
    assert seconds < 0.4, "Every retry would pay the wait again"
    assert "is still present after its stop: removing" in caplog.text
    with stuck.provider._lock:
        assert stuck.provider._counted_slots_locked()[1:] == (0, 1, 0), "A container being removed still holds its slot"
    stuck.finish()
    stuck.idle()
    assert not stuck.provider._warm_pool


def test_the_idle_pass_frees_a_slot_docker_is_just_finishing(fixture):
    from deerflow.sandbox.lease import discard_sandbox_lease_manager

    daemon = RemovingDaemon(fixture, seconds=0.4)
    daemon.park()
    try:
        daemon.idle()
        assert daemon.effects == STOP_ONCE and not daemon.provider._warm_pool
        assert daemon.provider._cleanup_pending_for("native") is None
    finally:
        discard_sandbox_lease_manager(daemon.provider)


def test_shutdown_ends_the_wait_of_the_idle_checker_and_still_removes_the_others(stuck):
    provider = stuck.provider
    checker = provider._idle_checker_thread = threading.Thread(target=stuck.idle, daemon=True)
    checker.start()
    while not stuck.effects:
        time.sleep(0.01)
    time.sleep(0.1)
    assert checker.is_alive()
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="Failed to destroy 1 sandbox"):
        provider.shutdown()
    assert time.monotonic() - started < 0.4
    assert stuck.neighbour is None and set(provider._warm_pool) == {"native"}
    assert provider._ownership.owner("native") is None, "A lease left behind refuses the next Gateway's recovery"


@pytest.mark.asyncio
async def test_retirement_waits_for_docker_to_finish(fixture):
    """The path of the managed-storage job: the first containment is enough."""
    from deerflow.sandbox.lease import discard_sandbox_lease_manager

    daemon = RemovingDaemon(fixture, seconds=0.4)
    daemon.park()
    try:
        async with daemon.provider._native_retirement_scope("alice", SLOT) as scope:
            await scope.prove_absent()
        assert daemon.effects == STOP_ONCE and not daemon.provider._warm_pool
    finally:
        discard_sandbox_lease_manager(daemon.provider)


def test_the_end_of_an_account_waits_for_docker_to_finish(fixture):
    """The Gateway's own loop asks for this after an account is turned off; no request or command waits for it."""
    from deerflow.sandbox.lease import discard_sandbox_lease_manager

    daemon = RemovingDaemon(fixture, seconds=0.4)
    daemon.park()
    daemon.local.list_running = lambda *, strict: []
    try:
        assert daemon.provider.stop_for_user("alice") == 0
        assert daemon.effects == STOP_ONCE and not daemon.provider._warm_pool
    finally:
        discard_sandbox_lease_manager(daemon.provider)


def test_deleting_a_conversation_does_not_wait(stuck):
    from deerflow.community.aio_sandbox.aio_sandbox_provider import SandboxCleanupIncompleteError

    def delete():
        with pytest.raises(SandboxCleanupIncompleteError):
            stuck.provider._retire_unheld_container("native", None, stuck.info.owner)

    assert took(delete)[0] < 0.4


def test_shutdown_does_not_wait_for_docker(stuck):
    def stop():
        with pytest.raises(RuntimeError, match="Failed to destroy 1 sandbox"):
            stuck.provider.shutdown()

    assert took(stop)[0] < 0.4 and stuck.neighbour is None


def test_opening_the_chat_again_does_not_wait(stuck):
    from deerflow.community.aio_sandbox.aio_sandbox_provider import SandboxBeingDestroyedError

    stuck.provider._evict_oldest_warm()

    def reopen():
        with pytest.raises(SandboxBeingDestroyedError):
            stuck.provider._reclaim_warm_pool_sandbox("chat", "native", user_id="alice")

    assert took(reopen)[0] < 0.4
    stuck.finish()
    assert stuck.provider._reclaim_warm_pool_sandbox("chat", "native", user_id="alice") is None
    assert "native" not in stuck.provider._warm_pool
