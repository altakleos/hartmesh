"""Resident preparation barriers with a real registry and no native effects."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from _sandbox_provider_fakes import _make_provider
from _storage_spaces_test_support import EveryHomeMoved
from test_agent_execution_runtime import execution as make_execution

from deerflow.agent_instances import runtime
from deerflow.agent_instances.contract import AgentDenied, ResidentFilesFull, ResidentStartFailed
from deerflow.agent_instances.residents import ResidentRegistry
from deerflow.spaces.attachments import AttachmentPending, ResourceMount


def setup(tmp_path, monkeypatch):
    provider, _backend = _make_provider(tmp_path, monkeypatch)
    adapter = SimpleNamespace(host_id="host", _same_host=Mock())
    attached = SimpleNamespace(id="d" * 32, container_id="e" * 64)
    mounts = SimpleNamespace(
        provider=adapter,
        resume=AsyncMock(return_value=None),
        attach=AsyncMock(return_value=attached),
        inspect_preparation=AsyncMock(return_value=None),
        contain_host=AsyncMock(return_value=False),
        unfenced=AsyncMock(return_value=None),
        container_state=AsyncMock(return_value="unknown"),
    )
    manager = SimpleNamespace(task_runs=Mock(return_value={}))
    registry = ResidentRegistry(attachments=mounts, provider=provider, run_manager=manager, settle=AsyncMock(return_value=[]), owner_of=AsyncMock(return_value=None), replicas=2, idle_timeout=600)
    files = SimpleNamespace(quota=AsyncMock(return_value={"available_bytes": 32 << 20, "available_inodes": 1024}), moved_homes=EveryHomeMoved())
    authority = SimpleNamespace(instances=SimpleNamespace(files=files, residents=registry), validate=AsyncMock())
    execution = replace(make_execution(), authority=authority)
    environment = runtime.ExecutionEnvironment(execution)
    monkeypatch.setattr(runtime, "current_environment", lambda: environment)
    monkeypatch.setattr(runtime, "qualified_attachments", AsyncMock(return_value=(provider, mounts)))
    from deerflow.agent_instances import public_skills

    monkeypatch.setattr(public_skills, "capture_public_skills", lambda *_args: SimpleNamespace(revision="capture", files=[]))
    config = SimpleNamespace()
    sandbox = SimpleNamespace(id=attached.id, close=Mock(), requires_container_recycle=False, execution_outcome_uncertain=False)
    client = runtime.InstanceSandboxProvider(execution, sandbox, app_config=config, skill_revision="capture")

    async def prepare_client(*_args, **_kwargs):
        assert not registry.entry(execution.instance).lock.locked()
        assert environment.attachment_id == attached.id
        return client

    monkeypatch.setattr(runtime, "_prepare_client", prepare_client, raising=False)
    return execution, environment, registry, mounts, attached, config, client


async def prepare(parts):
    execution, _environment, _registry, _mounts, _attached, config, _client = parts
    return await runtime.prepare_environment(execution, app_config=config, run_id="run")


@pytest.mark.anyio
async def test_start_notifies_each_waiting_run_and_clears_on_failure(tmp_path, monkeypatch):
    parts = setup(tmp_path, monkeypatch)
    execution, environment, registry, mounts, *_ = parts
    entry = registry.entry(execution.instance)
    events = []

    def watch(name):
        def begin():
            events.append((name, True))
            return lambda: events.append((name, False))

        return begin

    environment.synth_start = watch("lead")

    async def fail(**kwargs):
        assert events == [("lead", True)]
        with entry.watch_start("peer", watch("peer"), 2):
            assert events[-1] == ("peer", True)
            with entry.watch_start("third", watch("third"), 2):
                assert len(events) == 2
            raise OSError("start failed")

    mounts.attach.side_effect = fail
    from deerflow.agent_instances.contract import ResidentStartFailed

    with pytest.raises(ResidentStartFailed):
        await prepare(parts)
    assert events == [("lead", True), ("peer", True), ("peer", False), ("lead", False)]
    assert not entry.start_watchers


@pytest.mark.anyio
async def test_replacement_start_outlives_previous_probe(tmp_path, monkeypatch):
    from contextlib import ExitStack

    execution, _, registry, *_ = setup(tmp_path, monkeypatch)
    entry = registry.entry(execution.instance)
    events = []
    registry.claim_use(execution.instance, "lead")
    with ExitStack() as first, ExitStack() as second:
        first.enter_context(entry.announce_start(2))
        peer = ExitStack()
        peer.enter_context(entry.watch_start("peer", Mock(return_value=Mock()), 2))
        with entry.watch_start("late", lambda: events.append("begin") or (lambda: events.append("done")), 2):
            assert not events
            peer.close()
            registry.claim_use(execution.instance, "late")
            assert events == ["begin"]
            first.close()
            assert events == ["begin", "done"]
            events.clear()
            second.enter_context(entry.announce_start(2))
            assert events == ["begin"]
            with ExitStack() as replacement:
                replacement.enter_context(entry.announce_start(2))
                second.close()
                assert events == ["begin", "begin", "done"]
            assert events[-2:] == ["done", "done"]


@pytest.mark.anyio
async def test_task_promise_keeps_its_start_notice_while_chat_waits(tmp_path, monkeypatch):
    execution, _, registry, *_ = setup(tmp_path, monkeypatch)
    entry = registry.entry(execution.instance)
    reservation = await registry.admit(execution.instance, work=True)
    registry.bind(reservation, "scheduled")
    registry.claim_use(execution.instance, "starter")
    shown = []
    with entry.announce_start(2):
        with entry.watch_start("chat", lambda: shown.append("chat") or Mock(), 2, reservations=registry.reservations):
            assert not shown
            with entry.watch_start("task", lambda: shown.append("task") or Mock(), 2, reservations=registry.reservations, attempt_id="scheduled"):
                assert shown == ["task"]
                registry.claim_use(execution.instance, "task", attempt_id="scheduled")
                assert entry.users == {"starter", "task"}


@pytest.mark.anyio
@pytest.mark.parametrize("timeout", [120, 180])
async def test_waiting_peers_see_start_until_probe_settles(tmp_path, monkeypatch, timeout):
    from contextlib import ExitStack

    import httpx

    from deerflow.config.app_config import AppConfig

    real_client = runtime._prepare_client
    execution, environment, registry, _, attached, *_ = setup(tmp_path, monkeypatch)
    entry = registry.entry(execution.instance)
    events = []
    clock = [0.0]
    environment.synth_start = lambda: events.append("lead") or (lambda: events.append("lead done"))
    monkeypatch.setattr(runtime, "_prepare_client", real_client)
    monkeypatch.setattr(runtime, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda delay: clock.__setitem__(0, clock[0] + delay)))
    monkeypatch.setattr(registry.provider, "sandbox_ready_timeout", lambda: timeout)
    probe = httpx.MockTransport(lambda _: httpx.Response(200 if clock[0] >= 130 else 503))
    monkeypatch.setattr("deerflow.agent_instances.docker_transport.DockerControlTransport", lambda _: probe)
    sdk = SimpleNamespace(id=attached.id, execute_command=Mock(return_value="HARTMESH_HOME_READY"), close=Mock(), requires_container_recycle=False, execution_outcome_uncertain=False)
    at_layout = []
    monkeypatch.setattr("deerflow.community.aio_sandbox.aio_sandbox.AioSandbox", lambda *args, **kwargs: at_layout.append(list(events)) or sdk)
    offload = runtime.run_file_io

    with ExitStack() as watching:

        async def observe(func, *args, **kwargs):
            if getattr(func, "__name__", "") == "ready":
                watching.enter_context(entry.watch_start("peer", lambda: events.append("peer") or (lambda: events.append("peer done")), 2))
            return await offload(func, *args, **kwargs)

        monkeypatch.setattr(runtime, "run_file_io", observe)
        config = AppConfig(sandbox={"use": "deerflow.sandbox.local:LocalSandboxProvider"})
        if timeout == 120:
            with pytest.raises(ResidentStartFailed):
                await runtime.prepare_environment(execution, app_config=config, run_id="run")
        else:
            await runtime.prepare_environment(execution, app_config=config, run_id="run")
        assert clock[0] == min(timeout, 130)
        assert events == ["lead", "peer", "lead done", "peer done"]
        assert at_layout == ([] if timeout == 120 else [events])


@pytest.mark.anyio
async def test_hold_after_resume_does_not_begin_preparation(tmp_path, monkeypatch):
    from deerflow.agent_instances import resident_preparation
    from deerflow.agent_instances.contract import ResidentRestarting

    parts = setup(tmp_path, monkeypatch)
    execution, environment, registry, mounts, *_ = parts
    monkeypatch.setattr(resident_preparation, "_check_hold", AsyncMock(side_effect=[None, ResidentRestarting(execution.instance.name)]))
    with pytest.raises(ResidentRestarting):
        await prepare(parts)
    mounts.resume.assert_awaited_once()
    mounts.attach.assert_not_awaited()
    assert registry.entry(execution.instance).preparation is None
    assert not environment.recycle_required


@pytest.mark.anyio
@pytest.mark.parametrize("phase", ["readiness", "layout"])
async def test_hold_during_client_setup_retires_attachment(tmp_path, monkeypatch, phase):
    import httpx

    from deerflow.agent_instances import resident_preparation
    from deerflow.agent_instances.contract import ExecutionUnavailable
    from deerflow.config.app_config import AppConfig

    prepare_client = runtime._prepare_client
    execution, environment, registry, mounts, attached, *_ = setup(tmp_path, monkeypatch)
    config = AppConfig(sandbox={"use": "deerflow.sandbox.local:LocalSandboxProvider"})
    held = False
    execution.authority.instances.operator_hold = lambda: held

    def ready(_request):
        nonlocal held
        held = phase == "readiness"
        return httpx.Response(200)

    def layout(_command):
        nonlocal held
        held = True
        return "HARTMESH_HOME_READY"

    sandbox = Mock(execute_command=Mock(side_effect=layout))
    monkeypatch.setattr(runtime, "_prepare_client", prepare_client)
    monkeypatch.setattr("deerflow.agent_instances.docker_transport.DockerControlTransport", lambda _id: httpx.MockTransport(ready))
    monkeypatch.setattr("deerflow.community.aio_sandbox.aio_sandbox.AioSandbox", lambda *args, **kwargs: sandbox)
    with pytest.raises(ExecutionUnavailable):
        await resident_preparation.acquire_resident(execution, environment, registry, baseline_provider=registry.provider, app_config=config, run_id="run", capture=SimpleNamespace(revision="sample", files=[]))
    assert sandbox.execute_command.call_count == (0 if phase == "readiness" else 1)
    sandbox.close.assert_called_once()
    mounts.contain_host.assert_awaited_with(attached.id, "start-failed")


@pytest.mark.anyio
@pytest.mark.parametrize("failure", ["layout", "copy", "uncertain"])
async def test_on_demand_setup_failure_keeps_peer_and_retries_only_if_safe(tmp_path, monkeypatch, failure):
    import httpx

    from deerflow.agent_instances import resident_preparation
    from deerflow.agent_instances.contract import ResidentRestarting
    from deerflow.config.app_config import AppConfig

    prepare_client = runtime._prepare_client
    execution, environment, registry, mounts, attached, *_ = setup(tmp_path, monkeypatch)
    agent = execution.instance
    registry.claim_use(agent, "peer")
    registry.claimed(agent, attached.id)
    mounts.resume.return_value = attached
    monkeypatch.setattr(runtime, "_prepare_client", prepare_client)
    monkeypatch.setattr("deerflow.agent_instances.docker_transport.DockerControlTransport", lambda _id: httpx.MockTransport(lambda _request: httpx.Response(200)))
    sdk = SimpleNamespace(
        id=attached.id,
        execute_command=Mock(return_value="missing" if failure == "layout" else "HARTMESH_HOME_READY"),
        update_file=Mock(),
        download_file=Mock(return_value=b"changed"),
        close=Mock(),
        requires_container_recycle=False,
        execution_outcome_uncertain=failure == "uncertain",
    )
    monkeypatch.setattr("deerflow.community.aio_sandbox.aio_sandbox.AioSandbox", lambda *args, **kwargs: sdk)
    config = AppConfig(sandbox={"use": "deerflow.sandbox.local:LocalSandboxProvider"})
    capture = SimpleNamespace(revision="example", files=[("guide.txt", b"sample")])

    async def acquire():
        return await resident_preparation.acquire_resident(execution, environment, registry, baseline_provider=registry.provider, app_config=config, run_id="request", capture=capture)

    with pytest.raises(ResidentStartFailed):
        await acquire()
    sdk.close.assert_called_once()
    entry = registry.entry(agent)
    assert entry.users == {"peer"}
    assert environment.attachment_id is None and not environment.recycle_required
    mounts.contain_host.assert_not_awaited()
    if failure == "uncertain":
        with pytest.raises(ResidentRestarting):
            await acquire()
        await registry.run_ended(agent.id, agent.home_id, "peer", attached.id, False)
        mounts.contain_host.assert_awaited_once_with(attached.id, "start-failed")
        return
    assert entry.recycle_reason is None
    sdk.execute_command.return_value = "HARTMESH_HOME_READY"
    sdk.download_file.return_value = b"sample"
    client = await acquire()
    assert environment.attachment_id == attached.id and client.skill_revision == "example"
    assert entry.users == {"peer", "request"}
    await registry.run_ended(agent.id, agent.home_id, "peer", attached.id, False)
    await registry.run_ended(agent.id, agent.home_id, "request", attached.id, False)
    mounts.contain_host.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("stop", [True, False])
@pytest.mark.parametrize("wake", [True, False])
async def test_capacity_wait_ends_while_home_locked(tmp_path, monkeypatch, stop, wake):
    from deerflow.agent_instances.contract import ResidentRunLimit

    parts = setup(tmp_path, monkeypatch)
    execution, _, registry, *_ = parts
    registry.provider._config["capacity_wait_timeout"] = 30 if stop else 0.15
    registry.max_runs_per_synth_sandbox = 1
    registry.claim_use(execution.instance, "other")
    entry = registry.entry(execution.instance)
    task = asyncio.create_task(prepare(parts))
    try:
        async with asyncio.timeout(3):
            while not entry.waiters:
                assert not task.done()
                await asyncio.sleep(0)
            async with entry.lock:
                if wake:
                    registry.release_use(entry.home_id, "other")
                    while entry.waiters:
                        assert not task.done()
                        await asyncio.sleep(0)
                if stop:
                    task.cancel()
                done, _ = await asyncio.wait({task}, timeout=1)
                assert done
                with pytest.raises(asyncio.CancelledError if stop else ResidentRunLimit):
                    await task
                assert not entry.waiters and "run" not in entry.users
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.anyio
async def test_revalidation_cannot_claim_after_timeout(tmp_path, monkeypatch):
    from deerflow.agent_instances import resident_preparation
    from deerflow.agent_instances.contract import ResidentRunLimit

    parts = setup(tmp_path, monkeypatch)
    execution, _, registry, *_ = parts
    registry.max_runs_per_synth_sandbox = 1
    registry.claim_use(execution.instance, "other")
    entry = registry.entry(execution.instance)
    clock = [0]
    monkeypatch.setattr(resident_preparation, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr("deerflow.agent_instances.residents.time", resident_preparation.time)

    async def validate(*args):
        if execution.authority.validate.await_count == 2:
            clock[0] += 60
            registry.release_use(entry.home_id, "other")

    execution.authority.validate.side_effect = validate
    task = asyncio.create_task(prepare(parts))
    while not entry.waiters:
        assert not task.done()
        await asyncio.sleep(0)
    entry.wake_waiters()
    with pytest.raises(ResidentRunLimit):
        await task
    assert not entry.users and not registry.slots


@pytest.mark.anyio
async def test_use_wait_spends_the_same_deadline_as_external_capacity(tmp_path, monkeypatch):
    from deerflow.agent_instances import resident_preparation

    parts = setup(tmp_path, monkeypatch)
    execution, _, registry, _, _, _, client = parts
    registry.max_runs_per_synth_sandbox = 1
    registry.provider._config["capacity_wait_timeout"] = 5
    registry.claim_use(execution.instance, "holder")
    entry = registry.entry(execution.instance)
    clock = [100.0]
    monkeypatch.setattr(resident_preparation, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr("deerflow.agent_instances.residents.time", resident_preparation.time)
    options = []
    original = registry.provider.admit_external_async

    async def record(*args, **kwargs):
        options.append(kwargs["deadline"])
        return await original(*args, **kwargs)

    monkeypatch.setattr(registry.provider, "admit_external_async", record)
    task = asyncio.create_task(prepare(parts))
    async with asyncio.timeout(3):
        while not entry.waiters:
            assert not task.done()
            await asyncio.sleep(0.005)
        clock[0] += 4
        registry.release_use(entry.home_id, "holder")
        assert await task is client
    assert options == [105.0]


@pytest.mark.anyio
@pytest.mark.parametrize("managed", [False, True])
@pytest.mark.parametrize("resume", [False, True])
async def test_fresh_attach_marks_workspace_starting_before_the_container_is_created(tmp_path, monkeypatch, managed, resume):
    from contextlib import contextmanager

    from deerflow.agent_instances import resident_preparation
    from deerflow.runtime.turn_phases import TurnPhase

    parts = setup(tmp_path, monkeypatch)
    admitted, _environment, _registry, mounts, attached, config, client = parts
    spans = []
    active = []

    @contextmanager
    def span(phase):
        spans.append(phase)
        active.append(phase)
        try:
            yield
        finally:
            active.pop()

    async def attach(**_kwargs):
        assert active == [TurnPhase.SANDBOX_CREATE]
        return attached

    mounts.attach.side_effect = attach
    mounts.resume.return_value = attached if resume else None
    monkeypatch.setattr(runtime, "phase_span", span, raising=False)
    monkeypatch.setattr(resident_preparation, "phase_span", span)
    monkeypatch.setattr(runtime, "_prepare_client", AsyncMock(return_value=client))
    if not managed:
        admitted.authority.instances.residents = None
    assert await runtime.prepare_environment(admitted, app_config=config, run_id="run") is client
    assert spans == ([] if resume else [TurnPhase.SANDBOX_CREATE]) and not active
    assert mounts.attach.await_count == (0 if resume else 1)


@pytest.mark.anyio
async def test_new_preparation_claims_exact_attachment_before_client_and_publishes_handoff(tmp_path, monkeypatch):
    parts = setup(tmp_path, monkeypatch)
    execution, environment, registry, mounts, attached, _config, client = parts
    assert await prepare(parts) is client
    assert environment.provider is client and environment.attachment_id == attached.id
    entry = registry.entry(execution.instance)
    assert entry.attachment_id == attached.id and entry.preparation is None
    assert registry.slots == {execution.instance.home_id}
    mounts.attach.assert_awaited_once()
    assert mounts.attach.call_args.kwargs["resources"] == [ResourceMount(execution.instance.home_id, 1, "home", True)]


@pytest.mark.anyio
async def test_full_home_never_invokes_attach_and_clears_only_preinvocation_claim(tmp_path, monkeypatch):
    parts = setup(tmp_path, monkeypatch)
    execution, _environment, registry, mounts, *_ = parts
    execution.authority.instances.files.quota.return_value["available_bytes"] = 1
    with pytest.raises(ResidentFilesFull):
        await prepare(parts)
    assert registry.entry(execution.instance).preparation is None and not registry.slots
    mounts.attach.assert_not_awaited()
    mounts.inspect_preparation.assert_not_awaited()
    mounts.contain_host.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("host_ok", [False, True])
async def test_drained_failed_attach_without_intent_needs_fresh_host_proof_to_clear_claim(tmp_path, monkeypatch, host_ok):
    parts = setup(tmp_path, monkeypatch)
    execution, _environment, registry, mounts, *_ = parts
    mounts.attach.side_effect = RuntimeError("failed start")
    if not host_ok:
        mounts.provider._same_host.side_effect = RuntimeError("unconfirmed host")
    with pytest.raises(ResidentStartFailed):
        await prepare(parts)
    entry = registry.entry(execution.instance)
    assert (entry.preparation is None) == host_ok
    assert bool(registry.slots) != host_ok
    mounts.unfenced.assert_not_awaited()
    mounts.contain_host.assert_not_awaited()
    assert mounts.inspect_preparation.call_args.kwargs["host_id"] == "host"


@pytest.mark.anyio
async def test_unreadable_attach_result_retains_opaque_claim_and_slot(tmp_path, monkeypatch):
    parts = setup(tmp_path, monkeypatch)
    execution, environment, registry, mounts, *_ = parts
    mounts.attach.side_effect = RuntimeError("commit outcome unknown")
    mounts.inspect_preparation.side_effect = RuntimeError("SQL unavailable")
    with pytest.raises(ResidentStartFailed):
        await prepare(parts)
    assert registry.entry(execution.instance).preparation is not None
    assert registry.slots == {execution.instance.home_id} and environment.attachment_id is None
    mounts.unfenced.assert_not_awaited()
    mounts.contain_host.assert_not_awaited()


@pytest.mark.anyio
async def test_matching_durable_row_retains_actual_cleanup_identity_after_attach_error(tmp_path, monkeypatch):
    parts = setup(tmp_path, monkeypatch)
    execution, environment, registry, mounts, attached, *_ = parts
    mounts.attach.side_effect = RuntimeError("result lost")
    mounts.inspect_preparation.return_value = SimpleNamespace(id=attached.id, phase="pending")
    with pytest.raises(ResidentStartFailed):
        await prepare(parts)
    assert environment.attachment_id == attached.id and environment.recycle_required
    assert registry.entry(execution.instance).attachment_id == attached.id
    assert registry.entry(execution.instance).preparation is None
    mounts.contain_host.assert_awaited_once_with(attached.id, "start-failed")
    mounts.unfenced.assert_not_awaited()


@pytest.mark.anyio
async def test_repeated_cancellation_drains_attach_and_preserves_returned_client_handoff(tmp_path, monkeypatch):
    parts = setup(tmp_path, monkeypatch)
    execution, environment, registry, mounts, attached, _config, client = parts
    entered, release = asyncio.Event(), asyncio.Event()

    async def attach(**_kwargs):
        entered.set()
        await release.wait()
        return attached

    mounts.attach.side_effect = attach
    task = asyncio.create_task(prepare(parts))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done() and registry.entry(execution.instance).lock.locked()
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert environment.provider is client and environment.attachment_id == attached.id
        assert not registry.entry(execution.instance).lock.locked()
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.anyio
@pytest.mark.parametrize("stop", [True, False])
async def test_idle_eviction_cannot_outlive_a_capacity_wait(tmp_path, monkeypatch, stop):
    from test_resident_registry import instance

    from deerflow.agent_instances.contract import ResidentBusy

    parts = setup(tmp_path, monkeypatch)
    execution, _, registry, mounts, *_ = parts
    provider = registry.provider
    provider._config.update(replicas=1, capacity_wait_timeout=30 if stop else 0.25)
    provider.external_slots = registry.external_slots
    provider.evict_external = registry.evict_external
    idle = instance("idle")
    registry.claimed(idle, "old")
    async with registry.entry(idle).lock:
        task = asyncio.create_task(prepare(parts))
        async with asyncio.timeout(3):
            while not registry._evictions:
                assert not task.done()
                await asyncio.sleep(0.001)
        if stop:
            task.cancel()
        done, _ = await asyncio.wait({task}, timeout=1)
    with pytest.raises(asyncio.CancelledError if stop else ResidentBusy):
        await task
    mounts.contain_host.assert_not_awaited()
    assert done and not registry._evictions
    assert not registry.entry(execution.instance).users


@pytest.mark.anyio
@pytest.mark.parametrize("locked", [False, True])
async def test_immediate_eviction_only_uses_an_available_lock(tmp_path, monkeypatch, locked):
    from test_resident_registry import instance

    from deerflow.agent_instances.contract import ResidentBusy

    parts = setup(tmp_path, monkeypatch)
    _, _, registry, mounts, *_ = parts
    provider = registry.provider
    provider._config.update(replicas=1, capacity_wait_timeout=0)
    provider.external_slots = registry.external_slots
    provider.evict_external = registry.evict_external
    idle = instance("idle")
    registry.claimed(idle, "old")
    if locked:
        async with registry.entry(idle).lock:
            async with asyncio.timeout(2):
                with pytest.raises(ResidentBusy):
                    await prepare(parts)
        mounts.contain_host.assert_not_awaited()
    else:

        async def contain(attachment_id, reason):
            await registry.contained(attachment_id, [idle.home_id], reason)
            return True

        mounts.contain_host.side_effect = contain
        await prepare(parts)
        mounts.contain_host.assert_awaited_once_with("old", "idle")


@pytest.mark.anyio
async def test_stop_ends_the_wait_for_a_place_and_leaves_the_home_free(tmp_path, monkeypatch):
    parts = setup(tmp_path, monkeypatch)
    execution, _environment, registry, mounts, *_ = parts
    provider = registry.provider
    provider._config["capacity_wait_timeout"] = 60
    held = [provider.acquire("holder-a", user_id="other"), provider.acquire("holder-b", user_id="other")]
    task = asyncio.create_task(prepare(parts))
    deadline = asyncio.get_running_loop().time() + 15
    while not getattr(provider, "_capacity_async_waiters", None):
        assert asyncio.get_running_loop().time() < deadline and not task.done()
        await asyncio.sleep(0.005)
    assert not registry.entry(execution.instance).lock.locked()
    assert registry.entry(execution.instance).users == {"run"}
    task.cancel()
    done, _pending = await asyncio.wait({task}, timeout=15)
    assert done and task.cancelled(), "Stop did not end the wait"
    entry = registry.entry(execution.instance)
    assert entry.preparation is None and not entry.lock.locked() and not registry.slots and not entry.users
    assert provider._capacity_async_waiters == []
    mounts.attach.assert_not_awaited()

    # The next conversation of the same synth starts as soon as a place is free.
    provider.destroy(held[0])
    assert await asyncio.wait_for(prepare(parts), 15) is parts[-1]
    assert registry.slots == {execution.instance.home_id}


@pytest.mark.anyio
async def test_hold_appearing_during_slot_wait_prevents_resume_and_attach(tmp_path, monkeypatch):
    from deerflow.agent_instances.contract import ExecutionUnavailable

    parts = setup(tmp_path, monkeypatch)
    execution, _, registry, mounts, *_ = parts
    take_slot = registry.take_slot

    async def hold(*args, **kwargs):
        await take_slot(*args, **kwargs)
        mounts.resume.reset_mock()
        execution.authority.instances.operator_hold = lambda: True

    monkeypatch.setattr(registry, "take_slot", hold)
    with pytest.raises(ExecutionUnavailable) as refused:
        await prepare(parts)
    assert refused.value.extra["execution_reason"] == "operator-hold"
    mounts.attach.assert_not_awaited()
    mounts.resume.assert_not_awaited()


@pytest.mark.anyio
async def test_authority_revoked_during_capacity_wait_is_rechecked_before_attach(tmp_path, monkeypatch):
    parts = setup(tmp_path, monkeypatch)
    execution, _environment, registry, mounts, *_ = parts
    original = registry.take_slot

    async def take_slot(*args, **kwargs):
        await original(*args, **kwargs)
        execution.authority.validate.side_effect = AgentDenied("revoked")

    monkeypatch.setattr(registry, "take_slot", take_slot)
    with pytest.raises(AgentDenied, match="revoked"):
        await prepare(parts)
    assert registry.entry(execution.instance).preparation is None and not registry.slots
    mounts.attach.assert_not_awaited()


@pytest.mark.anyio
async def test_readiness_failure_requests_exact_recycle_outside_home_lock(tmp_path, monkeypatch):
    parts = setup(tmp_path, monkeypatch)
    execution, environment, registry, mounts, attached, *_ = parts

    async def failed(*_args, **_kwargs):
        assert not registry.entry(execution.instance).lock.locked()
        raise RuntimeError("not ready")

    monkeypatch.setattr(runtime, "_prepare_client", failed)
    with pytest.raises(ResidentStartFailed):
        await prepare(parts)
    assert environment.attachment_id == attached.id and environment.recycle_required
    mounts.contain_host.assert_awaited_once_with(attached.id, "start-failed")


@pytest.mark.anyio
async def test_final_authorization_denial_closes_client_and_never_recycles_workspace(tmp_path, monkeypatch):
    parts = setup(tmp_path, monkeypatch)
    execution, environment, _registry, mounts, _attached, _config, client = parts
    execution.authority.validate.side_effect = [None, None, AgentDenied("late revoked")]
    with pytest.raises(AgentDenied, match="late revoked"):
        await prepare(parts)
    assert environment.provider is client and not environment.recycle_required
    client.sandbox.close.assert_called_once()
    mounts.contain_host.assert_not_awaited()


@pytest.mark.anyio
async def test_undersized_resident_does_not_close_over_a_peer(tmp_path, monkeypatch):
    from deerflow.agent_instances import resident_preparation
    from deerflow.spaces.docker import ResidentSettingsChanged

    parts = setup(tmp_path, monkeypatch)
    execution, _environment, registry, mounts, attached, *_ = parts
    monkeypatch.setattr(resident_preparation, "RESUME_RETRY_SECONDS", 0)
    registry.claim_use(execution.instance, "peer")
    registry.claimed(execution.instance, attached.id)
    pending = AttachmentPending("refused")
    pending.__cause__ = ResidentSettingsChanged(("shell capacity",))
    mounts.resume.side_effect = pending
    mounts.unfenced.return_value = SimpleNamespace(id=attached.id, phase="active", container_id=attached.container_id)
    mounts.container_state.return_value = "running"
    with pytest.raises(ResidentStartFailed):
        await prepare(parts)
    mounts.contain_host.assert_not_awaited()
    mounts.attach.assert_not_awaited()
    assert registry.entry(execution.instance).attachment_id == attached.id


@pytest.mark.anyio
@pytest.mark.parametrize("outcome", ["stop", "timeout", "full", "success", "revoked", "restarting"])
async def test_wait_for_use_without_home_lock_or_extra_place(tmp_path, monkeypatch, outcome):
    from deerflow.agent_instances.contract import ResidentRestarting, ResidentRunLimit

    parts = setup(tmp_path, monkeypatch)
    execution, _, registry, mounts, attached, _, client = parts
    registry.provider._config["capacity_wait_timeout"] = 0 if outcome == "timeout" else 30
    agent = execution.instance
    entry = registry.entry(agent)
    registry.claimed(agent, attached.id)
    mounts.resume.return_value = attached
    for run in ("one", "two"):
        registry.claim_use(agent, run)
    task = asyncio.create_task(prepare(parts))
    if outcome == "timeout":
        with pytest.raises(ResidentRunLimit):
            await task
        assert entry.users == {"one", "two"}
        await registry.run_ended(agent.id, agent.home_id, "one", attached.id, False)
        assert await prepare(parts) is client
        return
    async with asyncio.timeout(3):
        while not entry.waiters:
            assert not task.done()
            await asyncio.sleep(0.005)
        assert not entry.lock.locked() and entry.users == {"one", "two"}
        assert registry.external_slots() == 1
        if outcome == "stop":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert entry.users == {"one", "two"}
        elif outcome == "restarting":
            await registry.request_recycle(agent.id, agent.home_id, attached.id, "start-failed")
            with pytest.raises(ResidentRestarting):
                await task
            assert entry.users == {"one", "two"}
        else:
            if outcome == "full":
                execution.authority.instances.files.quota.return_value["available_bytes"] = 1
            if outcome == "revoked":
                execution.authority.validate.side_effect = AgentDenied("revoked")
            await registry.run_ended(agent.id, agent.home_id, "one", attached.id, False)
            if outcome in {"full", "revoked"}:
                with pytest.raises(ResidentFilesFull if outcome == "full" else AgentDenied):
                    await task
                assert entry.users == {"two"}
                mounts.resume.assert_not_called()
            else:
                assert await task is client
                assert entry.users == {"two", "run"}
        assert not entry.waiters
        mounts.attach.assert_not_called()
        mounts.contain_host.assert_not_called()


@pytest.mark.anyio
async def test_resume_unknown_liveness_exhausts_retries_without_containment(tmp_path, monkeypatch):
    parts = setup(tmp_path, monkeypatch)
    execution, _environment, registry, mounts, attached, *_ = parts
    mounts.resume.side_effect = AttachmentPending("verification failed")
    mounts.unfenced.return_value = SimpleNamespace(id=attached.id, phase="active", container_id=attached.container_id)
    registry.claimed(execution.instance, attached.id)
    from deerflow.agent_instances import resident_preparation

    monkeypatch.setattr(resident_preparation, "RESUME_RETRY_SECONDS", 0)
    with pytest.raises(ResidentStartFailed):
        await prepare(parts)
    assert mounts.resume.await_count == 4
    mounts.contain_host.assert_not_awaited()
    mounts.attach.assert_not_awaited()


@pytest.mark.anyio
async def test_resume_scope_mismatch_never_adopts_or_contains_unrelated_attachment(tmp_path, monkeypatch):
    parts = setup(tmp_path, monkeypatch)
    execution, _environment, registry, mounts, *_ = parts
    mounts.resume.side_effect = AttachmentPending("pending row")
    mounts.unfenced.side_effect = AttachmentPending("foreign actor or extra mount")
    with pytest.raises(ResidentStartFailed):
        await prepare(parts)
    assert registry.entry(execution.instance).attachment_id is None
    assert mounts.unfenced.call_args.kwargs == {
        "actor": execution.instance.principal,
        "resources": [ResourceMount(execution.instance.home_id, 1, "home", True)],
        "host_id": "host",
    }
    mounts.contain_host.assert_not_awaited()
    mounts.attach.assert_not_awaited()


@pytest.mark.anyio
async def test_failed_qualification_maps_to_start_failed_before_any_home_lock(tmp_path, monkeypatch):
    from deerflow.spaces.docker import StorageHostUnqualified

    parts = setup(tmp_path, monkeypatch)
    _execution, _environment, registry, mounts, *_ = parts
    monkeypatch.setattr(runtime, "qualified_attachments", AsyncMock(side_effect=StorageHostUnqualified("not qualified")))
    with pytest.raises(ResidentStartFailed):
        await prepare(parts)
    assert not registry.homes
    mounts.resume.assert_not_awaited()


@pytest.mark.anyio
async def test_final_denial_survives_client_close_failure_and_records_cleanup_uncertainty(tmp_path, monkeypatch):
    parts = setup(tmp_path, monkeypatch)
    execution, environment, _registry, mounts, _attached, _config, client = parts
    execution.authority.validate.side_effect = [None, None, AgentDenied("late revoked")]
    client.sandbox.close.side_effect = RuntimeError("close failed")
    with pytest.raises(AgentDenied, match="late revoked"):
        await prepare(parts)
    assert environment.provider is client and environment.recycle_required
    mounts.contain_host.assert_not_awaited()


@pytest.mark.anyio
async def test_two_first_preparations_serialize_attachment_selection_then_share_one_workspace(tmp_path, monkeypatch):
    parts = setup(tmp_path, monkeypatch)
    execution, first_environment, registry, mounts, attached, config, _client = parts
    second_environment = runtime.ExecutionEnvironment(execution)
    monkeypatch.setattr(runtime, "current_environment", lambda: runtime._environment.get())
    entered, release = asyncio.Event(), asyncio.Event()
    mounts.resume.side_effect = [None, attached]

    async def attach(**_kwargs):
        entered.set()
        await release.wait()
        return attached

    async def prepare_client(*_args, **_kwargs):
        assert not registry.entry(execution.instance).lock.locked()
        return SimpleNamespace(sandbox=SimpleNamespace(id=attached.id), close=Mock())

    async def scoped(environment, run_id):
        token = runtime._environment.set(environment)
        try:
            return await runtime.prepare_environment(execution, app_config=config, run_id=run_id)
        finally:
            runtime._environment.reset(token)

    mounts.attach.side_effect = attach
    monkeypatch.setattr(runtime, "_prepare_client", prepare_client)
    first = asyncio.create_task(scoped(first_environment, "first"))
    second = None
    try:
        await asyncio.wait_for(entered.wait(), 2)
        second = asyncio.create_task(scoped(second_environment, "second"))
        await asyncio.sleep(0.02)
        assert mounts.resume.await_count == 1 and not second.done()
        release.set()
        await asyncio.gather(first, second)
        mounts.attach.assert_awaited_once()
        assert first_environment.attachment_id == second_environment.attachment_id == attached.id
        assert first_environment.provider is not second_environment.provider
    finally:
        release.set()
        await asyncio.gather(*(task for task in (first, second) if task is not None), return_exceptions=True)


@pytest.mark.anyio
async def test_cancellation_during_client_readiness_retains_handoff_without_holding_home_lock(tmp_path, monkeypatch):
    parts = setup(tmp_path, monkeypatch)
    execution, environment, registry, _mounts, _attached, _config, client = parts
    entered, release = asyncio.Event(), asyncio.Event()

    async def prepare_client(*_args, **_kwargs):
        assert not registry.entry(execution.instance).lock.locked()
        entered.set()
        await release.wait()
        return client

    monkeypatch.setattr(runtime, "_prepare_client", prepare_client)
    task = asyncio.create_task(prepare(parts))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert environment.provider is client
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
