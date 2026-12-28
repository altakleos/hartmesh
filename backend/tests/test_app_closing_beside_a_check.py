"""Saving, pausing or deleting a synth closes its workspace while the Gateway's periodic check runs.

Real SQL, journal and reservation gate; only Docker's replies are offline.
"""

import asyncio
import time
from contextlib import asynccontextmanager
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from _storage_spaces_test_support import ALICE, operation
from test_agent_instance_memory import setup_memory
from test_agent_instances import create, definition
from test_agent_instances import instances as instances
from test_gateway_resident_orphan_recovery import build, close
from test_native_create_bridge import fixture as fixture

from deerflow.agent_instances.lifecycle import InstanceLifecycle
from deerflow.persistence.agent_instances.model import AgentLifecycleRow


@asynccontextmanager
async def gateway(instances, fixture, tmp_path, monkeypatch):
    """One ready Gateway whose `docker stop` waits for the test."""
    from app.gateway import storage_spaces as ss
    from deerflow.agent_instances.bootstrap import BootstrapResult

    agents, _authority, _threads, sf, _memory = await setup_memory(instances)
    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(lambda c: AgentLifecycleRow.__table__.create(c, checkfirst=True))
    host, record, identity, objects, calls = await build(instances, fixture, tmp_path, missing=None)
    app, attachments, adapter = host.app, host.attachments, host.attachments.provider
    adapter.container_state = lambda container, _attachment: "running" if container in objects else "gone"
    attachments.on_contained = host.registry.contained
    agents.residents = host.registry
    monkeypatch.setattr(ss, "storage_state", AsyncMock(return_value=ss.StorageState("ready")))
    monkeypatch.setattr(ss, "get_agents_api_config", lambda: SimpleNamespace(enabled=True, synths=2, synths_per_user=2))
    monkeypatch.setattr(ss, "hold_present", lambda: False)
    app.state.chat_storage_host = SimpleNamespace(admission=host.admission)
    app.state.storage_recheck_wake = asyncio.Event()
    host.coordinator.result = BootstrapResult(True)
    host._startup_settled = True
    stopping, stop, backend = Event(), Event(), host.provider._backend
    engine, faults = backend._run, []

    def held(command, **kwargs):
        if command[1] == "stop":
            stopping.set()
            assert stop.wait(20)
            if faults:
                return SimpleNamespace(returncode=1, stdout="", stderr=faults.pop())
        return engine(command, **kwargs)

    backend._run = held
    tasks = []

    async def change(action, **options):
        """Begin what the app sends, and return once its Docker stop runs."""
        extra = {"definition": definition(soul="Another brief.")} if action == "adopt" else {}
        task = asyncio.create_task(
            InstanceLifecycle(agents).change(
                actor=ALICE, instance_id=identity.id, expected_generation=identity.generation, operation_id=operation(), action=action, runs_in_flight=lambda: host.registry.in_flight(identity.id), **extra, **options
            )
        )
        tasks.append(task)
        assert await asyncio.to_thread(stopping.wait, 20)
        return task

    async def ready(instance_id=None):
        return (await ss.execution_state(app, instance_id)).execution == "ready"

    try:
        assert await host.reconcile() is True and await ready()
        yield SimpleNamespace(host=host, app=app, ss=ss, attachments=attachments, identity=identity, record=record, objects=objects, calls=calls, stop=stop, faults=faults, change=change, ready=ready, wake=app.state.storage_recheck_wake)
    finally:
        stop.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        close(host)


@pytest.mark.asyncio
@pytest.mark.parametrize(("action", "running"), [("adopt", False), ("suspend", False), ("delete", False), ("suspend", True)])
async def test_a_closing_from_the_app_leaves_other_synths_available(instances, fixture, tmp_path, monkeypatch, caplog, action, running):
    from deerflow.agent_instances.contract import ResidentUnavailable

    async with gateway(instances, fixture, tmp_path, monkeypatch) as case:
        host, runs = case.host, ["live-run"] if running else []
        monkeypatch.setattr(host.registry, "in_flight", lambda _id: tuple(runs))
        saving = await case.change(action, only_if_idle=not running)
        started = time.monotonic()
        assert await host.reconcile() is True and await case.ready()
        assert await case.ss.reconcile_residents(case.app, deadline=started) == [], "A closing under way needs none of the check's time"
        await host.registry.reap()
        assert not saving.done() and "workspace unqualified" not in caplog.text
        # The container may still run: its place stays counted, and its own synth cannot start.
        assert case.objects and host.registry.external_slots() == 1
        with pytest.raises(ResidentUnavailable):
            host.registry._require_restored(case.identity)
        assert not host.registry.homes[case.identity.home_id].lock.locked() and not case.wake.is_set()
        case.stop.set()
        assert (await asyncio.wait_for(saving, 20))["complete"] is True
        assert not case.objects and not host.registry.retained and not case.attachments.closing and not case.attachments.uncontained
        if running:
            # The ended run gives its place back itself.
            runs.clear()
            await host.registry.run_ended(case.identity.id, case.identity.home_id, "live-run", None, False)
        assert host.registry.external_slots() == 0
        assert await case.ready() and case.wake.is_set(), "The check looks again when the closing ends"
        assert await host.reconcile() is True


@pytest.mark.asyncio
async def test_a_closing_that_fails_blocks_every_start_at_once(instances, fixture, tmp_path, monkeypatch, caplog):
    async with gateway(instances, fixture, tmp_path, monkeypatch) as case:
        saving = await case.change("suspend")
        assert await case.host.reconcile() is True
        case.faults.append("Daemon unavailable")
        case.stop.set()
        assert (await asyncio.wait_for(saving, 20))["complete"] is False
        assert not await case.ready() and "workspace unqualified (closing-unproved;" in caplog.text
        assert case.objects and case.host.registry.external_slots() == 1 and not case.attachments.closing
        assert case.wake.is_set()
        # The next check finishes it with its own proof.
        assert await case.host.reconcile() is True and await case.ready()
        assert not case.objects and case.host.registry.external_slots() == 0


@pytest.mark.asyncio
async def test_a_closing_that_fails_before_the_check_ends_is_not_published_ready(instances, fixture, tmp_path, monkeypatch):
    async with gateway(instances, fixture, tmp_path, monkeypatch) as case:
        saving, rows = await case.change("suspend"), case.host.reconcile_rows

        async def failing(**kwargs):
            pending = await rows(**kwargs)
            case.faults.append("Daemon unavailable")
            case.stop.set()
            await asyncio.wait_for(asyncio.shield(saving), 20)
            return pending

        with monkeypatch.context() as context:
            context.setattr(case.host, "reconcile_rows", failing)
            assert await case.host.reconcile() is False
        assert not await case.ready() and case.host.registry.external_slots() == 1


@pytest.mark.asyncio
async def test_a_closing_under_way_never_makes_an_unready_gateway_ready(instances, fixture, tmp_path, monkeypatch):
    async with gateway(instances, fixture, tmp_path, monkeypatch) as case:
        saving = await case.change("suspend")
        case.host._invalidate_workspace()
        assert await case.host.reconcile() is False and not await case.ready()
        case.stop.set()
        await asyncio.wait_for(saving, 20)
        assert case.wake.is_set() and await case.host.reconcile() is True and await case.ready()


@pytest.mark.asyncio
@pytest.mark.parametrize("ended", ["shutdown", "replaced"])
async def test_a_gateway_that_no_longer_answers_ignores_the_closing(instances, fixture, tmp_path, monkeypatch, caplog, ended):
    async with gateway(instances, fixture, tmp_path, monkeypatch) as case:
        saving = await case.change("suspend")
        assert await case.host.reconcile() is True
        with monkeypatch.context() as context:
            if ended == "shutdown":
                context.setattr(case.host, "_closing", True)
            else:
                context.setattr(case.app.state, "resident_runtime", object())
            case.faults.append("Daemon unavailable")
            case.stop.set()
            assert (await asyncio.wait_for(saving, 20))["complete"] is False
        assert "workspace unqualified" not in caplog.text and not case.wake.is_set()


@pytest.mark.asyncio
async def test_a_closing_that_fails_as_the_check_publishes_grants_nothing(instances, fixture, tmp_path, monkeypatch):
    """The check can go on before the loop reports the failed closing to the Gateway."""
    async with gateway(instances, fixture, tmp_path, monkeypatch) as case:
        closing = case.attachments.closing[case.record.attachment_id] = asyncio.get_running_loop().create_future()
        case.host._invalidate_workspace()

        async def last_read(_app):
            # Nothing is awaited from here to the publication.
            del case.attachments.closing[case.record.attachment_id]
            closing.set_result(False)
            return case.ss.StorageState("ready")

        with monkeypatch.context() as context:
            context.setattr(case.ss, "storage_state", last_read)
            assert await case.host.reconcile() is False and not case.host.workspace_qualified
        await asyncio.wait_for(case.wake.wait(), 5)
        assert not await case.ready() and case.host.registry.external_slots() == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("gap", ["container_state", "confirm_resident", "unreadable"])
async def test_a_closing_that_begins_while_the_check_looks_at_the_workspace(instances, fixture, tmp_path, monkeypatch, caplog, gap):
    async with gateway(instances, fixture, tmp_path, monkeypatch) as case:
        call = "container_state" if gap == "unreadable" else gap
        original, saving = getattr(case.attachments, call), []

        async def looking(*args, **kwargs):
            if not saving:
                saving.append(await case.change("suspend"))
                if gap == "confirm_resident":
                    # The confirmation waits for the closing's own transaction.
                    case.stop.set()
                if gap == "unreadable":
                    raise RuntimeError("Docker did not answer for a container it is stopping")
            return await original(*args, **kwargs)

        monkeypatch.setattr(case.attachments, call, looking)
        assert await case.host.reconcile() is True and await case.ready()
        assert saving and "workspace unqualified" not in caplog.text
        case.stop.set()
        assert (await asyncio.wait_for(saving[0], 20))["complete"] is True
        assert case.host.registry.external_slots() == 0 and not case.attachments.closing and not case.attachments.uncontained


@pytest.mark.asyncio
@pytest.mark.parametrize("under_way", [False, True])
async def test_the_next_check_follows_the_one_under_way(under_way):
    """The loop drops a wake that arrives during a pass, so that wake waits for the pass."""
    from app.gateway import storage_spaces as ss

    wake, finish = asyncio.Event(), asyncio.Event()
    app = SimpleNamespace(state=SimpleNamespace(agent_execution=ss.ExecutionStatus(), storage_recheck_wake=wake))
    if under_way:
        app.state.agent_execution.maintenance_task = asyncio.create_task(finish.wait())
    ss.recheck_after_maintenance(app)
    assert wake.is_set() is not under_way
    finish.set()
    await asyncio.wait_for(wake.wait(), 5)


@pytest.mark.asyncio
async def test_a_person_who_leaves_does_not_lose_the_closing(instances, fixture, tmp_path, monkeypatch):
    async with gateway(instances, fixture, tmp_path, monkeypatch) as case:
        saving = await case.change("suspend")
        saving.cancel()
        assert await case.host.reconcile() is True and case.host.registry.external_slots() == 1
        case.stop.set()
        await asyncio.wait({saving}, timeout=20)
        assert saving.cancelled() and not case.objects and not case.attachments.closing
        assert await case.ready() and case.host.registry.external_slots() == 0


@pytest.mark.asyncio
async def test_the_check_qualifies_the_workspaces_after_a_slow_closing(instances, fixture, tmp_path, monkeypatch):
    """SQLite has one writer, so there the stop's transaction itself holds the next workspace up."""
    from deerflow.spaces.attachments import ResourceMount

    if instances[2].kw["bind"].dialect.name == "sqlite":
        pytest.skip("Needs row locks")
    async with gateway(instances, fixture, tmp_path, monkeypatch) as case:
        other = await create(instances[0], name="Other")
        home = await instances[1].registry.get(actor=other.principal, space_id=other.home_id)
        claim = await case.attachments.attach(actor=other.principal, incarnation=operation(), resources=(ResourceMount(home.id, home.generation, "home", True),))
        case.objects[claim.container_id] = {"Id": claim.container_id, "Name": "/hartmesh-space-" + claim.id}
        await case.change("delete")
        assert await asyncio.wait_for(case.host.reconcile(), 10) is True
        assert case.host.registry.homes[other.home_id].attachment_id == claim.id and await case.ready(other.id)
        assert case.host.registry.external_slots() == 2
