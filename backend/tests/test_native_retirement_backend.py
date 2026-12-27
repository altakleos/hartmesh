"""Stopped native primaries are removed only by qualified immutable-ID teardown."""

import json
import subprocess
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_native_create_provider import fixture as fixture
from test_native_slot_inventory import CID, SLOT, entry, local_fixture

from deerflow.community.aio_sandbox.backend import DestroyOutcome
from deerflow.community.aio_sandbox.sandbox_info import SandboxInfo


def prepare(fixture):
    state = {"entry": entry(running=False), "gone": False}
    local, bridge, calls = local_fixture(fixture, entries={CID: state["entry"]})
    (actual,) = local._slot_containers(SLOT)
    info = SandboxInfo("native", "", container_name=actual.container_name, container_id=CID, owner=actual.owner, chat_storage_enabled=True)
    info.native_container = actual
    original = local._runtime_runner

    def run(command, **kwargs):
        if command[1] == "ps" and state["gone"]:
            calls.append(command)
            return SimpleNamespace(stdout="", stderr="", returncode=0)
        if command[1] == "inspect" and "-f" in command:
            calls.append(command)
            return SimpleNamespace(stdout="" if state["gone"] else CID, stderr="No such object: " + command[-1] if state["gone"] else "", returncode=1 if state["gone"] else 0)
        if command[1] == "stop":
            calls.append(command)
            assert command[-1] == CID
            state["entry"]["State"]["Running"] = False
            return SimpleNamespace(stdout=CID, stderr="", returncode=0)
        if command[1] == "rm":
            calls.append(command)
            assert command == ["docker", "rm", CID] and "--force" not in command
            state["gone"] = True
            return SimpleNamespace(stdout=CID, stderr="", returncode=0)
        return original(command, **kwargs)

    local._runtime_runner = run
    return local, bridge, info, state, calls


def test_stopped_non_autoremove_primary_requires_actual_id_remove_and_absence(fixture):
    local, _bridge, info, state, calls = prepare(fixture)
    assert local.destroy(info) is DestroyOutcome.ABSENT
    assert state["gone"] and ["docker", "rm", CID] in calls


@pytest.mark.parametrize("change", ["name", "owner", "slot", "created", "id"])
def test_changed_native_incarnation_sends_no_destructive_command(fixture, change):
    local, _bridge, info, state, calls = prepare(fixture)
    if change == "name":
        state["entry"]["Name"] = "/replacement"
    elif change == "owner":
        state["entry"]["Config"]["Labels"]["deerflow.owner_user_id"] = "bob"
    elif change == "slot":
        state["entry"]["Config"]["Labels"]["hartmesh.storage.space." + "b" * 32] = "1"
    elif change == "created":
        state["entry"]["Created"] = "2026-10-12T02:00:00Z"
    else:
        info.container_id = "d" * 64
    assert local.destroy(info) is DestroyOutcome.UNKNOWN
    assert all(command[1] not in {"stop", "rm"} for command in calls)


def test_failed_remove_retains_present_container(fixture):
    local, _bridge, info, state, calls = prepare(fixture)
    original = local._runtime_runner

    def run(command, **kwargs):
        if command[1] == "rm":
            calls.append(command)
            return SimpleNamespace(stdout="", stderr="still running", returncode=1)
        return original(command, **kwargs)

    local._runtime_runner = run
    assert local.destroy(info) is not DestroyOutcome.ABSENT
    assert not state["gone"]


def test_remove_succeeded_but_lost_proof_can_retry_exact_absence(fixture):
    local, _bridge, info, state, calls = prepare(fixture)
    original = local._runtime_runner

    def lose(command, **kwargs):
        if state["gone"] and command[1] == "inspect":
            return SimpleNamespace(stdout="", stderr="daemon unavailable", returncode=1)
        return original(command, **kwargs)

    local._runtime_runner = lose
    assert local.destroy(info) is DestroyOutcome.UNKNOWN and state["gone"]
    local._runtime_runner = original
    before = len(calls)
    assert local.destroy(info) is DestroyOutcome.ABSENT
    assert all(command[1] not in {"stop", "rm"} for command in calls[before:])


def test_changed_daemon_refuses_before_mutation(fixture):
    local, bridge, info, _state, calls = prepare(fixture)

    def changed():
        raise RuntimeError("Daemon changed")

    bridge._check_daemon = changed
    assert local.destroy(info) is DestroyOutcome.UNKNOWN
    assert all(command[1] not in {"stop", "rm"} for command in calls)


@pytest.mark.parametrize("disappearance", ["empty-inventory", "inspect-disappears"])
@pytest.mark.parametrize("terminal", ["absent", "name-reused", "unavailable", "daemon-changed", "late"])
def test_auto_remove_after_stop_requires_fresh_terminal_identity_proof(fixture, monkeypatch, disappearance, terminal):
    from deerflow.community.aio_sandbox import local_backend as module

    local, bridge, info, state, calls = prepare(fixture)
    state["entry"]["State"]["Running"] = True
    state["entry"]["HostConfig"]["AutoRemove"] = True
    info.native_container = replace(info.native_container, running=True, auto_remove=True)
    original = local._runtime_runner
    now = [0.0]
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    stopped = False
    first_inspection = True

    def unavailable_daemon():
        raise RuntimeError("The original daemon is unavailable")

    def run(command, **kwargs):
        nonlocal stopped, first_inspection
        if command[1] == "stop":
            result = original(command, **kwargs)
            stopped = True
            return result
        if stopped and command[1] == "inspect" and "-f" in command:
            if first_inspection:
                first_inspection = False
                state["gone"] = True
                return SimpleNamespace(stdout=CID, stderr="", returncode=0)
            if terminal == "name-reused" and command[-1] == info.container_name:
                return SimpleNamespace(stdout="d" * 64, stderr="", returncode=0)
            if terminal == "unavailable":
                return SimpleNamespace(stdout="", stderr="daemon unavailable", returncode=1)
        if stopped and command[1] == "ps":
            if terminal == "daemon-changed":
                bridge._check_daemon = unavailable_daemon
            if terminal == "late":
                now[0] = 61.0
            if disappearance == "inspect-disappears":
                calls.append(command)
                return SimpleNamespace(stdout=CID + "\n", stderr="", returncode=0)
        if stopped and command[1] == "inspect" and "-f" not in command:
            calls.append(command)
            return SimpleNamespace(stdout="", stderr="No such object: " + CID, returncode=1)
        return original(command, **kwargs)

    local._runtime_runner = run
    expected = DestroyOutcome.ABSENT if terminal == "absent" else DestroyOutcome.UNKNOWN
    assert local.destroy(info) is expected
    assert stopped and state["gone"]
    assert not any(command[1] == "rm" for command in calls)


def test_correlation_is_process_only_and_never_reconstructed(fixture):
    _local, _bridge, info, _state, _calls = prepare(fixture)
    restored = SandboxInfo.from_dict(info.to_dict())
    assert getattr(restored, "native_container", None) is None


@pytest.mark.parametrize("terminal", ["absent", "present", "name-reused", "unavailable", "daemon-changed", "late"])
def test_auto_remove_wins_after_stopped_inventory_before_remove(fixture, monkeypatch, terminal):
    from deerflow.community.aio_sandbox import local_backend as module

    local, bridge, info, state, calls = prepare(fixture)
    state["entry"]["State"]["Running"] = True
    state["entry"]["HostConfig"]["AutoRemove"] = True
    info.native_container = replace(info.native_container, running=True, auto_remove=True)
    original = local._runtime_runner
    now, attempted = [0.0], False
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: now[0]))

    def changed():
        raise RuntimeError("Original daemon no longer qualified")

    def run(command, **kwargs):
        nonlocal attempted
        if command[1] == "rm":
            assert not attempted and command == ["docker", "rm", CID] and kwargs["check"] is True
            calls.append(command)
            attempted = True
            state["gone"] = terminal != "present"
            if terminal == "daemon-changed":
                bridge._check_daemon = changed
            if terminal == "late":
                now[0] = 61.0
            # Match the real CLI's check=True contract. Its text cannot
            # establish absence of the original ID and name.
            raise subprocess.CalledProcessError(1, command, stderr="removal raced")
        if attempted and command[1] == "inspect" and "-f" in command:
            if terminal == "name-reused" and command[-1] == info.container_name:
                calls.append(command)
                return SimpleNamespace(stdout="d" * 64, stderr="", returncode=0)
            if terminal == "unavailable":
                calls.append(command)
                return SimpleNamespace(stdout="", stderr="daemon unavailable", returncode=1)
        return original(command, **kwargs)

    local._runtime_runner = run
    assert local.destroy(info) is (DestroyOutcome.ABSENT if terminal == "absent" else DestroyOutcome.UNKNOWN)
    assert attempted
    assert [command for command in calls if command[1] in {"stop", "rm"}] == [["docker", "stop", "-t", "1", CID], ["docker", "rm", CID]]


class RemovingDaemon:
    """`docker stop` returns while Docker still removes the `--rm` primary, and `docker rm` is refused."""

    def __init__(self, fixture, *, seconds, ends="gone"):
        self.local, self.bridge, self.info, state, self.calls = prepare(fixture)
        self.entry, self.seconds, self.ends = state["entry"], seconds, ends
        self.entry["State"] = {"Running": True, "Status": "running"}
        self.entry["HostConfig"]["AutoRemove"] = True
        self.info.native_container = replace(self.info.native_container, running=True, auto_remove=True)
        self.until = None
        self.local._runtime_runner = self.run

    def finish(self):
        self.until = 0.0

    def changed(self):
        raise RuntimeError("Original daemon no longer qualified")

    def run(self, command, **kwargs):
        self.calls.append(command)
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
            self.until = time.monotonic() + self.seconds
            return SimpleNamespace(stdout=CID, stderr="", returncode=0)
        if command[1] == "rm":
            raise subprocess.CalledProcessError(1, command, stderr="Error response from daemon: removal of container " + CID + " is already in progress")
        assert command[1] == "inspect"
        entry = self.entry
        if gone and self.ends == "replaced" and command[-1] == self.info.container_name:
            entry = {**entry, "Id": "d" * 64}
        elif gone:
            return SimpleNamespace(stdout="" if "-f" in command else "[]", stderr="error: no such object: " + command[-1], returncode=1)
        return SimpleNamespace(stdout=entry["Id"] if "-f" in command else json.dumps([entry]), stderr="", returncode=0)

    @property
    def effects(self):
        return [command for command in self.calls if command[1] not in {"ps", "inspect"}]


STOP_ONCE = [["docker", "stop", "-t", "1", CID], ["docker", "rm", CID]]


@pytest.mark.parametrize(("ends", "expected"), [("gone", DestroyOutcome.ABSENT), ("replaced", DestroyOutcome.UNKNOWN), ("dead", DestroyOutcome.UNKNOWN), ("daemon-changed", DestroyOutcome.UNKNOWN)])
def test_a_stop_waits_while_docker_is_still_removing_its_primary(fixture, ends, expected):
    daemon = RemovingDaemon(fixture, seconds=0.5, ends=ends)
    started = time.monotonic()
    assert daemon.local.destroy(daemon.info) is expected
    assert 0.5 <= time.monotonic() - started < 5, "Only the state `removing` is waited out"
    assert daemon.effects == STOP_ONCE


def test_a_removal_that_outlasts_the_cleanup_deadline_is_not_absence(fixture, caplog):
    from deerflow.community.aio_sandbox.local_backend import _NATIVE_SLOT_INVENTORY_DEADLINE

    daemon = RemovingDaemon(fixture, seconds=60)
    started = time.monotonic()
    token = _NATIVE_SLOT_INVENTORY_DEADLINE.set(started + 0.5)
    try:
        assert daemon.local.destroy(daemon.info) is DestroyOutcome.UNKNOWN
    finally:
        _NATIVE_SLOT_INVENTORY_DEADLINE.reset(token)
    assert 0.4 <= time.monotonic() - started < 5
    assert daemon.effects == STOP_ONCE
    assert "unconfirmed" in caplog.text


def test_a_stopped_primary_that_stays_says_its_state(fixture, caplog):
    daemon = RemovingDaemon(fixture, seconds=0.0, ends="dead")
    assert daemon.local.destroy(daemon.info) is DestroyOutcome.UNKNOWN
    assert "is still present after its stop: dead" in caplog.text


@pytest.mark.parametrize("ends_in_time", [True, False])
def test_a_slot_comes_back_only_when_docker_has_finished_the_removal(fixture, monkeypatch, ends_in_time):
    from deerflow.community.aio_sandbox.aio_sandbox_provider import SandboxBeingDestroyedError
    from deerflow.community.aio_sandbox.native_resource_set import NativeResourceSet
    from deerflow.sandbox.lease import discard_sandbox_lease_manager

    real_init = NativeResourceSet.__init__

    def short_budget(self, backend, *, guard=None):
        real_init(self, backend, guard=guard)
        self.deadline = time.monotonic() + 0.3

    provider, _owner = fixture
    daemon = RemovingDaemon(fixture, seconds=0.5 if ends_in_time else 60)
    if not ends_in_time:
        monkeypatch.setattr(NativeResourceSet, "__init__", short_budget)
    provider._warm_pool["native"] = (daemon.info, 0)
    provider._warm_pool_identity["native"] = daemon.info.owner
    try:
        assert provider._destroy_warm_entry("native", daemon.info, reason="idle_timeout", still_reapable=lambda: True) is ends_in_time
        if not ends_in_time:
            with provider._lock:
                assert provider._counted_slots_locked()[1:] == (0, 1, 0), "A container being removed still holds its slot"
            with pytest.raises(SandboxBeingDestroyedError):
                provider._reclaim_warm_pool_sandbox("chat", "native", user_id="alice")
            daemon.finish()
            assert provider._reclaim_warm_pool_sandbox("chat", "native", user_id="alice") is None
        assert daemon.effects[:2] == STOP_ONCE
        assert not provider._warm_pool and provider._cleanup_pending_for("native") is None
        with provider._lock:
            assert provider._counted_slots_locked()[1:] == (0, 0, 0)
    finally:
        discard_sandbox_lease_manager(provider)
