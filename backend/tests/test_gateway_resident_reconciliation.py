"""Complete durable run inventory precedes qualified containment, offline SQL."""

import asyncio
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from _storage_spaces_test_support import operation
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_native_create_provider import fixture as fixture
from test_storage_spaces_attachments import ContainedProvider
from test_work_execution import execution as execution

from deerflow.agent_instances.residents import ResidentRegistry
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow
from deerflow.persistence.spaces.lifecycle import SpaceAttachmentRow
from deerflow.sandbox.admission import ProviderAdmission
from deerflow.spaces.attachments import ResourceMount, SpaceAttachments
from deerflow.spaces.runtime_owner import StorageRuntimeUnavailable


async def build(execution, fixture, monkeypatch, *, host_id=None):
    from app.gateway import storage_spaces as module
    from app.gateway.resident_runtime import ResidentRuntime

    service, admitted, _row, _sf = execution
    provider, _owner = fixture
    admission = ProviderAdmission()
    provider._bind_runtime_admission(admission)
    adapter = ContainedProvider()
    if host_id is not None:
        adapter.host_id = host_id
    adapter.container_state = lambda container, _attachment: "running" if container in adapter.containers else "gone"
    attachments = SpaceAttachments(service.agents.files, adapter)
    claim = await attachments.attach(actor=admitted.instance.principal, incarnation=operation(), resources=(ResourceMount(admitted.instance.home_id, admitted.home_generation, "home", True),))
    from deerflow.runtime.runs.manager import RunManager

    manager = RunManager()
    store = SimpleNamespace(list_inflight=AsyncMock(return_value=[]))
    app = SimpleNamespace(
        state=SimpleNamespace(
            storage_spaces=service.agents.files,
            agent_instances=service.agents,
            run_manager=manager,
            run_store=store,
            startup_recovered_runs=[],
            agent_execution=module.ExecutionStatus(),
        )
    )
    residents = ResidentRegistry(attachments=attachments, provider=provider, run_manager=manager, settle=AsyncMock(return_value=[]), owner_of=AsyncMock(return_value=admitted.instance), replicas=3, idle_timeout=60)
    token = residents.begin_restore()
    residents.finish_restore(token, await attachments.retained_claims())
    host = ResidentRuntime(app, registry=residents, admission=admission, entered=time.monotonic())
    app.state.resident_runtime = host
    service.agents.residents = residents
    attachments.on_contained = residents.contained
    residents.settle = host.settle
    monkeypatch.setattr(module, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    return module, app, host, attachments, adapter, claim


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", [False, True])
async def test_native_resident_census_matches_real_sql_backing_and_full_mounts(execution, fixture, monkeypatch, changed):
    from test_bootstrap_primary_inventory import setup

    from deerflow.spaces.docker import ResidentPrimary

    _module, app, host, _attachments, adapter, claim = await build(execution, fixture, monkeypatch, host_id="daemon-A")
    local, _bridge, _calls = setup(fixture, listed=[])
    original = local._runtime_runner

    def census(command, **kwargs):
        if command[1:3] == ["network", "ls"] or any(selector in command for selector in ("label=deerflow.sandbox_id", "label=deerflow.role=network-proxy", "name=^/deer-flow-netproxy-")):
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return original(command, **kwargs)

    local._runtime_runner = census
    admitted = execution[1]
    files = app.state.storage_spaces
    for slot, spec in files.catalog.volumes.items():
        spec.mount_path = files.catalog.verified[slot].data_path.parent
    async with files.registry._sf() as session:
        from sqlalchemy import select

        from deerflow.persistence.spaces.files import SpaceBackingRow

        binding = await session.scalar(select(SpaceBackingRow).where(SpaceBackingRow.space_id == admitted.instance.home_id))
        source = str(files.catalog.volumes[binding.slot_id].mount_path / "data")
        slot = binding.slot_id
    actual = ResidentPrimary(claim.container_id, "hartmesh-space-" + claim.id, "2026-10-01T12:00:00Z", claim.id, claim.host_id, (slot,), ((source + "-changed" if changed else source, "/mnt/spaces/home", True),))
    adapter.readonly_roots = AsyncMock(return_value=())
    adapter._configured_mounts = ()
    adapter.bootstrap_residents = lambda **_kwargs: (actual,)
    permit = host.provider._begin_bootstrap_accounting(host.admission)
    try:
        if changed:
            with pytest.raises(StorageRuntimeUnavailable):
                await host.account_native(permit)
        else:
            proof = await host.account_native(permit)
            host.provider.external_changed(lambda: proof.require_current_locked(host.provider, permit))
            assert host.registry.external_slots() == 1
            assert not host.provider._sandboxes
    finally:
        host.provider._end_bootstrap_accounting(permit)


@pytest.mark.asyncio
async def test_unique_active_workspace_is_qualified_before_association(execution, fixture, monkeypatch):
    module, app, host, _attachments, adapter, claim = await build(execution, fixture, monkeypatch)
    pending = await module.reconcile_residents(app, deadline=time.monotonic() + 10)
    assert pending == []
    assert host.registry.homes[execution[1].instance.home_id].attachment_id == claim.id
    assert host.registry.external_slots() == 1 and len(adapter.started) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["put", "copy", "backup"])
async def test_pending_home_is_confirmed_without_granting_a_run_write_access(execution, fixture, monkeypatch, action):
    from deerflow.persistence.spaces.files import SpaceFileOperationRow
    from deerflow.spaces.service import SpaceOperationPending

    module, app, host, attachments, adapter, claim = await build(execution, fixture, monkeypatch)
    _, admitted, _, sessions = execution
    instance = admitted.instance
    mounts = (ResourceMount(instance.home_id, admitted.home_generation, "home", True),)
    async with sessions.begin() as session:
        session.add(SpaceFileOperationRow(space_id=instance.home_id, operation_id=operation(), generation=admitted.home_generation, actor_kind="human", actor_id="alice", phase="pending", request={"action": action}))
    clock = iter((100.0, 110.0, 120.0, 130.0, 140.0, 150.0))
    host.registry.clock = lambda: next(clock)
    assert await module.reconcile_residents(app, deadline=time.monotonic() + 10) == []
    entry = host.registry.homes[instance.home_id]
    last_used = entry.last_release
    assert entry.attachment_id == claim.id and claim.container_id in adapter.containers
    with pytest.raises(SpaceOperationPending):
        await attachments.resume(actor=instance.principal, resources=mounts, incarnation=claim.incarnation)
    assert await module.reconcile_residents(app, deadline=time.monotonic() + 10) == []
    assert entry.last_release == last_used
    # An idle workspace recovered after a restart remains a real capacity
    # candidate, even though ordinary attachment admission is held.
    assert await asyncio.to_thread(host.registry.evict_external)
    assert claim.container_id not in adapter.containers and host.registry.external_slots() == 0


@pytest.mark.asyncio
async def test_only_the_confirming_call_can_pass_a_pending_home(execution, fixture, monkeypatch):
    from deerflow.persistence.spaces.files import SpaceFileOperationRow
    from deerflow.spaces.service import SpaceOperationPending

    _, _, _, attachments, adapter, claim = await build(execution, fixture, monkeypatch)
    _, admitted, _, sessions = execution
    instance = admitted.instance
    mount = ResourceMount(instance.home_id, admitted.home_generation, "home", True)
    async with sessions.begin() as session:
        session.add(SpaceFileOperationRow(space_id=mount.space_id, generation=mount.generation, operation_id=operation(), actor_kind="human", actor_id="alice", phase="pending", request={"action": "copy"}))
    competing, entered = [], []
    admit = attachments.registry.admitted

    @asynccontextmanager
    async def overlap(**kwargs):
        if kwargs.get("confirmation_pending") is None:
            entered.append(True)
            if len(entered) == 2:
                callers_ready.set()
        async with admit(**kwargs) as result:
            if kwargs.get("confirmation_pending") is not None and not competing:
                competing.extend(
                    (
                        asyncio.create_task(attachments.resume(actor=instance.principal, resources=(mount,), incarnation=claim.incarnation)),
                        asyncio.create_task(attachments.attach(actor=instance.principal, resources=(mount,), incarnation=operation())),
                    )
                )
                await asyncio.wait_for(callers_ready.wait(), 10)
            yield result

    callers_ready = asyncio.Event()
    monkeypatch.setattr(attachments.registry, "admitted", overlap)
    try:
        confirmed, pending = await attachments.confirm_resident(actor=instance.principal, home=mount, incarnation=claim.incarnation)
        assert confirmed.id == claim.id and pending
    finally:
        outcomes = await asyncio.gather(*competing, return_exceptions=True)
    assert len(outcomes) == 2 and all(isinstance(exc, SpaceOperationPending) for exc in outcomes)
    assert len(adapter.started) == 1
    absent, pending = await attachments.confirm_resident(actor=instance.principal, home=mount, incarnation=operation())
    assert absent is None and pending


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["backup", "archive", "delete"])
async def test_confirmation_can_overlap_a_home_lifecycle_operation(execution, fixture, monkeypatch, action):
    from test_agent_instances import host

    from deerflow.persistence.spaces.files import SpaceFileOperationRow
    from deerflow.spaces.recovery import SpaceRecovery

    service, admitted, _, sessions = execution
    files = service.agents.files
    options = dict(actor=host(admitted.instance), space_id=admitted.instance.home_id, expected_generation=admitted.home_generation)
    module, app, _, mounts, adapter, claim = await build(execution, fixture, monkeypatch)
    recovery = SpaceRecovery(files, attachments=mounts)
    quiesce, confirm = recovery._quiesce, mounts.confirm_resident

    async def pass_once():
        return await module.reconcile_residents(app, deadline=time.monotonic() + 10)

    async def observe_retirement(*args, **kwargs):
        assert await pass_once() == []
        entered, resume = asyncio.Event(), asyncio.Event()

        async def concurrent_confirmation(**options):
            entered.set()
            await resume.wait()
            return await confirm(**options)

        with monkeypatch.context() as context:
            context.setattr(mounts, "confirm_resident", concurrent_confirmation)
            check = asyncio.create_task(pass_once())
            try:
                await asyncio.wait_for(entered.wait(), 5)
                await quiesce(*args, **kwargs)
            finally:
                resume.set()
                await check
        assert claim.container_id not in adapter.containers
        assert await pass_once() == []

    monkeypatch.setattr(recovery, "_quiesce", observe_retirement)
    key = operation()
    await getattr(recovery, action)(**options, operation_id=key)
    async with sessions() as session:
        assert (await session.get(SpaceFileOperationRow, (admitted.instance.home_id, key))).phase == "complete"


@pytest.mark.asyncio
@pytest.mark.parametrize("setting", ["network policy", "shell capacity"])
@pytest.mark.parametrize("case", ["settings-changed", "settings-changed-but-busy", "unexplained-refusal"])
@pytest.mark.parametrize("pending_write", [False, True])
async def test_a_running_workspace_started_with_older_settings_is_closed_at_start_not_left_pending(execution, fixture, monkeypatch, caplog, case, pending_write, setting):
    """An upgrade leaves an AI employee's workspace running with the previous release's settings.

    Resume refuses it, as it must. Left pending, that refusal kept every AI agent
    unavailable until the container went away; the start has to close it instead.
    It is recorded as the run path records a running workspace it cannot resume,
    `container-absent`, which a release that predates this still reads after a
    rollback. Work in flight still blocks the close, and an unexplained refusal
    proves nothing about the workspace, so both stay.
    """
    from deerflow.spaces.docker import ResidentSettingsChanged, StorageHostUnqualified

    _service, admitted, _row, sf = execution
    module, app, host, _attachments, adapter, claim = await build(execution, fixture, monkeypatch)
    if pending_write:
        from deerflow.persistence.spaces.files import SpaceFileOperationRow

        async with sf.begin() as session:
            session.add(
                SpaceFileOperationRow(
                    space_id=admitted.instance.home_id,
                    operation_id=operation(),
                    generation=admitted.home_generation,
                    actor_kind="human",
                    actor_id="alice",
                    phase="pending",
                    request={"action": "remove", "path": "note"},
                )
            )
    refusal = StorageHostUnqualified("Resident activation lacks its exact prepared original graph") if case == "unexplained-refusal" else ResidentSettingsChanged((setting,))

    def verify_active(_container, _plan):
        raise refusal

    adapter.verify_active = verify_active
    if case == "settings-changed-but-busy":
        busy = host.registry.in_flight
        monkeypatch.setattr(host.registry, "in_flight", lambda instance_id: frozenset({"live-run"}) if instance_id == admitted.instance.id else busy(instance_id))
    pending = await module.reconcile_residents(app, deadline=time.monotonic() + 10)
    async with sf() as session:
        row = await session.get(SpaceAttachmentRow, claim.id)
    closed = f"agents: sandbox {claim.id} was started with settings this service no longer uses ({setting}); closed it"
    if case == "settings-changed":
        assert pending == []
        assert (row.phase, row.fence_reason) == ("fenced", "container-absent")
        assert claim.container_id not in adapter.containers and host.registry.external_slots() == 0
        assert app.state.agent_execution.attachments_fenced == 1
        assert closed + ". A later reply starts a new sandbox only if needed." in caplog.text
    else:
        assert pending == [claim.id] and row.phase == "active"
        assert claim.container_id in adapter.containers and host.workspace_qualified is False
        assert closed not in caplog.text
    if case == "unexplained-refusal":
        assert f"agents: workspace {claim.id} remains pending" in caplog.text
        assert "StorageHostUnqualified: Resident activation lacks its exact prepared original graph" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["idle", "busy", "owner-changed", "foreign-run", "unqualified-endpoint", "lost-scope"])
async def test_incomplete_original_graph_closes_only_for_its_idle_owner(execution, fixture, monkeypatch, case):
    from deerflow.spaces import docker

    module, app, host, attachments, adapter, claim = await build(execution, fixture, monkeypatch)
    _, admitted, _, sessions = execution
    # The graph reader independently proves the original proxy absent and all surviving identities exact.
    original = SimpleNamespace(attachment_id=claim.id, daemon_id=claim.host_id, incarnation=claim.incarnation, container_id=claim.container_id)
    bridge = SimpleNamespace(residents=SimpleNamespace(for_attachment=lambda _id: original))
    monkeypatch.setattr(host.provider, "_native_creation", bridge, raising=False)
    refusal = docker.ResidentGraphIncomplete(original, bridge)
    if case == "unqualified-endpoint":
        refusal = docker.StorageHostUnqualified("Native container is missing its actual network endpoint")

    def verify_active(_container, _plan):
        raise refusal

    adapter.verify_active = verify_active
    app.state.run_store._borrowed_inflight = AsyncMock(return_value=[])
    if case == "busy":
        monkeypatch.setattr(host.registry, "in_flight", lambda _id: frozenset({"live-run"}))
    if case == "foreign-run":
        app.state.run_store._borrowed_inflight.return_value = [{"run_id": operation(), "metadata": {"agent_instance_id": admitted.instance.id}}]
    if case == "owner-changed":
        from deerflow.persistence.agent_instances.model import AgentInstanceRow

        contain = attachments.contain_host

        async def changed(*args, **kwargs):
            async with sessions.begin() as session:
                owner = await session.get(AgentInstanceRow, admitted.instance.id)
                owner.owner_id = "another-owner"
            return await contain(*args, **kwargs)

        monkeypatch.setattr(attachments, "contain_host", changed)

    @asynccontextmanager
    async def scope(_attachments, captured, *, deadline):
        async def contain(row):
            adapter.fence(row.container_id, row.id)

        yield SimpleNamespace(parent_ids=[admitted.instance.home_id], admit=AsyncMock(), contain=contain, finalize=AsyncMock())

    scope.provider = host.provider
    if case != "lost-scope":
        adapter._containment_scope = scope
    pending = await module.reconcile_residents(app, deadline=time.monotonic() + 10)
    async with sessions() as session:
        row = await session.get(SpaceAttachmentRow, claim.id)
    if case == "idle":
        assert pending == []
        assert (row.phase, row.fence_reason) == ("fenced", "container-absent")
        assert claim.container_id not in adapter.containers
    else:
        assert pending == [claim.id] and row.phase == "active"
        assert claim.container_id in adapter.containers and not attachments.uncontained


@pytest.mark.asyncio
async def test_foreign_inflight_run_preserves_attachment_and_unresolved_attempt(execution, fixture, monkeypatch, caplog):
    from test_work_execution import activation

    service, admitted, row, sf = execution
    scope = await service.reserve(execution=admitted, work_id=row["id"], request=activation(admitted, row))
    module, app, host, _attachments, adapter, claim = await build(execution, fixture, monkeypatch)
    host.workspace_qualified = True
    app.state.run_store.list_inflight.return_value = [{"run_id": "foreign-live", "metadata": {"agent_instance_id": admitted.instance.id}, "lease_expires_at": "2099-01-01T00:00:00Z", "owner_instance_id": "foreign-worker"}]
    assert await module.reconcile_residents(app, deadline=time.monotonic() + 10) == [claim.id]
    async with sf() as session:
        assert (await session.get(SpaceAttachmentRow, claim.id)).phase == "active"
        assert (await session.get(AgentWorkAttemptRow, scope.attempt_id)).status == "starting"
    assert claim.container_id in adapter.containers and host.registry.external_slots() == 1
    assert host.foreign_run_blocks
    assert host.workspace_qualified is False
    assert "workspace unqualified (reconcile-foreign;" in caplog.text


@pytest.mark.asyncio
async def test_inflight_scan_failure_never_becomes_empty_or_authorizes_containment(execution, fixture, monkeypatch):
    module, app, host, _attachments, adapter, claim = await build(execution, fixture, monkeypatch)
    app.state.run_store.list_inflight.side_effect = RuntimeError("Unknown durable inventory")
    with pytest.raises(StorageRuntimeUnavailable):
        await module.reconcile_residents(app, deadline=time.monotonic() + 10)
    assert claim.container_id in adapter.containers and host.registry.external_slots() == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("foreign", [False, True])
async def test_operator_hold_contains_only_current_locally_owned_home(execution, fixture, monkeypatch, tmp_path, foreign):
    module, app, host, _attachments, adapter, claim = await build(execution, fixture, monkeypatch)
    held = tmp_path / "agents-hold"
    held.write_text("maintenance\n", encoding="utf-8")
    monkeypatch.setattr(module, "AGENTS_HOLD_PATH", held)
    if foreign:
        app.state.run_store.list_inflight.return_value = [{"run_id": "foreign", "metadata": {"agent_instance_id": execution[1].instance.id}, "lease_expires_at": "2099-01-01T00:00:00Z"}]
    await host.apply_hold()
    assert (claim.container_id in adapter.containers) is foreign
    assert app.state.agent_execution.hold_since is not None
    held.unlink()
    await host.apply_hold()
    assert app.state.agent_execution.hold_since is None


@pytest.mark.asyncio
async def test_hold_orders_stops_for_verified_synth_runs_even_without_an_attachment(execution, fixture, monkeypatch):
    _, app, host, attachments, _, _ = await build(execution, fixture, monkeypatch)
    monkeypatch.setattr(attachments, "retained_claims", AsyncMock(return_value=[]))

    def row(identifier, instance):
        return {"run_id": identifier, "metadata": {"agent_instance_id": instance} if instance else {}, "owner_worker_id": "worker"}

    monkeypatch.setattr(host, "inventory_runs", AsyncMock(return_value=[row("one", "a"), row("two", "a"), row("other", None), row("foreign", "a")]))
    host.foreign_run_blocks = frozenset({"foreign"})
    app.state.run_store.interrupt_held_synth_runs = AsyncMock()
    assert await host._contain_held_workspaces(app.state.agent_execution) == 0
    app.state.run_store.interrupt_held_synth_runs.assert_awaited_once_with("a", "worker", ["one", "two"])


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", [b"maintenance\twindow\x1b\nprivate second line", b"", None])
async def test_hold_journal_records_optional_reason_once_without_control_characters(execution, fixture, monkeypatch, tmp_path, caplog, reason):
    from app.gateway.agent_operator_services import _hold

    module, app, host, _attachments, adapter, claim = await build(execution, fixture, monkeypatch)
    marker = tmp_path / "agents-hold"
    if reason is None:
        marker.mkdir()  # An unreadable reason must still hold execution.
    else:
        marker.write_bytes(reason)
    monkeypatch.setattr(module, "AGENTS_HOLD_PATH", marker)
    await host.apply_hold()
    await host.apply_hold()
    assert claim.container_id not in adapter.containers
    assert app.state.agent_execution.hold_since is not None
    messages = [record.getMessage() for record in caplog.records if "agents: held (" in record.getMessage()]
    assert len(messages) == 1
    prefix = f"agents: held (operator hold present since {app.state.agent_execution.hold_since.isoformat()}"
    suffix = r": maintenance\twindow\x1b" if reason else ""
    assert messages[0] == f"{prefix}{suffix}; 1 workspaces closed)"
    assert _hold()["reason"] == ("maintenance\twindow\x1b" if reason else None)


@pytest.mark.asyncio
async def test_hold_journal_keeps_reason_when_first_inventory_fails(execution, fixture, monkeypatch, tmp_path, caplog):
    module, app, host, _attachments, adapter, claim = await build(execution, fixture, monkeypatch)
    marker = tmp_path / "agents-hold"
    marker.write_text("service maintenance", encoding="utf-8")
    monkeypatch.setattr(module, "AGENTS_HOLD_PATH", marker)
    app.state.run_store.list_inflight.side_effect = RuntimeError("inventory unavailable")
    with pytest.raises(StorageRuntimeUnavailable):
        await host.apply_hold()
    messages = [record.getMessage() for record in caplog.records if "agents: held (" in record.getMessage()]
    assert len(messages) == 1
    assert ": service maintenance; containment incomplete)" in messages[0]
    app.state.run_store.list_inflight.side_effect = None
    await host.apply_hold()
    assert claim.container_id not in adapter.containers
    assert len([record for record in caplog.records if "agents: held (" in record.getMessage()]) == 1


@pytest.mark.asyncio
async def test_operator_hold_rechecks_foreign_lease_after_home_lock_wait(execution, fixture, monkeypatch, tmp_path):
    module, app, host, _attachments, adapter, claim = await build(execution, fixture, monkeypatch)
    held = tmp_path / "agents-hold"
    held.write_text("maintenance", encoding="utf-8")
    monkeypatch.setattr(module, "AGENTS_HOLD_PATH", held)
    admitted = execution[1]
    entry = host.registry.entry(admitted.instance)
    await entry.lock.acquire()
    reached = asyncio.Event()
    original = host.registry.entry

    def entering(identity):
        result = original(identity)
        reached.set()
        return result

    monkeypatch.setattr(host.registry, "entry", entering)
    task = asyncio.create_task(host.apply_hold())
    try:
        await asyncio.wait_for(reached.wait(), 2)
        app.state.run_store.list_inflight.return_value = [{"run_id": "late-foreign", "metadata": {"agent_instance_id": admitted.instance.id}, "lease_expires_at": "2099-01-01T00:00:00Z"}]
        entry.lock.release()
        await task
        assert claim.container_id in adapter.containers
        assert host.registry.external_slots() == 1
    finally:
        if entry.lock.locked():
            entry.lock.release()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_periodic_recovery_requests_exact_recycle_without_physical_cleanup(execution, fixture, monkeypatch):
    from test_work_execution import activation, run_record

    from app.gateway.work_execution import contain_orphaned_work

    service, admitted, row, _sf = execution
    module, app, host, _attachments, adapter, claim = await build(execution, fixture, monkeypatch)
    await module.reconcile_residents(app, deadline=time.monotonic() + 10)
    scope = await service.reserve(execution=admitted, work_id=row["id"], request=activation(admitted, row))
    record = run_record(admitted, scope, status="running")
    record.metadata["agent_instance_id"] = admitted.instance.id
    await scope.bind(admitted, record, admitted.thread_incarnation)
    await scope.workspace_ready(admitted, claim.id)
    await contain_orphaned_work(app, [record])
    entry = host.registry.entry(admitted.instance)
    assert entry.recycle_reason == "run-orphaned" and entry.attachment_id == claim.id
    assert claim.container_id in adapter.containers


@pytest.mark.asyncio
async def test_historical_startup_recovery_cannot_close_a_newer_workspace(execution, fixture, monkeypatch):
    module, app, host, attachments, adapter, old = await build(execution, fixture, monkeypatch)
    admitted = execution[1]
    app.state.startup_recovered_runs = [SimpleNamespace(metadata={"agent_instance_id": admitted.instance.id})]
    assert await module.reconcile_residents(app, deadline=time.monotonic() + 10) == []
    assert old.container_id not in adapter.containers
    fresh = await attachments.attach(actor=admitted.instance.principal, incarnation=operation(), resources=(ResourceMount(admitted.instance.home_id, admitted.home_generation, "home", True),))
    assert await module.reconcile_residents(app, deadline=time.monotonic() + 10) == []
    assert fresh.container_id in adapter.containers
    assert host.registry.entry(admitted.instance).attachment_id == fresh.id


@pytest.mark.asyncio
async def test_ambiguous_home_claims_stay_counted_without_usable_association(execution, fixture, monkeypatch, caplog):
    module, app, host, attachments, adapter, first = await build(execution, fixture, monkeypatch)
    admitted = execution[1]
    second = await attachments.attach(actor=admitted.instance.principal, incarnation=operation(), resources=(ResourceMount(admitted.instance.home_id, admitted.home_generation, "home", True),))
    token = host.registry.begin_restore()
    host.registry.finish_restore(token, await attachments.retained_claims())
    assert set(await module.reconcile_residents(app, deadline=time.monotonic() + 10)) == {first.id, second.id}
    assert host.registry.external_slots() == 2 and len(adapter.containers) == 2
    assert host.registry.homes[admitted.instance.home_id].attachment_id is None
    assert caplog.text.count("workspace unqualified (reconcile-ambiguous-association;") == 2


@pytest.mark.asyncio
async def test_healthy_local_work_run_is_associated_without_orphan_containment(execution, fixture, monkeypatch):
    from test_work_execution import activation, run_record

    service, admitted, row, sf = execution
    scope = await service.reserve(execution=admitted, work_id=row["id"], request=activation(admitted, row))
    record = run_record(admitted, scope, status="running")
    record.metadata["agent_instance_id"] = admitted.instance.id
    await scope.bind(admitted, record, admitted.thread_incarnation)
    record.owner_worker_id = "local-worker"
    record.created_at = "2026-10-14T00:00:00Z"
    record.task = asyncio.create_task(asyncio.Event().wait())
    try:
        module, app, host, _attachments, adapter, claim = await build(execution, fixture, monkeypatch)
        app.state.run_manager._runs[record.run_id] = record
        app.state.run_store.list_inflight.return_value = [{"run_id": record.run_id, "metadata": dict(record.metadata), "owner_worker_id": record.owner_worker_id, "thread_id": record.thread_id, "user_id": record.user_id}]
        assert await module.reconcile_residents(app, deadline=time.monotonic() + 10) == []
        async with sf() as session:
            assert (await session.get(SpaceAttachmentRow, claim.id)).phase == "active"
            assert (await session.get(AgentWorkAttemptRow, scope.attempt_id)).status == "running"
        assert claim.container_id in adapter.containers and not host.foreign_run_blocks
        assert host.registry.homes[admitted.instance.home_id].attachment_id == claim.id
    finally:
        record.task.cancel()
        await asyncio.gather(record.task, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("arriving", ["run", "reservation"])
async def test_waiting_reconcile_rechecks_new_home_activity_before_orphan_containment(execution, fixture, monkeypatch, arriving, caplog):
    from test_work_execution import activation, run_record

    service, admitted, row, sf = execution
    scope = await service.reserve(execution=admitted, work_id=row["id"], request=activation(admitted, row))
    module, app, host, _attachments, adapter, claim = await build(execution, fixture, monkeypatch)
    entry = host.registry.entry(admitted.instance)
    async with entry.lock:
        host.registry.associate(admitted.instance, host.registry.retained[claim.id], generation=admitted.home_generation)
    host.provider.external_changed(lambda: host.admission.open(host.provider))
    await entry.lock.acquire()
    entered = asyncio.Event()
    original = host.registry.entry

    def entering(instance):
        result = original(instance)
        entered.set()
        return result

    monkeypatch.setattr(host.registry, "entry", entering)
    task = asyncio.create_task(module.reconcile_residents(app, deadline=time.monotonic() + 10))
    running = None
    try:
        await asyncio.wait_for(entered.wait(), 2)
        if arriving == "run":
            running = run_record(admitted, scope, status="running")
            running.metadata["agent_instance_id"] = admitted.instance.id
            running.created_at = "2026-10-14T00:00:00Z"
            running.task = asyncio.create_task(asyncio.Event().wait())
            app.state.run_manager._runs[running.run_id] = running
        else:
            await host.registry.admit(admitted.instance, work=True)
        entry.lock.release()
        assert await task == [claim.id]
        async with sf() as session:
            assert (await session.get(SpaceAttachmentRow, claim.id)).phase == "active"
            assert (await session.get(AgentWorkAttemptRow, scope.attempt_id)).status == "starting"
        assert claim.container_id in adapter.containers
        assert "workspace unqualified (reconcile-busy-ineligible;" in caplog.text
    finally:
        if entry.lock.locked():
            entry.lock.release()
        if running is not None:
            running.task.cancel()
            await asyncio.gather(running.task, return_exceptions=True)
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_a_run_still_settling_its_attempt_is_no_orphan(execution, fixture, monkeypatch):
    from test_work_execution import activation, run_record

    service, admitted, row, sf = execution
    scope = await service.reserve(execution=admitted, work_id=row["id"], request=activation(admitted, row))
    module, app, host, _attachments, _adapter, claim = await build(execution, fixture, monkeypatch)
    entry = host.registry.entry(admitted.instance)
    async with entry.lock:
        host.registry.associate(admitted.instance, host.registry.retained[claim.id], generation=admitted.home_generation)
    host.provider.external_changed(lambda: host.admission.open(host.provider))
    # Its status is terminal, so it left the durable inflight rows, and its task has not settled the attempt yet.
    run = run_record(admitted, scope, status="success")
    run.metadata.update(agent_instance_id=admitted.instance.id, agent_work_attempt_id=scope.attempt_id)
    run.created_at = "2026-10-14T00:00:00Z"
    await scope.bind(admitted, run, admitted.thread_incarnation)
    run.task = asyncio.create_task(asyncio.Event().wait())
    app.state.run_manager._runs[run.run_id] = run
    try:
        assert await module.reconcile_residents(app, deadline=time.monotonic() + 10) == [], "One pending workspace refuses every instance until the next pass"
    finally:
        run.task.cancel()
        await asyncio.gather(run.task, return_exceptions=True)


async def closing_beside_a_pass(execution, fixture, monkeypatch):
    """A qualified Gateway, and the operator's command as the other process that closes a workspace."""
    from app.gateway import storage_spaces as ss
    from deerflow.agent_instances.bootstrap import BootstrapResult

    _module, app, host, attachments, adapter, claim = await build(execution, fixture, monkeypatch)
    monkeypatch.setattr(ss, "storage_state", AsyncMock(return_value=ss.StorageState("ready")))
    monkeypatch.setattr(ss, "get_agents_api_config", lambda: SimpleNamespace(enabled=True, synths=2, synths_per_user=1))
    monkeypatch.setattr(ss, "hold_present", lambda: False)
    app.state.chat_storage_host = SimpleNamespace(admission=host.admission)
    host.coordinator.result = BootstrapResult(True)
    host._startup_settled = True
    assert await host.reconcile() is True and (await ss.execution_state(app)).execution == "ready"
    # It has no callback into the Gateway: only the durable record tells of its closing.
    return ss, app, host, attachments, adapter, claim, SpaceAttachments(execution[0].agents.files, adapter)


def just_before(monkeypatch, attachments, call, act):
    """Run `act` once, in the gap ahead of the pass's `call`."""
    original, acted = getattr(attachments, call), []

    async def gap(*args, **kwargs):
        if not acted:
            acted.append(True)
            await act()
        return await original(*args, **kwargs)

    monkeypatch.setattr(attachments, call, gap)
    return acted


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("call", "closing"),
    [("inspect_preparation", "finished"), ("confirm_resident", "recorded"), ("confirm_resident", "finished"), ("retained_attachment", "recorded"), ("retained_attachment", "finished")],
)
async def test_a_workspace_the_operator_closes_during_a_pass_leaves_other_synths_available(execution, fixture, monkeypatch, caplog, call, closing):
    ss, app, host, attachments, adapter, claim, operator = await closing_beside_a_pass(execution, fixture, monkeypatch)
    recorded, resume = asyncio.Event(), asyncio.Event()
    registry, transactions = operator.registry, []

    @asynccontextmanager
    async def held(identifiers):
        # The first transaction records the closing; the second removes the container.
        transactions.append(True)
        if len(transactions) == 2:
            recorded.set()
            await resume.wait()
        async with registry.host_locked(identifiers) as locked:
            yield locked

    operator.registry = SimpleNamespace(_sf=registry._sf, host_locked=held)
    command = None

    async def close():
        nonlocal command
        command = asyncio.create_task(operator.contain_host(claim.id, "operator"))
        await asyncio.wait_for(recorded.wait(), 5)
        if closing == "finished":
            resume.set()
            assert await asyncio.wait_for(asyncio.shield(command), 5) is True

    acted = just_before(monkeypatch, attachments, call, close)
    try:
        assert await host.reconcile() is True
        assert acted and (await ss.execution_state(app)).execution == "ready"
        assert "workspace unqualified" not in caplog.text
        # Ready because the exact container is proved gone and its place is free, not because it was passed over.
        assert claim.container_id not in adapter.containers and claim.id not in host.registry.retained
        assert host.registry.external_slots() == 0
        async with execution[3]() as session:
            row = await session.get(SpaceAttachmentRow, claim.id)
        assert (row.phase, row.fence_reason) == ("fenced", "operator")
    finally:
        resume.set()
        if command is not None:
            assert await asyncio.wait_for(command, 5) is True


@pytest.mark.asyncio
@pytest.mark.parametrize("obstacle", ["docker", "run"])
async def test_a_closing_the_pass_cannot_finish_still_holds_every_synth(execution, fixture, monkeypatch, obstacle):
    """The deployment-wide refusal stands while a container may still run, or while a run still uses it."""
    ss, app, host, attachments, adapter, claim, operator = await closing_beside_a_pass(execution, fixture, monkeypatch)
    in_flight = host.registry.in_flight

    async def close():
        adapter.uncertain = True
        assert await operator.contain_host(claim.id, "operator") is False
        if obstacle == "run":
            adapter.uncertain = False
            monkeypatch.setattr(host.registry, "in_flight", lambda _id: ("live-run",))

    acted = just_before(monkeypatch, attachments, "confirm_resident", close)
    assert await host.reconcile() is False
    assert acted and (await ss.execution_state(app)).reason == "storage-unavailable"
    assert claim.container_id in adapter.containers and claim.id in host.registry.retained
    assert host.registry.external_slots() == 1
    adapter.uncertain = False
    monkeypatch.setattr(host.registry, "in_flight", in_flight)
    assert await host.reconcile() is True
    assert claim.container_id not in adapter.containers and host.registry.external_slots() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("read", ["ownerless", "foreign-run", "preparing", "inspected", "confirmed"])
async def test_a_workspace_proved_gone_is_not_counted_again_from_an_older_read(execution, fixture, monkeypatch, read):
    """The app closes the workspace right after the pass read it as open; the pass must not count it again."""
    from sqlalchemy import update

    from deerflow.persistence.agent_instances.model import AgentInstanceRow

    ss, app, host, attachments, _adapter, claim, _operator = await closing_beside_a_pass(execution, fixture, monkeypatch)
    instance, closed, deadline = execution[1].instance, [], time.monotonic() + 30
    call = {"inspected": "inspect_preparation", "confirmed": "retained_attachment"}.get(read, "retained_claims")
    original, foreign = getattr(attachments, call), [{"run_id": "foreign-live", "metadata": {"agent_instance_id": instance.id}}]

    async def older(*args, **kwargs):
        result = await original(*args, **kwargs)
        if not closed:
            closed.append(True)
            assert await attachments.contain_host(claim.id, "idle") is True
            assert host.registry.external_slots() == 0
            if read == "preparing":
                # Read before its preparation reported a container; it started and closed since.
                result = tuple(replace(item, phase="pending", container_id=None) for item in result)
            if read == "inspected":
                # A run of another Gateway then ends this look before it reaches a containment.
                app.state.run_store.list_inflight.return_value = foreign
        return result

    monkeypatch.setattr(attachments, call, older)
    if read == "ownerless":
        deadline = time.monotonic()
        async with execution[3]() as session, session.begin():
            await session.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == instance.id).values(status="provisioning", home_id=None))
    elif read == "foreign-run":
        app.state.run_store.list_inflight.return_value = foreign
    pending = await ss.reconcile_residents(app, deadline=deadline)
    # A workspace read as open is looked at again at once; the others wait for the next pass.
    assert closed and pending == ([] if read in ("inspected", "confirmed") else [claim.id])
    assert claim.id not in host.registry.retained and host.registry.external_slots() == 0
    host.registry._require_restored(instance)


@pytest.mark.asyncio
@pytest.mark.parametrize("held", ["preparation", "uncertain"])
async def test_a_closed_workspace_with_another_open_question_stays_pending(execution, fixture, monkeypatch, caplog, held):
    """A preparation, or an earlier uncertain containment of an uncounted workspace, belongs to another owner."""
    ss, app, host, attachments, _adapter, claim, operator = await closing_beside_a_pass(execution, fixture, monkeypatch)
    entry = host.registry.homes[execution[1].instance.home_id]

    async def close():
        if held == "preparation":
            assert await operator.contain_host(claim.id, "operator") is True
            entry.preparation = object()
        else:
            assert await attachments.contain_host(claim.id, "idle") is True
            attachments.uncontained[claim.id] = "idle"

    just_before(monkeypatch, attachments, "inspect_preparation", close)
    assert await ss.reconcile_residents(app, deadline=time.monotonic() + 30) == [claim.id]
    assert "workspace unqualified (reconcile-containment-unconfirmed;" in caplog.text
    assert (claim.id in host.registry.retained) is (held == "preparation")


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["recorded-during", "recorded-before", "unproved", "closed-since-the-snapshot"])
async def test_a_containment_that_outlasts_the_deadline_keeps_its_place_only_while_unproved(execution, fixture, monkeypatch, case):
    ss, app, host, attachments, adapter, claim, operator = await closing_beside_a_pass(execution, fixture, monkeypatch)
    instance, fence, held = execution[1].instance, adapter.fence, []
    deadline = time.monotonic() + 3

    async def record():
        adapter.uncertain = True
        assert await operator.contain_host(claim.id, "operator") is False
        adapter.uncertain = False

    def slow(container, attachment_id):
        while (left := deadline - time.monotonic()) > -0.1:
            time.sleep(max(0.01, left))
        held.append(container)
        if case == "unproved":
            raise RuntimeError("Daemon unavailable")
        fence(container, attachment_id)

    if case == "closed-since-the-snapshot":
        read, deadline = attachments.retained_claims, time.monotonic()

        async def snapshot():
            claims = await read()
            if not held:
                held.append(claim.container_id)
                assert await attachments.contain_host(claim.id, "idle") is True
            return claims

        monkeypatch.setattr(attachments, "retained_claims", snapshot)
    elif case == "recorded-before":
        await record()
        adapter.fence = slow
    else:

        async def closing():
            await record()
            adapter.fence = slow

        just_before(monkeypatch, attachments, "confirm_resident", closing)
    assert await ss.reconcile_residents(app, deadline=deadline) == [claim.id]
    assert held == [claim.container_id]
    if case == "unproved":
        assert claim.id in host.registry.retained and host.registry.external_slots() == 1
        adapter.fence = fence
    else:
        assert claim.id not in host.registry.retained and host.registry.external_slots() == 0
        host.registry._require_restored(instance)
    assert await host.reconcile() is True
    assert host.registry.external_slots() == 0
    host.registry._require_restored(instance)
