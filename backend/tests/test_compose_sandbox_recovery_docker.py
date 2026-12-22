"""Qualify interrupted ordinary AIO execution against the pinned Compose image."""

from __future__ import annotations

import asyncio
import atexit
import os
import re
import shlex
import subprocess
import uuid
from pathlib import Path

import pytest
import yaml
from _aio_new_file_contract import assert_gated_write_creates_only_new_files
from test_compose_chat_storage import pinned_chat_volume
from test_storage_spaces_volume_native import typed_prepared_pool as typed_prepared_pool

from app.gateway.chat_storage import PreparedChatStorage
from deerflow.community.aio_sandbox.aio_sandbox_provider import AioSandboxProvider
from deerflow.community.aio_sandbox.native_resource_set import NativeResourceSet
from deerflow.config.app_config import AppConfig, pop_current_app_config, push_current_app_config
from deerflow.config.paths import Paths, paths_scope
from deerflow.config.sandbox_config import SandboxConfig
from deerflow.sandbox.exceptions import SandboxRecoveryDeferredError
from deerflow.sandbox.lease import acquire_sandbox_client_lease, get_sandbox_lease_manager
from deerflow.spaces.chat_bridge import ChatStorageHost, install_chat_storage_host, remove_chat_storage_host
from deerflow.spaces.chat_paths import ChatStoragePaths
from deerflow.spaces.docker import DockerStorageAdapter
from deerflow.spaces.native_create_evidence import DIRECTORY
from deerflow.spaces.runtime_owner import RUNTIME_LOCK, PoolRuntimeOwner
from deerflow.utils.file_io import await_drained

COMPOSE_CONFIG = Path(__file__).resolve().parents[2] / "deploy/compose/config.yaml"
OUTPUTS = "/mnt/user-data/outputs"
COMPLETED = "HARTMESH_COMMAND_COMPLETED"


def _docker(*arguments, check=True):
    return subprocess.run(["docker", *arguments], check=check, capture_output=True, text=True, timeout=15)


async def _remove_interrupted_primary(container_id):
    assert re.fullmatch(r"[0-9a-f]{64}", container_id)
    await asyncio.to_thread(_docker, "container", "rm", "-f", container_id)
    absent = await asyncio.to_thread(_docker, "container", "inspect", container_id, check=False)
    assert absent.returncode == 1 and absent.stdout.strip() in ("", "[]")
    assert absent.stderr.strip() in (
        f"Error: No such container: {container_id}",
        f"error: no such container: {container_id}",
        f"Error response from daemon: No such container: {container_id}",
    )


async def _await_observable_effect(worker, ready, effects):
    async with asyncio.timeout(15):
        while not ready.exists():
            assert not worker.done(), f"Command completed before its effect was observed: {worker.result()}"
            await asyncio.sleep(0.05)
    assert effects.read_bytes() == b"one effect\n"
    assert not worker.done(), "The interrupted call already returned its receipt"


def _managed_runtime(pool):
    pool.mkdir(mode=0o700)
    (pool / RUNTIME_LOCK).touch(mode=0o600)
    (pool / DIRECTORY).mkdir(mode=0o700)
    return PoolRuntimeOwner(pool)


def _qualify_managed_runtime(provider, pool_owner):
    provider._backend._runtime_runner = pool_owner.run
    adapter = DockerStorageAdapter.from_local_backend(provider._backend, pool=pool_owner.pool, clean_probe=False)
    evidence = pool_owner.qualify_native_evidence(provider, daemon_id=adapter.host_id)
    provider._install_native_creation(evidence, adapter)
    assert provider._pool_runtime_current()
    provider._reconcile_orphans()


async def _shutdown_provider(provider, *, missing_primary=None):
    try:
        await await_drained(asyncio.to_thread(provider.shutdown))
    except RuntimeError as exc:
        # Production may still require original durable proof. At this point
        # the fixture owner has independently proved its own set absent.
        if missing_primary is None or provider._cleanup_retry_ids != {missing_primary.sandbox_id} or "Failed to destroy 1 sandbox(es)" not in str(exc):
            raise
        await asyncio.to_thread(missing_primary.sandbox.close, cleanup_sessions=False)
        await asyncio.to_thread(provider.reset)
        provider._ownership.close()
    finally:
        atexit.unregister(provider.shutdown)


def _capture_paired_resources(backend, info):
    actual = backend._native_candidate_container(info)
    assert actual.network_mode == "allowlist" and actual.slots
    reader = NativeResourceSet(backend)
    _, members = reader.capture(reader.inspect("container", actual.container_id), actual)
    return members


def _confirm_paired_resources(backend, members, *, remove=False):
    reader = NativeResourceSet(backend)
    for member in members:
        by_id = reader.inspect(member.kind, member.identity)
        by_name = reader.inspect(member.kind, member.name)
        if remove and by_id is None and by_name is None:
            continue
        assert by_id is not None and by_name is not None
        assert by_id["Id"] == by_name["Id"] == member.identity
        assert by_id["Created"] == by_name["Created"] == member.created_at
        if remove:
            arguments = [member.kind, "rm", member.identity]
            if member.kind == "container":
                arguments.insert(2, "-f")
            # This is the independent fixture owner's original graph. The
            # recovered provider saw the loss without this prior observation.
            _docker(*arguments)
            assert reader.inspect(member.kind, member.identity) is None
            assert reader.inspect(member.kind, member.name) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("managed", [False, True], ids=["open", "managed-allowlist"])
async def test_compose_aio_recovers_stored_chat_without_replaying_interrupted_command(tmp_path, monkeypatch, request, managed):
    image = os.environ.get("HARTMESH_INSTANCE_AIO_IMAGE")
    if not image and os.environ.get("HARTMESH_REQUIRE_MANAGED_STORAGE") != "1":
        pytest.skip("Requires Docker and the pinned HARTMESH_INSTANCE_AIO_IMAGE")
    template = yaml.safe_load(COMPOSE_CONFIG.read_text(encoding="utf-8"))["sandbox"]
    assert image == template["image"] and "@sha256:" in image
    assert template["use"] == "deerflow.community.aio_sandbox:AioSandboxProvider"
    await asyncio.to_thread(_docker, "image", "inspect", image)
    if managed:
        assert template["network"]["mode"] == "allowlist"
        await asyncio.to_thread(_docker, "image", "inspect", template["network"]["proxy_image"])

    monkeypatch.setenv("DEER_FLOW_SANDBOX_HOST", "127.0.0.1")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_CONTAINER_USER", "1000:1000")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_IMAGE_STARTUP_CAPS", "0")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_SECCOMP_UNCONFINED", "0")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_MEMORY", "1024m")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_CPUS", "2")
    monkeypatch.setenv("DEER_FLOW_SANDBOX_PIDS_LIMIT", "256")
    monkeypatch.delenv("DEER_FLOW_HOST_BASE_DIR", raising=False)
    extensions = tmp_path / "extensions.json"
    extensions.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(extensions))

    owner = "fixture-owner"
    thread = uuid.uuid4().hex
    base = Paths(tmp_path / "state")
    pool_owner = catalog = None
    if managed and os.environ.get("HARTMESH_REQUIRE_MANAGED_STORAGE") == "1":
        catalog = request.getfixturevalue("typed_prepared_pool").load()
        spec = next(item for item in catalog.volumes.values() if item.kind == "user")
        volume = catalog.verify(spec.slot_id)
    else:
        volume = pinned_chat_volume(tmp_path / "backing")
    if managed:
        pool_owner = _managed_runtime(tmp_path / "custody")
    (volume.data_path / "files").mkdir(exist_ok=True)
    paths = ChatStoragePaths(base, user_id=owner, user=volume)
    mounts = paths.mounts(thread, user_id=owner)
    outputs = Path(next(source for source, dest, _ in mounts.binds if dest == OUTPUTS))
    admitted = True

    async def prepare(user_id, thread_id):
        if not admitted or (user_id, thread_id) != (owner, thread):
            raise PermissionError("Conversation access was withdrawn")
        if catalog is not None:
            verified = await asyncio.to_thread(catalog.verify, volume.spec.slot_id, previous=volume)
            current = ChatStoragePaths(base, user_id=owner, user=verified)
            return PreparedChatStorage(current, current.mounts(thread, user_id=owner))
        return PreparedChatStorage(paths, mounts)

    host = ChatStorageHost(asyncio.get_running_loop(), prepare, pool_runtime_owner=pool_owner)
    config = AppConfig(
        models=[],
        sandbox=SandboxConfig.model_validate(
            {
                **template,
                "container_prefix": "hartmesh-aio-recovery-" + uuid.uuid4().hex[:16],
                "mounts": [],
                "network": template["network"] if managed else {"mode": "open"},
                "ownership": {"type": "memory"},
            }
        ),
    )
    provider = first = second = worker = None
    paired = ()
    primary_lost = False

    async def cleanup():
        try:
            if worker is not None:
                await await_drained(asyncio.gather(worker, return_exceptions=True))
            for lease in (second, first):
                if lease is not None:
                    await lease.release()
        finally:
            try:
                if provider is not None:
                    with paths_scope(base):
                        if primary_lost and paired:
                            await await_drained(asyncio.to_thread(_confirm_paired_resources, provider._backend, paired, remove=True))
                        await _shutdown_provider(provider, missing_primary=first if primary_lost and paired else None)
            finally:
                pop_current_app_config()
                remove_chat_storage_host(host)
                await host.close()
                if pool_owner is not None:
                    pool_owner.close()

    install_chat_storage_host(host)
    push_current_app_config(config)
    try:
        with paths_scope(base):
            if pool_owner is None:
                provider = await asyncio.to_thread(AioSandboxProvider)
            else:
                provider = await asyncio.to_thread(pool_owner.resolve_provider, AioSandboxProvider)
                await asyncio.to_thread(_qualify_managed_runtime, provider, pool_owner)
            first = await acquire_sandbox_client_lease(provider, thread, user_id=owner, owner_prefix="original")
            assert first.sandbox is not None
            original_info = provider._sandbox_infos[first.sandbox_id]
            original_cid = original_info.container_id
            original_owner = first.owner_id
            if managed:
                paired = await asyncio.to_thread(_capture_paired_resources, provider._backend, original_info)
            # Only this fixture's bound directory. Pytest may run as a host UID
            # different from the image's 1000; the enclosing host path is private.
            outputs.chmod(0o777)
            run = first.sandbox.execute_command
            confirmed = await first.run_sync(run, f"printf 'stored result\n' > {OUTPUTS}/known.txt && printf '{COMPLETED}\n'")
            assert confirmed.strip() == COMPLETED
            assert not first.sandbox.execution_outcome_uncertain
            effect_path, ready_path = outputs / "effects.txt", outputs / "effect-fsynced"
            program = (
                "import os, time; from pathlib import Path; "
                f"f = open('{OUTPUTS}/{effect_path.name}', 'ab'); f.write(b'one effect\\n'); f.flush(); os.fsync(f.fileno()); f.close(); "
                f"Path('{OUTPUTS}/{ready_path.name}').touch(); time.sleep(60); print('{COMPLETED}')"
            )
            worker = asyncio.create_task(first.run_sync(run, "python3 -c " + shlex.quote(program), timeout=30))
            await _await_observable_effect(worker, ready_path, effect_path)
            await _remove_interrupted_primary(original_cid)
            primary_lost = True
            outcome = await asyncio.wait_for(asyncio.shield(worker), timeout=20)
            assert "command outcome is unknown" in outcome and "was not retried" in outcome
            assert "Check the command's files" in outcome
            assert COMPLETED not in outcome
            assert effect_path.read_bytes() == b"one effect\n"
            await first.release()
            assert first.sandbox.execution_outcome_uncertain

            admitted = False
            with pytest.raises(PermissionError, match="Conversation access was withdrawn"):
                await acquire_sandbox_client_lease(provider, thread, user_id=owner, owner_prefix="revoked")
            admitted = True
            if managed:
                with pytest.raises(SandboxRecoveryDeferredError, match="paired Docker resources"):
                    await acquire_sandbox_client_lease(provider, thread, user_id=owner, owner_prefix="unconfirmed")
                assert provider.get(first.sandbox_id) is None
                with provider._lock:
                    assert provider._sandbox_infos[first.sandbox_id] is original_info
                    assert original_info.runtime_recovery_required
                    assert provider._counted_slots_locked()[1:] == (1, 0, 0)
                assert await asyncio.to_thread(NativeResourceSet(provider._backend).inspect, "container", original_info.container_name) is None
                assert effect_path.read_bytes() == b"one effect\n"
                assert (outputs / "known.txt").read_bytes() == b"stored result\n"
                await asyncio.to_thread(_confirm_paired_resources, provider._backend, paired)
                await asyncio.to_thread(_confirm_paired_resources, provider._backend, paired, remove=True)
                await _shutdown_provider(provider, missing_primary=first)
                provider = None
                paired = ()
                remove_chat_storage_host(host)
                await host.close()
                pool_owner.close()
                # Start a new owner lifetime on the same journal and stored
                # files, after confirmed original resource absence.
                pool_owner = PoolRuntimeOwner(pool_owner.pool)
                host = ChatStorageHost(asyncio.get_running_loop(), prepare, pool_runtime_owner=pool_owner)
                install_chat_storage_host(host)
                provider = await asyncio.to_thread(pool_owner.resolve_provider, AioSandboxProvider)
                await asyncio.to_thread(_qualify_managed_runtime, provider, pool_owner)
            second = await acquire_sandbox_client_lease(provider, thread, user_id=owner, owner_prefix="later")
            assert second.sandbox is not None and second.sandbox is not first.sandbox
            assert second.sandbox_id == first.sandbox_id
            assert not second.sandbox.execution_outcome_uncertain
            replacement_cid = provider._sandbox_infos[second.sandbox_id].container_id
            assert re.fullmatch(r"[0-9a-f]{64}", replacement_cid) and replacement_cid != original_cid
            await get_sandbox_lease_manager(provider).release_async(original_owner)
            outputs.chmod(0o777)
            assert await second.run_sync(second.sandbox.read_file, OUTPUTS + "/known.txt") == "stored result\n"
            assert await second.run_sync(second.sandbox.read_file, OUTPUTS + "/effects.txt") == "one effect\n"
            await second.run_sync(assert_gated_write_creates_only_new_files, second.sandbox, OUTPUTS)
    except BaseException as body_error:
        try:
            await cleanup()
        except BaseException as cleanup_error:
            raise BaseExceptionGroup("Recovery assertions and fixture teardown failed", [body_error, cleanup_error]) from None
        raise
    else:
        await cleanup()
