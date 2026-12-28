"""Canonical cleanup and restart use original durable IDs, with mocked Docker."""

import json
import os
import subprocess
import time
from contextvars import copy_context
from copy import deepcopy
from dataclasses import replace
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_aio_sandbox_provider import _make_provider
from test_native_create_local_backend import backend
from test_native_create_provider import fixture as fixture
from test_native_create_provider import install
from test_native_resource_set import CID, EGRESS, INTERNAL, PROXY, SLOT, capture, topology

from deerflow.community.aio_sandbox.local_backend import _native_inspection
from deerflow.community.aio_sandbox.native_resource_set import NativeResourceSet
from deerflow.community.aio_sandbox.sandbox_info import SandboxInfo
from deerflow.sandbox.lease import discard_sandbox_lease_manager
from deerflow.spaces.docker import StorageHostUnqualified
from deerflow.spaces.runtime_owner import PoolRuntimeOwner


class Engine:
    def __init__(self, fixture):
        provider, owner = fixture
        reader, _primary, actual, self.objects, _calls = topology()
        self.inspect = reader.backend._run
        self.calls = []
        self.fail_proxy = False
        self.fail_proxy_id = PROXY
        self.allowed_containers = {CID, PROXY}
        self.allowed_networks = {INTERNAL, EGRESS}
        self.expected_sets = {CID: {PROXY, INTERNAL, EGRESS}}
        self.bridge = None
        self.local = backend(None)
        self.local._runtime_runner = self.run
        provider._backend = self.local
        self.bridge = install(provider, owner)
        self.provider, self.owner = provider, owner
        self.info = SandboxInfo(actual.sandbox_id, "", container_id=actual.container_id, container_name=actual.container_name, owner=actual.owner, native_slots=actual.slots, chat_storage_enabled=True)

    def run(self, command, **kwargs):
        self.calls.append(command)
        if "inspect" in command:
            return self.inspect(command, **kwargs)
        if command[1] == "ps":
            assert "--all" in command and "--no-trunc" in command
            ids = [identity for (kind, identity), value in self.objects.items() if kind == "container" and value["Config"]["Labels"].get("hartmesh.storage.space." + SLOT) == "1"]
            return SimpleNamespace(returncode=0, stdout="\n".join(ids), stderr="")
        # A real lifecycle record must precede every actual mutation.
        records = self.bridge.evidence.snapshot().teardowns
        targets = [word for word in command if len(word) == 64]
        (saved,) = [record for record in records if set(targets) <= {record.container_id, *(item.identity for item in record.resources)}]
        assert targets and {item.identity for item in saved.resources} == self.expected_sets[saved.container_id]
        # Docker works through every target of one command and answers once.
        failure = None
        for identity in targets:
            try:
                self.effect(command, identity)
            except OSError as error:
                failure = error
        if failure is not None:
            raise failure
        return SimpleNamespace(returncode=0, stdout="\n".join(targets), stderr="")

    def effect(self, command, identity):
        if command[1] in ("stop", "rm"):
            assert identity in self.allowed_containers and "--force" not in command
            if identity == self.fail_proxy_id and self.fail_proxy:
                raise OSError("Injected relay cleanup failure")
            value = self.objects[("container", identity)]
            if command[1] == "stop":
                value["State"].update(Running=False, Status="exited")
                for network in self.allowed_networks:
                    if ("network", network) in self.objects:
                        self.objects[("network", network)]["Containers"].pop(identity, None)
                for link in value["NetworkSettings"]["Networks"].values():
                    link.update(NetworkID="", EndpointID="")
                if value["HostConfig"]["AutoRemove"]:
                    self.objects.pop(("container", identity))
            else:
                assert not value["State"]["Running"]
                self.objects.pop(("container", identity))
            return
        assert command[:3] == ["docker", "network", "rm"]
        assert identity in self.allowed_networks
        assert not self.objects[("network", identity)]["Containers"]
        self.objects.pop(("network", identity))


def test_ordinary_canonical_cleanup_persists_complete_set_before_effects(fixture):
    engine = Engine(fixture)
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    try:
        assert provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert not engine.objects and not provider._warm_pool
        assert engine.bridge.evidence.snapshot().teardowns == () and engine.bridge.teardowns.records() == ()
        assert [command for command in engine.calls if command[1] != "inspect" and command[1:3] != ["network", "inspect"]] == [
            ["docker", "stop", "-t", "0", CID, PROXY],
            ["docker", "rm", CID],
            ["docker", "network", "rm", INTERNAL, EGRESS],
        ]
    finally:
        discard_sandbox_lease_manager(provider)


def test_mountless_canonical_cleanup_persists_original_restricted_set_before_effects(fixture):
    from deerflow.spaces.native_teardown_evidence import NativeMountlessTeardownRecord

    engine = Engine(fixture)
    primary = engine.objects[("container", CID)]
    primary["Config"]["Labels"].pop("hartmesh.storage.space." + SLOT)
    primary["Mounts"] = []
    actual = _native_inspection(primary, CID, "daemon-A", allow_mountless=True)
    actual = engine.local._qualify_native_mountless(primary, actual, ())
    actual = engine.local._native_resource_facts(primary, actual)
    engine.info.native_container, engine.info.native_slots = actual, ()
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    saved_records = []
    publish = engine.bridge.evidence.begin_teardown

    def retain(record):
        saved_records.append(record)
        return publish(record)

    engine.bridge.evidence.begin_teardown = retain
    try:
        assert provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert not engine.objects and not provider._warm_pool
        assert len(saved_records) == 1 and isinstance(saved_records[0], NativeMountlessTeardownRecord)
        assert saved_records[0].slots == () and saved_records[0].target_slot is None
        assert engine.bridge.evidence.snapshot().teardowns == () and engine.bridge.teardowns.records() == ()
    finally:
        discard_sandbox_lease_manager(provider)


def test_created_nouser_partial_cleanup_restart_retains_original_paired_identities(fixture, tmp_path):
    from deerflow.community.aio_sandbox.native_teardown_execution import recover_teardowns
    from deerflow.community.aio_sandbox.sandbox_info import PROVENANCE_CREATED
    from deerflow.config.paths import Paths, paths_scope
    from deerflow.spaces.chat_paths import ChatStoragePaths
    from deerflow.spaces.native_create_evidence import NativeContainerIdentity
    from deerflow.spaces.native_teardown_evidence import NativeMountlessTeardownRecord

    engine = Engine(fixture)
    primary = engine.objects[("container", CID)]
    primary["Config"]["Labels"].pop("hartmesh.storage.space." + SLOT)
    primary["Mounts"] = []
    labels = primary["Config"]["Labels"]
    handoff = engine.bridge.begin(name=primary["Name"][1:], labels=labels)
    returned = NativeContainerIdentity(handoff.attempt.id, "daemon-A", "alice", "chat", primary["Name"][1:], (), CID)
    engine.bridge.handoffs.record_verified(handoff, returned)
    engine.bridge.evidence.acknowledge(handoff.attempt, returned)
    engine.bridge.handoffs.record_acknowledged(handoff)
    engine.info.provenance = PROVENANCE_CREATED
    engine.info.native_slots = None
    engine.local._native_mountless_binds = lambda _owner, _thread: ()
    with paths_scope(ChatStoragePaths(Paths(base_dir=tmp_path), user_id="alice")):
        engine.provider._own_before_readiness("native", engine.info)
    assert engine.info.mountless_provider is engine.provider and engine.info.native_container is None
    engine.provider._warm_pool["native"] = (engine.info, 0)
    engine.provider._warm_pool_identity["native"] = engine.info.owner
    with engine.provider._lock:
        engine.bridge.handoffs.transferred_locked(handoff)
    engine.objects[("container", CID)]["HostConfig"]["AutoRemove"] = True
    engine.fail_proxy = True
    restarted = None
    replacement_owner = None
    try:
        assert not engine.provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        (saved,) = engine.bridge.evidence.snapshot().teardowns
        assert isinstance(saved, NativeMountlessTeardownRecord) and saved.slots == ()
        assert ("container", CID) not in engine.objects and ("container", PROXY) in engine.objects
        engine.owner.close()
        restarted = _make_provider(tmp_path / "restart")
        restarted._lock = Lock()
        restarted._managed_runtime_required = True
        restarted._backend = backend(None)
        restarted._backend._runtime_runner = engine.run
        replacement_owner = PoolRuntimeOwner(engine.owner.pool)
        replacement_owner.resolve_provider(lambda: restarted)
        engine.bridge = install(restarted, replacement_owner)
        with restarted._lock:
            assert restarted._counted_slots_locked()[3] == 1
        engine.fail_proxy = False
        recover_teardowns(restarted)
        assert not engine.objects and not engine.bridge.evidence.snapshot().teardowns
        assert not restarted._warm_pool and not restarted._sandboxes
    finally:
        discard_sandbox_lease_manager(engine.provider)
        if restarted is not None:
            restarted._acquire_serializer.close()
            restarted._acquire_worker_executor.shutdown(wait=True)
            discard_sandbox_lease_manager(restarted)
        if replacement_owner is not None:
            replacement_owner.close()


def test_canonical_cleanup_qualifies_docker_29_lowercase_primary_and_relay_absence(fixture):
    engine = Engine(fixture)
    inspect = engine.inspect

    def current_cli(command, **kwargs):
        response = inspect(command, **kwargs)
        if command[1] == "inspect" and response.returncode == 1:
            response.stderr = "error: no such object: " + command[-1] + "\n"
        return response

    engine.inspect = current_cli
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    try:
        assert provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert not engine.objects and not provider._warm_pool
        assert engine.bridge.evidence.snapshot().teardowns == () and engine.bridge.teardowns.records() == ()
        assert ["docker", "rm", CID] in engine.calls
        assert ["docker", "rm", PROXY] not in engine.calls
    finally:
        discard_sandbox_lease_manager(provider)


@pytest.mark.parametrize("present_first", [True, False])
@pytest.mark.parametrize("persistent", [False, True])
def test_auto_removal_between_reads_finishes_or_retains_original_cleanup(fixture, present_first, persistent):
    engine = Engine(fixture)
    primary = engine.objects[("container", CID)]
    primary["HostConfig"]["AutoRemove"] = True
    stale = deepcopy(primary)
    stale["State"].update(Running=False, Status="exited")
    inspect = engine.inspect
    reads = []
    inject = [True]

    def removing(command, **kwargs):
        response = inspect(command, **kwargs)
        reference = command[-1]
        if inject[0] and command[1] == "inspect" and ("container", CID) not in engine.objects and reference in (CID, primary["Name"][1:]):
            reads.append(reference)
            if (persistent or len(reads) <= 2) and (reference == CID) == present_first:
                return SimpleNamespace(returncode=0, stdout=json.dumps([stale]), stderr="")
        return response

    engine.inspect = removing
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    try:
        done = provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert done is not persistent
        assert reads[:4] == [CID, primary["Name"][1:]] * 2
        if persistent:
            (saved,) = engine.bridge.evidence.snapshot().teardowns
            assert engine.bridge.teardowns.records() == (saved,) and provider._warm_pool
            with provider._lock:
                assert provider._counted_slots_locked()[1:] == (0, 1, 0)
            assert {("network", INTERNAL), ("network", EGRESS)} <= set(engine.objects)
            assert not any(command[1] == "rm" or command[1:3] == ["network", "rm"] for command in engine.calls)
            inject[0] = False
            assert provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert not engine.objects and not provider._warm_pool
        assert engine.bridge.evidence.snapshot().teardowns == () and engine.bridge.teardowns.records() == ()
        assert ["docker", "rm", CID] not in engine.calls
        assert ["docker", "network", "rm", INTERNAL, EGRESS] in engine.calls
    finally:
        discard_sandbox_lease_manager(provider)


@pytest.mark.asyncio
async def test_primary_gone_relay_failure_restart_keeps_scope_closed_until_original_set_absent(fixture, tmp_path):
    engine = Engine(fixture)
    engine.objects[("container", CID)]["HostConfig"]["AutoRemove"] = True
    engine.fail_proxy = True
    provider, owner = engine.provider, engine.owner
    try:
        with pytest.raises(StorageHostUnqualified):
            async with provider._native_retirement_scope("alice", SLOT):
                pytest.fail("Unconfirmed paired cleanup entered backing release")
        assert ("container", CID) not in engine.objects and ("container", PROXY) in engine.objects
        (saved,) = engine.bridge.evidence.snapshot().teardowns
        assert saved.target_slot == SLOT and engine.bridge.teardowns.records() == (saved,)
        owner.close()
        restarted = _make_provider(tmp_path / "restart")
        restarted._lock = Lock()
        restarted._managed_runtime_required = True
        restarted._backend = backend(None)
        restarted._backend._runtime_runner = engine.run
        replacement_owner = PoolRuntimeOwner(owner.pool)
        replacement_owner.resolve_provider(lambda: restarted)
        try:
            engine.bridge = install(restarted, replacement_owner)
            assert engine.bridge.teardowns.records() == (saved,)
            with restarted._lock:
                assert restarted._counted_slots_locked()[3] == 1
            with pytest.raises(StorageHostUnqualified):
                async with restarted._native_retirement_scope("alice", SLOT):
                    pytest.fail("Restart forgot relay and networks after primary removal")
            assert engine.bridge.evidence.snapshot().teardowns == (saved,)
            engine.fail_proxy = False
            async with restarted._native_retirement_scope("alice", SLOT) as scope:
                await scope.prove_absent()
            assert not engine.objects and not engine.bridge.teardowns.records()
            assert engine.bridge.evidence.snapshot().teardowns == ()
        finally:
            restarted._acquire_serializer.close()
            restarted._acquire_worker_executor.shutdown(wait=True)
            replacement_owner.close()
            discard_sandbox_lease_manager(restarted)
    finally:
        discard_sandbox_lease_manager(provider)


def test_closing_owner_can_finish_canonical_cleanup_without_reopening_admission(fixture):
    engine = Engine(fixture)
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    engine.owner.mark_closing()
    try:
        assert not engine.bridge.ready
        assert provider._destroy_warm_entry("native", engine.info, reason="shutdown", still_reapable=lambda: True)
        assert not engine.objects and not engine.bridge.teardowns.records() and not provider._warm_pool
        assert not engine.bridge.ready and engine.bridge.evidence.snapshot().teardowns == ()
        with pytest.raises(StorageHostUnqualified):
            engine.bridge.require_admissible(owner_id="alice", name="new-chat")
    finally:
        discard_sandbox_lease_manager(provider)


@pytest.mark.parametrize("failure", ["publication", "terminal-sync"])
def test_closing_cleanup_failure_restores_accounting_and_can_retry(fixture, monkeypatch, failure):
    engine = Engine(fixture)
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    engine.owner.mark_closing()
    failed = []
    publish, fsync = engine.bridge.evidence.begin_teardown, os.fsync

    def publication(record):
        result = publish(record)
        if not failed:
            failed.append(True)
            raise OSError("Injected closing publication reply loss")
        return result

    def sync(fd):
        if fd == engine.bridge.evidence._directory_fd and not engine.objects and not failed:
            failed.append(True)
            raise OSError("Injected closing terminal directory sync loss")
        return fsync(fd)

    if failure == "publication":
        monkeypatch.setattr(engine.bridge.evidence, "begin_teardown", publication)
    else:
        monkeypatch.setattr(os, "fsync", sync)
    try:
        assert not provider._destroy_warm_entry("native", engine.info, reason="shutdown", still_reapable=lambda: True)
        (saved,) = engine.bridge.evidence.snapshot().teardowns
        assert failed and engine.bridge.teardowns.records() == (saved,)
        assert not engine.bridge.ready
        engine.bridge.assert_current(teardown=True)
        before = len(engine.calls)
        assert provider._destroy_warm_entry("native", engine.info, reason="shutdown", still_reapable=lambda: True)
        if failure == "terminal-sync":
            assert all("inspect" in command for command in engine.calls[before:])
        assert not engine.objects and not engine.bridge.teardowns.records() and not provider._warm_pool
        assert not engine.bridge.ready and not engine.bridge.evidence.snapshot().teardowns
    finally:
        discard_sandbox_lease_manager(provider)


@pytest.mark.parametrize("lost", ["never-installed", "owner", "daemon"])
def test_teardown_restoration_never_installs_or_bypasses_owning_proof(fixture, monkeypatch, lost):
    from deerflow.community.aio_sandbox.native_creation import NativeCreateBridge, NativeCreateHandoffs

    engine = Engine(fixture)
    engine.owner.mark_closing()
    bridge = engine.bridge
    if lost == "never-installed":
        bridge = NativeCreateBridge(
            evidence=bridge.evidence,
            handoffs=NativeCreateHandoffs(daemon_id="daemon-A", lock=engine.provider._lock),
            check_owner=bridge._check_owner,
            owner_accepts=bridge._owner_accepts,
            check_daemon=bridge._check_daemon,
        )
    elif lost == "owner":
        monkeypatch.setattr(engine.owner, "_provider", object())
    else:
        monkeypatch.setattr(bridge, "_check_daemon", Mock(side_effect=StorageHostUnqualified("Changed actual daemon")))
    with pytest.raises(StorageHostUnqualified):
        bridge.qualify(teardown=True)
    assert not bridge.ready and not engine.calls
    assert not bridge.evidence.snapshot().teardowns
    with pytest.raises(StorageHostUnqualified):
        bridge.qualify()


def test_warm_eviction_during_another_owners_acquire_retains_independent_admission(fixture, monkeypatch):
    from deerflow.community.aio_sandbox.owner_admission import OWNER_ADMISSION

    engine = Engine(fixture)
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    original = engine.local._runtime_runner
    borrower = []

    def observed(command, **kwargs):
        if "inspect" not in command:
            gate = provider._owner_admission_gate()
            current = OWNER_ADMISSION.get()
            assert current.owner_id == "alice" and current is not borrower[0]
            with provider._lock:
                assert gate.admission_current_locked(current) and gate.admission_current_locked(borrower[0])
                assert current._group is not borrower[0]._group
                assert current._group.slots == {SLOT} and borrower[0]._group.slots == {"b" * 32}
            with pytest.raises(StorageHostUnqualified):
                gate.reserve("alice", SLOT)
            with pytest.raises(StorageHostUnqualified):
                gate.reserve("bob", "b" * 32)
        return original(command, **kwargs)

    monkeypatch.setattr(engine.local, "_runtime_runner", observed)
    try:
        with provider._native_admission("bob", ("b" * 32,)):
            reference = OWNER_ADMISSION.get()
            borrower.append(reference)
            with pytest.raises(StorageHostUnqualified):
                with provider._native_admission("alice", (SLOT,)):
                    pytest.fail("Ordinary admission borrowed another owner's reference")
            assert provider._destroy_warm_entry("native", engine.info, reason="warm_eviction", still_reapable=lambda: True)
            assert OWNER_ADMISSION.get() is reference
            gate = provider._owner_admission_gate()
            with provider._lock:
                assert gate.admission_current_locked(reference)
        assert not engine.objects and not engine.bridge.teardowns.records()
    finally:
        discard_sandbox_lease_manager(provider)


@pytest.mark.parametrize("inherited", ["expired-other", "expired-same", "foreign-gate"])
def test_cleanup_refuses_expired_or_foreign_inherited_admission_without_effects(fixture, inherited):
    from deerflow.community.aio_sandbox.owner_admission import OWNER_ADMISSION, OwnerAdmissions

    engine = Engine(fixture)
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    gate = OwnerAdmissions(lock=Lock()) if inherited == "foreign-gate" else provider._owner_admission_gate()
    reference = gate.enter("alice" if inherited == "expired-same" else "bob")
    if inherited != "foreign-gate":
        gate.end(reference)
    context = OWNER_ADMISSION.set(reference)
    original = deepcopy(engine.objects)
    try:
        assert not provider._destroy_warm_entry("native", engine.info, reason="warm_eviction", still_reapable=lambda: True)
        assert OWNER_ADMISSION.get() is reference
        assert engine.objects == original and all("inspect" in command for command in engine.calls)
        assert engine.bridge.evidence.snapshot().teardowns == () and provider._warm_pool
    finally:
        OWNER_ADMISSION.reset(context)
        gate.end(reference)
        discard_sandbox_lease_manager(provider)


def test_cleanup_slot_refusal_restores_the_other_owners_live_admission(fixture):
    from deerflow.community.aio_sandbox.owner_admission import OWNER_ADMISSION

    engine = Engine(fixture)
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    gate = provider._owner_admission_gate()
    reservation = gate.reserve("charlie", SLOT)
    original = deepcopy(engine.objects)
    try:
        with provider._native_admission("bob", ("b" * 32,)):
            reference = OWNER_ADMISSION.get()
            assert not provider._destroy_warm_entry("native", engine.info, reason="warm_eviction", still_reapable=lambda: True)
            assert OWNER_ADMISSION.get() is reference
            with provider._lock:
                assert gate.admission_current_locked(reference)
            assert engine.objects == original and all("inspect" in command for command in engine.calls)
            assert engine.bridge.evidence.snapshot().teardowns == ()
    finally:
        gate.end_retirement(reservation)
        discard_sandbox_lease_manager(provider)


def test_active_owner_ordinary_partial_cleanup_recovers_after_restart_without_primary(fixture, tmp_path, monkeypatch):
    engine = Engine(fixture)
    provider, owner = engine.provider, engine.owner
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    engine.objects[("container", CID)]["HostConfig"]["AutoRemove"] = True
    engine.fail_proxy = True
    try:
        assert not provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        (saved,) = engine.bridge.evidence.snapshot().teardowns
        assert saved.target_slot is None and ("container", CID) not in engine.objects
        owner.close()
        restarted = _make_provider(tmp_path / "ordinary-restart")
        restarted._lock = Lock()
        restarted._unowned_since = {}
        restarted._managed_runtime_required = True
        restarted._backend = backend(None)
        restarted._backend._runtime_runner = engine.run
        monkeypatch.setattr(restarted._backend, "list_running", lambda: [])
        replacement_owner = PoolRuntimeOwner(owner.pool)
        replacement_owner.resolve_provider(lambda: restarted)
        try:
            engine.bridge = install(restarted, replacement_owner)
            assert not getattr(restarted, "_cleanup_pending", {}) and not restarted._warm_pool and not restarted._sandboxes
            with pytest.raises(StorageHostUnqualified):
                engine.bridge.require_admissible(owner_id="alice", name="new-chat")
            engine.fail_proxy = False
            restarted._reconcile_orphans()
            assert not engine.objects and not engine.bridge.teardowns.records()
            assert engine.bridge.evidence.snapshot().teardowns == ()
            assert not getattr(restarted, "_cleanup_pending", {}) and not restarted._warm_pool and not restarted._sandboxes
            engine.bridge.require_admissible(owner_id="alice", name="new-chat")
        finally:
            restarted._acquire_serializer.close()
            restarted._acquire_worker_executor.shutdown(wait=True)
            replacement_owner.close()
            discard_sandbox_lease_manager(restarted)
    finally:
        discard_sandbox_lease_manager(provider)


@pytest.mark.parametrize("failed", [False, True])
def test_port_reservation_is_released_only_after_complete_confirmed_cleanup(fixture, monkeypatch, failed):
    from deerflow.community.aio_sandbox import local_backend

    engine = Engine(fixture)
    engine.info.sandbox_url = "http://127.0.0.1:17932"
    engine.fail_proxy = failed
    release = Mock()
    monkeypatch.setattr(local_backend, "release_port", release)
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    try:
        assert provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True) is (not failed)
        if failed:
            release.assert_not_called()
        else:
            release.assert_called_once_with(17932)
    finally:
        discard_sandbox_lease_manager(provider)


def test_transient_failure_after_durable_completion_can_retry_exact_absence(fixture, monkeypatch):
    engine = Engine(fixture)
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    finish, qualify = engine.bridge.evidence.finish_teardown, engine.bridge.qualify
    completed, failed = [], []

    def done(record):
        finish(record)
        completed.append(record)

    def fault(**kwargs):
        if completed and not failed:
            failed.append(True)
            raise StorageHostUnqualified("Injected final publication failure")
        return qualify(**kwargs)

    monkeypatch.setattr(engine.bridge.evidence, "finish_teardown", done)
    monkeypatch.setattr(engine.bridge, "qualify", fault)
    try:
        assert not provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert completed and failed and not engine.objects
        assert engine.bridge.evidence.snapshot().teardowns == ()
        before = len(engine.calls)
        assert provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert all("inspect" in command for command in engine.calls[before:])
        assert not provider._warm_pool
    finally:
        discard_sandbox_lease_manager(provider)


def test_completed_cleanup_refuses_reappearing_members_without_publication_or_effects(fixture, monkeypatch):
    engine = Engine(fixture)
    original = deepcopy(engine.objects)
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    try:
        assert provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert engine.info.native_completion is not None and not engine.objects
        engine.objects.update(original)
        provider._warm_pool["native"] = (engine.info, 0)
        provider._warm_pool_identity["native"] = engine.info.owner
        publish = Mock(wraps=engine.bridge.evidence.begin_teardown)
        monkeypatch.setattr(engine.bridge.evidence, "begin_teardown", publish)
        before = len(engine.calls)
        assert not provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        publish.assert_not_called()
        assert all("inspect" in command for command in engine.calls[before:])
        assert engine.objects == original and provider._warm_pool
        assert engine.bridge.evidence.snapshot().teardowns == () and engine.bridge.teardowns.records() == ()
    finally:
        discard_sandbox_lease_manager(provider)


def test_previously_qualified_open_primary_can_cleanup_after_auto_removal(fixture):
    engine = Engine(fixture)
    primary = engine.objects[("container", CID)]
    primary["Config"]["Labels"]["deerflow.network_mode"] = "open"
    primary["Config"]["Labels"].pop("deerflow.network_policy_digest")
    engine.provider._assert_managed_container(engine.info)
    assert engine.info.native_container is not None and engine.info.native_container.network_mode == "open"
    engine.objects.clear()
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    try:
        assert provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert not provider._warm_pool and engine.bridge.evidence.snapshot().teardowns == ()
    finally:
        discard_sandbox_lease_manager(provider)


@pytest.mark.asyncio
@pytest.mark.parametrize("shares_target", [False, True])
async def test_other_owner_pending_shared_companion_does_not_become_a_retirement_target(fixture, shares_target):
    engine = Engine(fixture)
    company, bob_slot = "b" * 32, "a" * 32 if shares_target else "3" * 32
    engine.objects[("container", CID)]["Config"]["Labels"]["hartmesh.storage.space." + company] = "1"
    engine.info.native_slots = (SLOT, company)
    engine.bridge.begin(
        name="bob-pending",
        labels={
            "deerflow.owner_user_id": "bob",
            "deerflow.thread_id": "bob-thread",
            "deerflow.sandbox_id": "bob-native",
            "deerflow.role": "sandbox",
            "hartmesh.chat.storage": "on",
            "hartmesh.storage.space." + company: "1",
            "hartmesh.storage.space." + bob_slot: "1",
        },
    )
    try:
        if shares_target:
            with pytest.raises(StorageHostUnqualified):
                async with engine.provider._native_retirement_scope("alice", SLOT):
                    pytest.fail("Pending foreign writer on target slot was ignored")
            assert ("container", CID) in engine.objects and not engine.bridge.evidence.snapshot().teardowns
        else:
            async with engine.provider._native_retirement_scope("alice", SLOT) as scope:
                await scope.prove_absent()
            assert not engine.objects
        assert engine.bridge.handoffs.pending_for(owner_id="bob")
    finally:
        discard_sandbox_lease_manager(engine.provider)


def test_record_resource_order_does_not_change_safe_cleanup_order(fixture):
    engine = Engine(fixture)
    reader, primary, actual, _objects, _calls = topology()
    original = capture(reader, primary, actual)
    saved = replace(original, target_slot=None, resources=(original.resources[2], original.resources[1], original.resources[0]))
    engine.bridge.evidence.begin_teardown(saved)
    engine.bridge.qualify()
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    try:
        assert provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert not engine.objects
        assert engine.calls.index(["docker", "stop", "-t", "0", CID, PROXY]) < engine.calls.index(["docker", "network", "rm", INTERNAL, EGRESS])
    finally:
        discard_sandbox_lease_manager(provider)


def test_failed_journal_publication_sends_zero_destructive_commands(fixture, monkeypatch):
    engine = Engine(fixture)
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner

    def fail(_raw):
        raise OSError("Injected durable publication failure")

    monkeypatch.setattr(engine.bridge.evidence, "_write_stage", fail)
    try:
        assert not provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert all("inspect" in command for command in engine.calls)
        assert len(engine.objects) == 4 and provider._warm_pool["native"][0] is engine.info
    finally:
        discard_sandbox_lease_manager(provider)


@pytest.mark.asyncio
async def test_failed_terminal_sync_retains_accounting_and_retries_without_republication(fixture, monkeypatch):
    engine = Engine(fixture)
    fsync = os.fsync
    failed = []

    def fault(fd):
        if fd == engine.bridge.evidence._directory_fd and not engine.objects and not failed:
            failed.append(True)
            raise OSError("Injected terminal directory sync failure")
        return fsync(fd)

    monkeypatch.setattr(os, "fsync", fault)
    try:
        with pytest.raises(StorageHostUnqualified):
            async with engine.provider._native_retirement_scope("alice", SLOT):
                pytest.fail("Unsynced terminal evidence released its backing")
        assert failed and not engine.objects
        (saved,) = engine.bridge.evidence.snapshot().teardowns
        assert engine.bridge.teardowns.records() == (saved,)
        before = len(engine.calls)
        async with engine.provider._native_retirement_scope("alice", SLOT) as scope:
            await scope.prove_absent()
        assert not engine.bridge.evidence.snapshot().teardowns and not engine.bridge.teardowns.records()
        assert all("inspect" in command or command[1] == "ps" for command in engine.calls[before:])
    finally:
        discard_sandbox_lease_manager(engine.provider)


def test_copied_destructive_context_expires_before_a_later_backend_call(fixture, monkeypatch):
    from deerflow.community.aio_sandbox.native_teardown_execution import current_cleanup

    engine = Engine(fixture)
    provider = engine.provider
    provider._warm_pool["native"] = (engine.info, 0)
    provider._warm_pool_identity["native"] = engine.info.owner
    destroy = engine.local.destroy
    copied = []

    def capture_context(info):
        assert current_cleanup(engine.local, info) is not None
        copied.append(copy_context())
        return destroy(info)

    monkeypatch.setattr(engine.local, "destroy", capture_context)
    try:
        assert provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        before = len(engine.calls)
        assert copied[0].run(current_cleanup, engine.local, engine.info) is None
        outcome, _error = copied[0].run(provider._backend_destroy, engine.info)
        assert outcome.value == "unknown" and len(engine.calls) == before
    finally:
        discard_sandbox_lease_manager(provider)


@pytest.mark.asyncio
async def test_two_interrupted_sets_complete_individually_and_restart_never_resurrects_first(fixture, tmp_path):
    engine = Engine(fixture)
    second_ids = {CID: "7" * 64, PROXY: "6" * 64, INTERNAL: "3" * 64, EGRESS: "4" * 64}
    for (kind, _identity), entry in list(engine.objects.items()):
        raw = json.dumps(entry)
        for original, changed in second_ids.items():
            raw = raw.replace(original, changed)
        for original, changed in (
            ("foreign-prefix-native", "second-native"),
            ("retained-proxy", "second-proxy"),
            ("retained-internal", "second-internal"),
            ("retained-egress", "second-egress"),
            ('"native"', '"native2"'),
            ('"chat"', '"chat2"'),
        ):
            raw = raw.replace(original, changed)
        second = json.loads(raw)
        engine.objects[(kind, second["Id"])] = second
    engine.allowed_containers.update((second_ids[CID], second_ids[PROXY]))
    engine.allowed_networks.update((second_ids[INTERNAL], second_ids[EGRESS]))
    engine.expected_sets[second_ids[CID]] = {second_ids[PROXY], second_ids[INTERNAL], second_ids[EGRESS]}
    records = []
    for index, identity in enumerate((CID, second_ids[CID])):
        primary = engine.objects[("container", identity)]
        actual = _native_inspection(primary, identity, "daemon-A", slot_id=SLOT)
        saved = capture(NativeResourceSet(SimpleNamespace(_run=engine.inspect)), primary, actual)
        saved = replace(saved, id=("e" if index == 0 else "b") * 32)
        records.append(engine.bridge.evidence.begin_teardown(saved))
    engine.bridge.qualify()
    engine.fail_proxy_id, engine.fail_proxy = second_ids[PROXY], True
    replacement_owner = restarted = None
    try:
        with pytest.raises(StorageHostUnqualified):
            async with engine.provider._native_retirement_scope("alice", SLOT):
                pytest.fail("Second unresolved set released the backing after first completed")
        assert ("container", CID) not in engine.objects and ("container", PROXY) not in engine.objects
        assert engine.bridge.evidence.snapshot().teardowns == (records[1],)
        assert engine.bridge.teardowns.records() == (records[1],)
        engine.owner.close()
        restarted = _make_provider(tmp_path / "second-restart")
        restarted._lock = Lock()
        restarted._managed_runtime_required = True
        restarted._backend = backend(None)
        restarted._backend._runtime_runner = engine.run
        replacement_owner = PoolRuntimeOwner(engine.owner.pool)
        replacement_owner.resolve_provider(lambda: restarted)
        engine.bridge = install(restarted, replacement_owner)
        assert engine.bridge.teardowns.records() == (records[1],)
        engine.fail_proxy = False
        async with restarted._native_retirement_scope("alice", SLOT) as scope:
            await scope.prove_absent()
        assert not engine.objects and not engine.bridge.evidence.snapshot().teardowns
        assert not engine.bridge.teardowns.records()
    finally:
        if restarted is not None:
            restarted._acquire_serializer.close()
            restarted._acquire_worker_executor.shutdown(wait=True)
            discard_sandbox_lease_manager(restarted)
        if replacement_owner is not None:
            replacement_owner.close()
        discard_sandbox_lease_manager(engine.provider)


def daemon_reports(engine, status, *, reads=None):
    """After stop, an auto-removed primary answers inspect with `status` until `reads` runs out."""
    primary = engine.objects[("container", CID)]
    primary["HostConfig"]["AutoRemove"] = True
    view = deepcopy(primary)
    view["State"].update(Running=False, Status=status)
    for link in view["NetworkSettings"]["Networks"].values():
        link.update(NetworkID="", EndpointID="")
    inspect, name, budget = engine.inspect, primary["Name"][1:], [reads]

    def reported(command, **kwargs):
        if command[1] == "inspect" and command[-1] in (CID, name) and ("container", CID) not in engine.objects and (budget[0] is None or budget[0] > 0):
            if budget[0] is not None:
                budget[0] -= 1
            return SimpleNamespace(returncode=0, stdout=json.dumps([view]), stderr="")
        return inspect(command, **kwargs)

    engine.inspect = reported
    return budget


def park(engine):
    engine.provider._warm_pool["native"] = (engine.info, 0)
    engine.provider._warm_pool_identity["native"] = engine.info.owner


def effects(engine):
    return [command for command in engine.calls if "inspect" not in command and command[1] != "ps"]


@pytest.mark.parametrize("auto_remove", [True, False])
def test_every_command_of_a_teardown_follows_a_fresh_proof_of_the_whole_set(fixture, auto_remove):
    engine = Engine(fixture)
    provider = engine.provider
    finish = engine.bridge.evidence.finish_teardown
    engine.bridge.evidence.finish_teardown = lambda *args, **kwargs: (engine.calls.append(["docker", "record finished"]), finish(*args, **kwargs))[1]
    engine.objects[("container", CID)]["HostConfig"]["AutoRemove"] = auto_remove
    park(engine)
    try:
        assert provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        done = effects(engine)
        removal = [] if auto_remove else [["docker", "rm", CID]]
        assert done == [["docker", "stop", "-t", "0", CID, PROXY], *removal, ["docker", "network", "rm", INTERNAL, EGRESS], ["docker", "record finished"]]
        begin = 0
        for effect in done:
            end = engine.calls.index(effect)
            assert {CID, PROXY, INTERNAL, EGRESS} <= {command[-1] for command in engine.calls[begin:end]}
            begin = end + 1
    finally:
        discard_sandbox_lease_manager(provider)


@pytest.mark.parametrize("kind", ["container", "network"])
@pytest.mark.parametrize("spared", [0, 1])
@pytest.mark.parametrize("how", ["refused", "timeout"])
def test_half_an_effect_keeps_the_record_and_a_retry_takes_the_rest(fixture, kind, spared, how):
    engine = Engine(fixture)
    provider = engine.provider
    run = engine.local._runtime_runner
    pair = [CID, PROXY] if kind == "container" else [INTERNAL, EGRESS]
    kept, taken = pair[spared], pair[1 - spared]
    engine.objects[("container", CID)]["HostConfig"]["AutoRemove"] = True
    failed = []

    def half(command, **kwargs):
        if kept not in command or "inspect" in command or failed:
            return run(command, **kwargs)
        failed.append(command)
        run([word for word in command if word != kept], **kwargs)
        if how == "timeout":
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        if kwargs.get("check"):
            raise subprocess.CalledProcessError(1, command, "", "Docker refused one")
        return SimpleNamespace(returncode=1, stdout="", stderr="Docker refused one")

    engine.local._runtime_runner = half
    park(engine)
    try:
        assert not provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert failed[0][-2:] == pair and (kind, kept) in engine.objects and (kind, taken) not in engine.objects
        (saved,) = engine.bridge.evidence.snapshot().teardowns
        assert engine.bridge.teardowns.records() == (saved,) and provider._warm_pool
        if kind == "container":
            assert {("network", INTERNAL), ("network", EGRESS)} <= set(engine.objects)
            assert not any("rm" in command for command in engine.calls), "Nothing is removed while a member still runs"
        engine.calls.clear()
        assert provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert not engine.objects and engine.bridge.evidence.snapshot().teardowns == ()
        assert not any(taken in command for command in effects(engine)), "Nothing is done to a member that is gone"
    finally:
        discard_sandbox_lease_manager(provider)


def test_a_replaced_relay_stops_the_whole_teardown(fixture):
    engine = Engine(fixture)
    provider = engine.provider
    begin = engine.bridge.evidence.begin_teardown

    def replaced(record):
        saved = begin(record)
        engine.objects[("container", PROXY)]["Created"] = "2020-01-01T00:00:00Z"
        return saved

    engine.bridge.evidence.begin_teardown = replaced
    park(engine)
    try:
        assert not provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert effects(engine) == [] and len(engine.bridge.evidence.snapshot().teardowns) == 1
    finally:
        discard_sandbox_lease_manager(provider)


def test_teardown_waits_out_a_stopped_primary_the_daemon_is_still_removing(fixture):
    engine = Engine(fixture)
    provider = engine.provider
    daemon_reports(engine, "removing", reads=6)
    park(engine)
    try:
        assert provider._destroy_warm_entry("native", engine.info, reason="shutdown", still_reapable=lambda: True)
        assert not engine.objects and engine.bridge.evidence.snapshot().teardowns == (), "A set left half removed keeps its slot and refuses its owner's next sandbox"
        assert ["docker", "rm", CID] not in engine.calls
    finally:
        discard_sandbox_lease_manager(provider)


@pytest.mark.parametrize(("after", "waits"), [("gone", True), ("exited", True), ("removing", True), ("removing", False)])
def test_a_removal_refused_because_docker_began_its_own_needs_fresh_absence(fixture, after, waits):
    """The stopped primary reads `exited`, then Docker begins the `--rm` removal before our `docker rm`.

    Only cleanup nobody waits for asks again, and for about two seconds at most.
    """
    from contextlib import nullcontext

    from deerflow.community.aio_sandbox.native_teardown_execution import removal_wait

    engine = Engine(fixture)
    provider = engine.provider
    primary = engine.objects[("container", CID)]
    view = deepcopy(primary)
    view["HostConfig"]["AutoRemove"] = True
    for link in view["NetworkSettings"]["Networks"].values():
        link.update(NetworkID="", EndpointID="")
    view["State"].update(Running=False, Status="exited")
    run, inspect, name, reads = engine.local._runtime_runner, engine.inspect, primary["Name"][1:], [None]
    primary["HostConfig"]["AutoRemove"] = True

    def reported(command, **kwargs):
        if command[1] == "inspect" and command[-1] in (CID, name) and ("container", CID) not in engine.objects:
            if reads[0] is None or reads[0] > 0:
                reads[0] = reads[0] if reads[0] is None else reads[0] - 1
                return SimpleNamespace(returncode=0, stdout=json.dumps([view]), stderr="")
            if after == "exited":
                return SimpleNamespace(returncode=0, stdout=json.dumps([{**view, "State": {**view["State"], "Status": "exited"}}]), stderr="")
        return inspect(command, **kwargs)

    def refused(command, **kwargs):
        if command == ["docker", "rm", CID]:
            engine.calls.append(command)
            view["State"]["Status"], reads[0] = "removing", None if after == "removing" else 2
            return SimpleNamespace(returncode=1, stdout="", stderr="Error response from daemon: removal of container " + CID + " is already in progress")
        return run(command, **kwargs)

    engine.inspect, engine.local._runtime_runner = reported, refused
    park(engine)
    started = time.monotonic()
    try:
        with removal_wait(lambda: False) if waits else nullcontext():
            assert provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True) is (after == "gone")
        assert time.monotonic() - started < (3.0 if waits else 0.4)
        assert engine.calls.count(["docker", "rm", CID]) == 1
        if after == "gone":
            assert not engine.objects and engine.bridge.evidence.snapshot().teardowns == ()
        else:
            assert {("network", INTERNAL), ("network", EGRESS)} <= set(engine.objects) and len(engine.bridge.evidence.snapshot().teardowns) == 1
    finally:
        discard_sandbox_lease_manager(provider)


def test_a_removal_that_never_ends_keeps_the_record(fixture, monkeypatch):
    real_init = NativeResourceSet.__init__

    def short_budget(self, backend, *, guard=None):
        real_init(self, backend, guard=guard)
        self.deadline = time.monotonic() + 0.2

    monkeypatch.setattr(NativeResourceSet, "__init__", short_budget)
    engine = Engine(fixture)
    provider = engine.provider
    budget = daemon_reports(engine, "removing")
    park(engine)
    try:
        assert not provider._destroy_warm_entry("native", engine.info, reason="shutdown", still_reapable=lambda: True)
        assert {("network", INTERNAL), ("network", EGRESS)} <= set(engine.objects) and len(engine.bridge.evidence.snapshot().teardowns) == 1
        budget[0] = 0
    finally:
        discard_sandbox_lease_manager(provider)


def test_a_dead_primary_is_removed_so_its_slot_comes_back(fixture):
    engine = Engine(fixture)
    provider = engine.provider
    primary = engine.objects[("container", CID)]
    primary["State"].update(Running=False, Status="dead")
    for link in primary["NetworkSettings"]["Networks"].values():
        link.update(NetworkID="", EndpointID="")
    for network in engine.allowed_networks:
        engine.objects[("network", network)]["Containers"].pop(CID, None)
    park(engine)
    try:
        assert provider._destroy_warm_entry("native", engine.info, reason="cleanup_retry", still_reapable=lambda: True)
        assert not engine.objects and ["docker", "rm", CID] in engine.calls
        assert engine.bridge.evidence.snapshot().teardowns == ()
    finally:
        discard_sandbox_lease_manager(provider)


def test_shutdown_keeps_the_marker_of_a_stop_still_running(fixture):
    engine = Engine(fixture)
    provider = engine.provider
    park(engine)
    store = provider._ownership
    assert provider._reserve_local_teardown("native", lambda: True)  # Another thread, past its reservation, with its stop running.
    assert store.claim("native", for_destroy=True)
    at_close = []
    close = store.close

    def observed_close():
        at_close.append(store.owner("native"))
        close()

    store.close = observed_close
    try:
        # Retryable shutdown (upstream, adopted): the set it could not stop is
        # kept for a retry and the store stays open; the marker must survive.
        with pytest.raises(RuntimeError, match="retry shutdown"):
            provider.shutdown()
        assert at_close == []
        assert store.owner("native") == store.owner_id, "A peer must not be handed a container whose stop is running"
    finally:
        discard_sandbox_lease_manager(provider)


def test_shutdown_lets_go_of_a_set_it_could_not_finish(fixture):
    engine = Engine(fixture)
    provider = engine.provider
    budget = daemon_reports(engine, "removing")
    park(engine)
    store = provider._ownership
    at_close = []
    close = store.close

    def observed_close():
        at_close.append(store.owner("native"))  # The memory store clears here; Redis keeps the key for its TTL.
        close()

    store.close = observed_close
    try:
        real_init = NativeResourceSet.__init__

        def short_budget(self, backend, *, guard=None):
            real_init(self, backend, guard=guard)
            self.deadline = time.monotonic() + 0.2

        NativeResourceSet.__init__ = short_budget
        try:
            # Retryable shutdown keeps the unfinished set for a retry, but its
            # lease is let go so the next Gateway can recover it at once.
            with pytest.raises(RuntimeError, match="retry shutdown"):
                provider.shutdown()
        finally:
            NativeResourceSet.__init__ = real_init
        assert "native" in provider._warm_pool
        assert at_close == []
        assert store.owner("native") is None, "A lease left behind refuses the next Gateway's recovery until its TTL"
        budget[0] = 0
    finally:
        discard_sandbox_lease_manager(provider)


def test_a_stopped_primary_outlives_a_refused_relay_stop_and_the_retry_finishes_the_set(fixture):
    engine = Engine(fixture)
    provider, run, refused = engine.provider, engine.local._runtime_runner, [True]

    def relay_refused(command, **kwargs):
        if refused and command[1] == "stop":
            refused.clear()
            run([word for word in command if word != PROXY], **kwargs)
            raise subprocess.CalledProcessError(1, command, stderr="Docker refused one")
        return run(command, **kwargs)

    engine.local._runtime_runner = relay_refused
    park(engine)
    try:
        assert not provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert not engine.objects[("container", CID)]["State"]["Running"] and engine.objects[("container", PROXY)]["State"]["Running"]
        assert len(engine.bridge.evidence.snapshot().teardowns) == 1
        engine.calls.clear()
        assert provider._destroy_warm_entry("native", engine.info, reason="cleanup_retry", still_reapable=lambda: True)
        # Only what still runs is stopped again.
        assert effects(engine) == [["docker", "stop", "-t", "0", PROXY], ["docker", "rm", CID], ["docker", "network", "rm", INTERNAL, EGRESS]]
        assert not engine.objects and engine.bridge.evidence.snapshot().teardowns == ()
    finally:
        discard_sandbox_lease_manager(provider)


def test_a_network_that_still_has_a_member_is_not_asked_to_be_removed(fixture):
    engine = Engine(fixture)
    provider, run = engine.provider, engine.local._runtime_runner
    # An exited primary whose endpoint Docker still lists, and whose removal it reports without doing.
    engine.objects[("container", CID)]["State"].update(Running=False, Status="exited")

    def reports_removed(command, **kwargs):
        if command == ["docker", "rm", CID]:
            engine.calls.append(command)
            return SimpleNamespace(returncode=0, stdout=CID, stderr="")
        return run(command, **kwargs)

    engine.local._runtime_runner = reports_removed
    park(engine)
    try:
        assert not provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert effects(engine) == [["docker", "stop", "-t", "0", PROXY], ["docker", "rm", CID]]
        assert len(engine.bridge.evidence.snapshot().teardowns) == 1
    finally:
        discard_sandbox_lease_manager(provider)


def test_a_failed_network_removal_is_not_taken_as_done_even_when_the_networks_are_gone(fixture):
    engine = Engine(fixture)
    provider, run = engine.provider, engine.local._runtime_runner

    def fails_late(command, **kwargs):
        reply = run(command, **kwargs)
        if command[1:3] == ["network", "rm"]:
            return SimpleNamespace(returncode=1, stdout="", stderr="Docker reported a failure")
        return reply

    engine.local._runtime_runner = fails_late
    park(engine)
    try:
        assert not provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert not engine.objects and len(engine.bridge.evidence.snapshot().teardowns) == 1
        assert provider._destroy_warm_entry("native", engine.info, reason="cleanup_retry", still_reapable=lambda: True)
        assert engine.bridge.evidence.snapshot().teardowns == ()
    finally:
        discard_sandbox_lease_manager(provider)


@pytest.mark.parametrize("before", ["stop", "network rm"])
def test_a_cleanup_that_expires_right_after_its_proof_issues_no_further_command(fixture, monkeypatch, before):
    from deerflow.community.aio_sandbox import native_teardown_execution

    engine = Engine(fixture)
    provider, qualify, expired = engine.provider, NativeResourceSet.qualify, []

    def expiring(reader, record, **kwargs):
        entries = qualify(reader, record, **kwargs)
        due = before == "stop" or entries[("container", CID)] is None and entries[("container", PROXY)] is None
        if not expired and due and engine.bridge.evidence.snapshot().teardowns:
            expired.append(len(effects(engine)))
            native_teardown_execution._CLEANUP.get().active = False
        return entries

    monkeypatch.setattr(NativeResourceSet, "qualify", expiring)
    park(engine)
    try:
        assert not provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert expired == [len(effects(engine))]
        assert (expired == [0]) == (before == "stop")
        assert ("network", INTERNAL) in engine.objects and len(engine.bridge.evidence.snapshot().teardowns) == 1
    finally:
        discard_sandbox_lease_manager(provider)


@pytest.mark.parametrize("stopped_by_us", [True, False])
def test_only_the_cleanup_that_stopped_a_primary_waits_for_its_refused_removal(fixture, monkeypatch, stopped_by_us):
    from deerflow.community.aio_sandbox import native_teardown_execution
    from deerflow.community.aio_sandbox.native_teardown_execution import removal_wait

    engine = Engine(fixture)
    provider, run = engine.provider, engine.local._runtime_runner
    if not stopped_by_us:
        engine.effect(["docker", "stop"], CID)
    waited = []

    def removal_finished(*args, first_stop):
        waited.append(first_stop)
        return False

    def refused(command, **kwargs):
        if command == ["docker", "rm", CID]:
            return SimpleNamespace(returncode=1, stdout="", stderr="Docker refused")
        return run(command, **kwargs)

    monkeypatch.setattr(native_teardown_execution, "removal_finished", removal_finished)
    engine.local._runtime_runner = refused
    park(engine)
    try:
        with removal_wait(lambda: False):
            assert not provider._destroy_warm_entry("native", engine.info, reason="idle_timeout", still_reapable=lambda: True)
        assert waited == [stopped_by_us]
    finally:
        discard_sandbox_lease_manager(provider)
