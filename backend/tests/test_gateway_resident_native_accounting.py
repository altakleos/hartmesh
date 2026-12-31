"""Gateway census proof uses retained native identities, with fake Docker only."""

import json
import subprocess
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_bootstrap_primary_inventory import setup
from test_native_create_provider import fixture as fixture
from test_native_slot_inventory import CID, SLOT

from deerflow.agent_instances.residents import ResidentRegistry
from deerflow.runtime.runs.manager import RunManager
from deerflow.sandbox.admission import ProviderAdmission
from deerflow.sandbox.exceptions import SandboxRuntimeAdmissionError
from deerflow.spaces.docker import StorageHostUnqualified
from deerflow.spaces.runtime_owner import StorageRuntimeUnavailable


def runtime(fixture):
    from app.gateway.resident_runtime import ResidentRuntime

    local, _bridge, calls = setup(fixture)
    original_run = local._runtime_runner

    def complete_census(command, **kwargs):
        if command[1:3] == ["network", "ls"] or "label=deerflow.role=resident" in command:
            calls.append(command)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if command[1] == "ps" and any(selector in command for selector in ("label=deerflow.sandbox_id", "label=deerflow.role=network-proxy", "name=^/deer-flow-netproxy-")):
            calls.append(command)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return original_run(command, **kwargs)

    local._runtime_runner = complete_census
    provider, _owner = fixture
    admission = ProviderAdmission()
    provider._bind_runtime_admission(admission)
    files = SimpleNamespace(catalog=SimpleNamespace(volumes={SLOT: SimpleNamespace(mount_path="/pool/slot", image_path="/pool/image")}), registry=SimpleNamespace(_sf=None))
    app = SimpleNamespace(state=SimpleNamespace(storage_spaces=files, agent_instances=SimpleNamespace(_sf=None), run_store=SimpleNamespace(list_inflight=AsyncMock(return_value=[]))))
    residents = ResidentRegistry(
        attachments=SimpleNamespace(on_contained=None, provider=SimpleNamespace(bootstrap_residents=lambda **_kwargs: (), readonly_roots=AsyncMock(return_value=()), _configured_mounts=())),
        provider=provider,
        run_manager=RunManager(),
        settle=AsyncMock(return_value=[]),
        owner_of=AsyncMock(return_value=None),
        replicas=3,
        idle_timeout=60,
    )
    host = ResidentRuntime(app, registry=residents, admission=admission, entered=0)
    return host, provider, admission, local, calls


@pytest.mark.anyio
async def test_gateway_native_proof_retains_actual_parked_identity_and_no_sdk(fixture):
    host, provider, admission, _local, calls = runtime(fixture)
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        proof = await host.account_native(permit)
        provider.external_changed(lambda: proof.require_current_locked(provider, permit))
        assert provider._warm_pool["native"][0].container_id == CID
        assert provider._warm_pool["native"][0]._bootstrap_accounting_only
        assert not provider._sandboxes
        assert all(command[1] in {"ps", "inspect", "network"} for command in calls)
    finally:
        provider._end_bootstrap_accounting(permit)


@pytest.mark.anyio
async def test_untracked_resident_cannot_publish_a_false_empty_baseline(fixture):
    from deerflow.spaces.docker import ResidentPrimary

    host, provider, admission, _local, _calls = runtime(fixture)
    host.attachments.provider.bootstrap_residents = lambda **_kwargs: (ResidentPrimary("d" * 64, "hartmesh-space-" + "e" * 32, "2026-10-01T12:00:00Z", "e" * 32, "daemon-A", (SLOT,), (("/pool/slot/data", "/mnt/spaces/home", True),)),)
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        with pytest.raises(StorageRuntimeUnavailable):
            await host.account_native(permit)
        with pytest.raises(SandboxRuntimeAdmissionError):
            admission.require(provider)
    finally:
        provider._end_bootstrap_accounting(permit)


def with_relay(local, *, sandbox_id="orphan", mounts=(), labels=None, proxy="f" * 64, name="orphan-proxy", created="2026-10-01T12:00:00Z", removal=0):
    """One more relay the census finds, by default with no primary and no record behind it."""
    original = local._runtime_runner
    local.removed = getattr(local, "removed", [])
    entry = {
        "Id": proxy,
        "Name": "/" + name,
        "Created": created,
        "Mounts": list(mounts),
        "HostConfig": {"Privileged": False, "CapDrop": ["ALL"], "SecurityOpt": ["no-new-privileges"], "PidMode": "", "IpcMode": "private", "RestartPolicy": {"Name": "no"}},
        "Config": {"Labels": {"deerflow.role": "network-proxy", "deerflow.sandbox_id": sandbox_id, "deerflow.network_mode": "allowlist", "deerflow.network_policy_digest": "8" * 64, **(labels or {})}},
    }

    def run(command, **kwargs):
        if command[1] == "ps" and "label=deerflow.sandbox_id" in command:
            return SimpleNamespace(returncode=0, stdout="\n".join(filter(None, (original(command, **kwargs).stdout, proxy))), stderr="")
        if command[1:3] == ["inspect", proxy]:
            return SimpleNamespace(returncode=0, stdout=json.dumps([entry]), stderr="")
        if command[1:4] == ["rm", "--force", proxy]:
            local.removed.append(proxy)
            if isinstance(removal, Exception):
                raise removal
            return SimpleNamespace(returncode=removal, stdout="", stderr="")
        return original(command, **kwargs)

    local._runtime_runner = run


@pytest.mark.anyio
async def test_a_leftover_with_no_primary_goes_and_refuses_nobody(fixture, caplog):
    host, provider, admission, local, _calls = runtime(fixture)
    with_relay(local)
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        with caplog.at_level("WARNING"):
            proof = await host.account_native(permit)
        provider.external_changed(lambda: proof.require_current_locked(provider, permit))
    finally:
        provider._end_bootstrap_accounting(permit)
    assert local.removed == ["f" * 64]
    (message,) = [record.getMessage() for record in caplog.records if "no sandbox" in record.getMessage()]
    assert "orphan-proxy" in message and "removed 1" in message


@pytest.mark.anyio
async def test_a_leftover_on_a_running_gateway_stays_and_refuses_nobody(fixture, caplog):
    """A resident that took its slot before admission closed could still be building this set."""
    host, provider, admission, local, _calls = runtime(fixture)
    with_relay(local)
    admission.open(provider)
    admission.close()
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        with caplog.at_level("WARNING"):
            proof = await host.account_native(permit)
        provider.external_changed(lambda: proof.require_current_locked(provider, permit))
    finally:
        provider._end_bootstrap_accounting(permit)
    assert local.removed == []
    (message,) = [record.getMessage() for record in caplog.records if "no sandbox" in record.getMessage()]
    assert "orphan-proxy" in message and "removed 0" in message


@pytest.mark.anyio
async def test_a_leftover_waits_for_a_durable_run_and_goes_before_the_gateway_opens(fixture):
    """A crash leaves both, and reconciliation can clear the run before publication."""
    host, provider, admission, local, _calls = runtime(fixture)
    with_relay(local)
    host.inventory_runs = AsyncMock(side_effect=lambda: setattr(host, "foreign_run_blocks", frozenset({"run"})))
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        proof = await host.account_native(permit)
        assert local.removed == []
        host.foreign_run_blocks = frozenset()
        with pytest.raises(StorageRuntimeUnavailable, match="Durable inflight"):
            provider.external_changed(lambda: proof.require_current_locked(provider, permit))
        host.inventory_runs = AsyncMock()
        proof = await host.account_native(permit)
        provider.external_changed(lambda: proof.require_current_locked(provider, permit))
    finally:
        provider._end_bootstrap_accounting(permit)
    assert local.removed == ["f" * 64]


@pytest.mark.anyio
async def test_a_producer_that_appears_during_the_census_keeps_its_set(fixture):
    """Work activation can reach the gate without admission, so capture must come before removal."""
    host, provider, admission, local, _calls = runtime(fixture)
    gate, tokens, original = provider._owner_admission_gate(), [], local._runtime_runner

    def run(command, **kwargs):
        if command[1] == "ps" and "label=deerflow.sandbox_id" in command and not tokens:
            tokens.append(gate.enter("resident:" + "e" * 32))
        return original(command, **kwargs)

    local._runtime_runner = run
    with_relay(local, sandbox_id="e" * 32)
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        with pytest.raises(StorageRuntimeUnavailable, match="not completely drained"):
            await host.account_native(permit)
    finally:
        provider._end_bootstrap_accounting(permit)
        gate.end(tokens[0])
    assert local.removed == []


@pytest.mark.anyio
async def test_a_census_that_cannot_finish_removes_nothing(fixture):
    host, provider, admission, local, _calls = runtime(fixture)
    with_relay(local)
    provider._adoptable_after_grace = lambda *_args: False
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        with pytest.raises(StorageHostUnqualified, match="live owner"):
            await host.account_native(permit)
    finally:
        provider._end_bootstrap_accounting(permit)
    assert local.removed == []


@pytest.mark.anyio
async def test_the_removal_stops_with_the_runtime(fixture, monkeypatch):
    from deerflow.community.aio_sandbox import native_teardown_execution

    host, provider, admission, local, _calls = runtime(fixture)
    with_relay(local)
    guards = []
    monkeypatch.setattr(native_teardown_execution, "remove_leftovers", lambda reader, items: guards.append(reader.guard) or ())
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        await host.account_native(permit)
    finally:
        provider._end_bootstrap_accounting(permit)
    assert guards == [provider._native_creation.assert_current]


@pytest.mark.anyio
@pytest.mark.parametrize("removal", [1, subprocess.TimeoutExpired("docker", 15), OSError("Docker went away")], ids=["refused", "timed-out", "unreachable"])
async def test_a_leftover_that_will_not_go_still_refuses_nobody(fixture, caplog, removal):
    host, provider, admission, local, _calls = runtime(fixture)
    with_relay(local, removal=removal)
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        with caplog.at_level("WARNING"):
            proof = await host.account_native(permit)
        provider.external_changed(lambda: proof.require_current_locked(provider, permit))
    finally:
        provider._end_bootstrap_accounting(permit)
    (message,) = [record.getMessage() for record in caplog.records if "no sandbox" in record.getMessage()]
    assert "removed 0" in message


@pytest.mark.anyio
@pytest.mark.parametrize("prefix", ["current", "older"])
async def test_a_set_beside_a_pending_record_stays_and_refuses_only_that_account(fixture, prefix):
    host, provider, admission, local, _calls = runtime(fixture)
    bridge = provider._native_creation
    local._container_prefix = "current"
    bridge.evidence.begin(owner_id="alice", thread_id="chat", name=f"{prefix}-orphan", slots=(SLOT,))
    bridge.qualify()
    with_relay(local)
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        await host.account_native(permit)
    finally:
        provider._end_bootstrap_accounting(permit)
    assert local.removed == []
    with pytest.raises(StorageHostUnqualified):
        bridge.require_admissible(name="current-other", owner_id="alice")
    bridge.require_admissible(name="current-other", owner_id="bob")


@pytest.mark.anyio
async def test_a_writer_beside_a_pending_record_still_closes_admission(fixture):
    host, provider, admission, local, _calls = runtime(fixture)
    bridge = provider._native_creation
    bridge.evidence.begin(owner_id="alice", thread_id="chat", name="current-orphan", slots=(SLOT,))
    bridge.qualify()
    with_relay(local, mounts=[{"Type": "bind", "Source": "/pool/slot", "Destination": "/data", "RW": True}])
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        with pytest.raises(StorageHostUnqualified, match="host storage mount"):
            await host.account_native(permit)
    finally:
        provider._end_bootstrap_accounting(permit)
    assert local.removed == []


@pytest.mark.anyio
async def test_a_set_under_a_workspace_claim_stays(fixture):
    host, provider, admission, local, _calls = runtime(fixture)
    with_relay(local)
    host.registry.retained["orphan"] = SimpleNamespace(container_id="c" * 64, host_id="daemon-A", resources=())
    host.recover_originals = AsyncMock(return_value=[])

    @asynccontextmanager
    async def session():
        yield SimpleNamespace(scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: [])))

    host.app.state.agent_instances._sf = session
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        await host.account_native(permit)
    finally:
        provider._end_bootstrap_accounting(permit)
    assert local.removed == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    "shape,message",
    [
        ({"mounts": [{"Type": "bind", "Source": "/pool/slot", "Destination": "/data", "RW": True}]}, "host storage mount"),
        ({"labels": {"hartmesh.storage.space." + SLOT: "1"}}, "storage writer attribution"),
    ],
)
async def test_a_leftover_that_could_hold_a_writer_still_closes_admission(fixture, shape, message):
    host, provider, admission, local, _calls = runtime(fixture)
    with_relay(local, **shape)
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        with pytest.raises(StorageHostUnqualified, match=message):
            await host.account_native(permit)
    finally:
        provider._end_bootstrap_accounting(permit)
    assert local.removed == []


@pytest.mark.anyio
async def test_an_unexplained_relay_beside_a_primary_still_closes_admission(fixture):
    host, provider, admission, local, _calls = runtime(fixture)
    with_relay(local, sandbox_id="native")
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        with pytest.raises(StorageRuntimeUnavailable, match="unexplained paired"):
            await host.account_native(permit)
    finally:
        provider._end_bootstrap_accounting(permit)
    assert local.removed == []


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["teardown", "resident"])
async def test_a_retained_record_keeps_its_sandbox_strict(fixture, monkeypatch, kind):
    from deerflow.community.aio_sandbox.native_resource_set import NativeResourceSet

    host, provider, admission, local, _calls = runtime(fixture)
    bridge = provider._native_creation
    if kind == "teardown":
        from test_native_teardown_evidence import record

        saved = record()
        bridge.evidence.begin_teardown(saved)
        sandbox_id = saved.sandbox_id
    else:
        from test_native_resident_evidence import record

        saved = record()
        bridge.evidence.begin_resident(saved)
        sandbox_id = saved.attachment_id
        monkeypatch.setattr(NativeResourceSet, "qualify_resident_record", lambda _reader, _record: None)
    bridge.qualify()
    with_relay(local, sandbox_id=sandbox_id)
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        with pytest.raises(StorageRuntimeUnavailable, match="unexplained paired"):
            await host.account_native(permit)
    finally:
        provider._end_bootstrap_accounting(permit)
    assert local.removed == []


@pytest.mark.anyio
async def test_only_what_nothing_explains_is_proved_and_removed(fixture, monkeypatch):
    from test_native_teardown_evidence import STAMP, record

    from deerflow.community.aio_sandbox.native_resource_set import NativeResourceSet

    host, provider, admission, local, _calls = runtime(fixture)
    bridge = provider._native_creation
    saved = record(owner_id="bob", slots=("b" * 32,), target_slot="b" * 32)
    bridge.evidence.begin_teardown(saved)
    bridge.qualify()
    with_relay(local, sandbox_id=saved.sandbox_id, proxy=saved.resources[0].identity, name=saved.resources[0].name, created=STAMP)
    with_relay(local, proxy="a" * 64)
    proved = []
    monkeypatch.setattr(NativeResourceSet, "require_no_writer", lambda _reader, items: proved.extend(items))
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        await host.account_native(permit)
    finally:
        provider._end_bootstrap_accounting(permit)
    assert [item.fact.identity for item in proved] == ["a" * 64]
    assert local.removed == ["a" * 64]


@pytest.mark.anyio
async def test_journal_membership_cannot_explain_a_changed_original_relay(fixture, monkeypatch):
    from test_resident_containment_worker import worker

    from deerflow.community.aio_sandbox.native_resource_set import NativeResourceSet, PairedResource
    from deerflow.spaces.docker import StorageHostUnqualified

    host, provider, admission, local, _calls = runtime(fixture)
    bridge = provider._native_creation
    capability, gate, token, saved, objects, _effects = worker((bridge.evidence, bridge.handoffs, bridge, None))
    objects.pop(("container", saved.container_id))
    for entry in objects.values():
        entry.get("Containers", {}).pop(saved.container_id, None)
    proxy = next(member for member in saved.resources if member.role == "network-proxy")
    objects[("container", proxy.identity)]["Mounts"] = [{"Type": "bind", "Source": "/changed/host", "Destination": "/data", "RW": True}]
    original = local._runtime_runner

    def inspect_original(command, **kwargs):
        if "inspect" in command and command[-1] in {saved.container_id, saved.name, *(member.identity for member in saved.resources), *(member.name for member in saved.resources)}:
            return capability.backend._run(command, **kwargs)
        return original(command, **kwargs)

    local._runtime_runner = inspect_original
    monkeypatch.setattr(local, "_bootstrap_primary_inventory", lambda **_kwargs: ())
    monkeypatch.setattr(NativeResourceSet, "inventory_paired", lambda _reader: tuple(PairedResource(member, saved.attachment_id, saved.network_mode, saved.policy_digest) for member in saved.resources))
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        with pytest.raises(StorageHostUnqualified, match="relay has a host storage mount"):
            await host.account_native(permit)
        with pytest.raises(SandboxRuntimeAdmissionError):
            admission.require(provider)
    finally:
        provider._end_bootstrap_accounting(permit)
        capability.close()
        gate.end_resident_batch(token)


@pytest.mark.anyio
@pytest.mark.parametrize("change", ["identity", "producer", "pending", "catalog", "resident"])
async def test_gateway_census_proof_refuses_late_identity_or_producer_change(fixture, change):
    host, provider, admission, _local, _calls = runtime(fixture)
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        proof = await host.account_native(permit)
        if change == "identity":
            provider._warm_pool["native"][0].container_id = "d" * 64
        elif change == "producer":
            provider._runtime_producers = {object()}
        elif change == "catalog":
            host.files.catalog.volumes.clear()
        elif change == "resident":
            from test_native_resident_evidence import record

            bridge = provider._native_creation
            bridge.evidence.begin_resident(record(container_id="4" * 64))
            bridge.qualify()
        else:
            labels = {"deerflow.role": "sandbox", "deerflow.owner_user_id": "bob", "deerflow.thread_id": "another", "deerflow.sandbox_id": "other", "hartmesh.chat.storage": "on"}
            provider._native_creation.begin(name="another-native", labels=labels)
        with pytest.raises(StorageRuntimeUnavailable):
            provider.external_changed(lambda: proof.require_current_locked(provider, permit))
    finally:
        provider._runtime_producers = set()
        provider._end_bootstrap_accounting(permit)


@pytest.mark.anyio
async def test_failed_later_run_inventory_closes_admission_and_preserves_native_charge(fixture):
    host, provider, admission, _local, _calls = runtime(fixture)
    permit = provider._begin_bootstrap_accounting(admission)
    try:
        await host.account_native(permit)
        admission.open(provider)
        host.app.state.run_store.list_inflight.side_effect = RuntimeError("Lost complete inventory")
        with pytest.raises(StorageRuntimeUnavailable):
            await host.inventory_runs()
        with pytest.raises(SandboxRuntimeAdmissionError):
            admission.require(provider)
        assert provider._warm_pool["native"][0].container_id == CID
    finally:
        provider._end_bootstrap_accounting(permit)


@pytest.mark.anyio
async def test_gateway_install_reuses_exact_registry_and_preserves_existing_native_charges(fixture):
    from app.gateway.resident_runtime import install_resident_runtime
    from deerflow.community.aio_sandbox.sandbox_info import SandboxInfo

    host, provider, admission, _local, _calls = runtime(fixture)
    attachments = SimpleNamespace(on_contained=None, uncontained={}, provider=SimpleNamespace(host_id="daemon-A"), retained_claims=AsyncMock(return_value=()))
    app = host.app
    app.state.resident_runtime = None
    app.state.chat_storage_host = SimpleNamespace(admission=admission)
    app.state.run_manager = host.registry.run_manager
    app.state.agent_instances.residents = None
    original = SandboxInfo("retained", "", container_id="f" * 64, container_name="retained-native", owner=("alice", "retained"))
    provider._warm_pool["retained"] = (original, 0)
    before = provider.external_slots
    provider._config["max_runs_per_synth_sandbox"] = 3
    first = install_resident_runtime(app, provider=provider, attachments=attachments, entered=0)
    assert first.registry.max_runs_per_synth_sandbox == 3
    second = install_resident_runtime(app, provider=provider, attachments=attachments, entered=1)
    assert first is second and app.state.agent_instances.residents is first.registry
    assert first.registry.attachments is attachments and attachments.on_contained == first.registry.contained
    assert provider._warm_pool["retained"][0] is original and provider.external_slots == before
    with pytest.raises(SandboxRuntimeAdmissionError):
        admission.require(provider)
    with pytest.raises(StorageRuntimeUnavailable):
        install_resident_runtime(app, provider=provider, attachments=SimpleNamespace(), entered=2)
