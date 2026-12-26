"""A sandbox start that was only slow is made once more, inside the readiness budget.

The provider, the journal bridge and the local backend are the real ones. Docker is a
stateful fake, and a step that runs out of time moves a fake clock instead of waiting.
"""

import asyncio
import json
import re
import subprocess
import threading
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_aio_sandbox_restricted_creation_ports import DockerCLI
from test_native_create_local_backend import backend
from test_native_create_provider import fixture as fixture
from test_native_create_provider_cancellation import prepare

from deerflow.community.aio_sandbox import aio_sandbox_provider as provider_module
from deerflow.community.aio_sandbox.local_backend import _START_TOKEN_LABEL
from deerflow.community.aio_sandbox.native_creation import NativeCreateUnconfirmed
from deerflow.config.paths import Paths, paths_scope
from deerflow.runtime import RunManager, RunStatus
from deerflow.runtime.turn_phases import turn_phases
from deerflow.sandbox.acquisition_stop import stoppable_acquisition
from deerflow.sandbox.lease import SandboxClientUnavailableError, SandboxLeaseManager
from deerflow.spaces.docker import StorageHostUnqualified
from deerflow.spaces.native_create_evidence import ATTEMPT_LABEL

SLOT_LABELS = {"hartmesh.storage.space." + "b" * 32: "1"}
STEPS = {
    "network": ["network", "create"],
    "connect": ["network", "connect"],
    "start": ["start"],
    "install": ["exec"],
    "primary": ["run"],
}


class SlowDocker(DockerCLI):
    """Docker whose chosen step carries its request out, but answers too late."""

    def __init__(self, *slow):
        super().__init__(None)
        self.slow, self.now, self.primaries, self.on_slow = list(slow), 1000.0, [], lambda: None

    def run(self, cmd, **kwargs):
        if cmd[1] == "inspect" and len(cmd) == 3 and re.fullmatch(r"[0-9a-f]{64}", cmd[2]):
            (entry,) = [value for value in self.containers.values() if value["Id"] == cmd[2]]
            self.calls.append(tuple(cmd))
            return self._response(cmd, kwargs, stdout=json.dumps([entry]))
        response = super().run(cmd, **kwargs)
        if cmd[1] == "run":
            self.primaries.append(cmd)
        if self.slow and cmd[1 : 1 + len(STEPS[self.slow[0]])] == STEPS[self.slow[0]]:
            self.slow.pop(0)
            self.now += kwargs.get("timeout") or 600
            self.on_slow()
            raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))
        return response

    def record_main_container(self, cmd):
        entry = super().record_main_container(cmd)
        entry["Id"] = f"{len(self.primaries) + 1:064x}"
        return entry


@pytest.fixture
def start(fixture, tmp_path, monkeypatch):
    """Create one chat's sandbox on the given Docker, through either creator."""
    provider, owner = fixture

    def build(docker, *, budget=60.0):
        local = backend(None)
        local._network_mode, local._network_config = "isolated", {"mode": "isolated"}
        local._runtime_runner = docker.run
        provider._backend = local
        bridge = prepare(provider, owner, monkeypatch)
        create = local.create
        local.create = Mock(side_effect=lambda *args, **kwargs: create(*args, **{**kwargs, "storage_labels": SLOT_LABELS}))
        local.destroy = Mock(side_effect=AssertionError("Nothing was handed back to destroy"))
        monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.get_free_port", lambda **kwargs: 19080)
        monkeypatch.setattr("deerflow.community.aio_sandbox.local_backend.time.sleep", lambda seconds: None)
        monkeypatch.setattr(provider_module, "_monotonic", lambda: docker.now)
        monkeypatch.setattr(provider, "sandbox_ready_timeout", lambda: budget)
        monkeypatch.setattr(provider, "_own_before_readiness", lambda *_args: None)
        monkeypatch.setattr(provider, "_register_created_sandbox", lambda _thread, sandbox_id, info, **_kwargs: info)

        def run(asynchronous):
            with paths_scope(Paths(tmp_path / "legacy")):
                if asynchronous:
                    return asyncio.run(provider._create_sandbox_async("chat", "a", user_id="alice"))
                return provider._create_sandbox("chat", "a", user_id="alice")

        return SimpleNamespace(run=run, provider=provider, local=local, bridge=bridge)

    return build


both = pytest.mark.parametrize("asynchronous", [False, True], ids=["thread", "loop"])


@both
@pytest.mark.parametrize("step", ["network", "connect", "start", "install"])
def test_a_slow_step_before_the_sandbox_was_requested_is_repeated_once(start, asynchronous, step):
    docker = SlowDocker(step)
    chat = start(docker)
    with turn_phases(correlation_id="turn") as journal:
        info = chat.run(asynchronous)
    assert info.container_id == f"{1:064x}"
    assert len(docker.primaries) == 1, "Only the second attempt asked for a sandbox"
    assert chat.local.create.call_count == 2
    assert chat.bridge.evidence.pending() == ()
    # What is left is one set, and all of it belongs to the second attempt.
    tokens = {entry["Config"]["Labels"][_START_TOKEN_LABEL] for entry in docker.containers.values()} | {entry["Labels"][_START_TOKEN_LABEL] for entry in docker.networks.values()}
    assert len(docker.containers) == 2 and len(docker.networks) == 2 and len(tokens) == 1
    snapshot = journal.snapshot()
    assert (snapshot.create_attempts, snapshot.failed_attempts) == (2, 1)


@both
def test_a_second_slow_start_ends_with_its_error(start, asynchronous):
    docker = SlowDocker("start", "start", "start")
    chat = start(docker)
    with pytest.raises(NativeCreateUnconfirmed):
        chat.run(asynchronous)
    assert chat.local.create.call_count == 2 and docker.primaries == []
    assert not docker.containers and not docker.networks
    assert chat.bridge.evidence.pending() == () and not chat.provider._starting


@both
def test_a_spent_readiness_budget_allows_no_second_attempt(start, asynchronous):
    docker = SlowDocker("start")
    chat = start(docker, budget=15.0)
    with pytest.raises(NativeCreateUnconfirmed):
        chat.run(asynchronous)
    assert chat.local.create.call_count == 1 and docker.primaries == []


@both
def test_a_requested_sandbox_without_an_answer_is_never_requested_again(start, asynchronous):
    docker = SlowDocker("primary")
    chat = start(docker, budget=3600.0)
    with pytest.raises(NativeCreateUnconfirmed):
        chat.run(asynchronous)
    assert chat.local.create.call_count == 1 and len(docker.primaries) == 1
    (pending,) = chat.bridge.evidence.pending()
    assert ATTEMPT_LABEL + "=" + pending.id in docker.primaries[0]


@both
def test_an_attempt_not_proved_withdrawn_is_not_repeated(start, asynchronous):
    docker = SlowDocker("start")
    chat = start(docker)
    docker.fail_proxy_stop = True
    with pytest.raises(NativeCreateUnconfirmed):
        chat.run(asynchronous)
    assert chat.local.create.call_count == 1 and docker.primaries == []
    assert len(chat.bridge.evidence.pending()) == 1


@both
def test_a_refusal_keeps_its_own_outcome(start, asynchronous):
    docker = SlowDocker()
    chat = start(docker)
    admitted = iter([nullcontext()])

    def admit(_owner, _slots):
        try:
            return next(admitted)
        except StopIteration:
            raise StorageHostUnqualified("This slot is busy") from None

    chat.bridge._admit_native = admit
    with pytest.raises(NativeCreateUnconfirmed) as caught:
        chat.run(asynchronous)
    assert "This slot is busy" in str(caught.value.__cause__.__cause__)
    assert chat.bridge.evidence.pending() == ()
    assert chat.local.create.call_count == 1 and docker.primaries == []


def test_a_stop_during_a_slow_start_leaves_no_second_attempt_in_a_thread(start):
    docker = SlowDocker("start")
    chat = start(docker)
    stop = threading.Event()
    docker.on_slow = stop.set
    token = provider_module._ACQUISITION_CANCELLED.set(stop)
    try:
        with pytest.raises(provider_module._AcquisitionCancelledError):
            chat.run(False)
    finally:
        provider_module._ACQUISITION_CANCELLED.reset(token)
    assert chat.local.create.call_count == 1 and docker.primaries == []
    assert not docker.containers and not chat.provider._starting


def test_the_shared_stop_signal_reaches_a_creator_in_a_thread(start):
    docker = SlowDocker("start")
    chat = start(docker)

    async def scenario():
        loop = asyncio.get_running_loop()
        with stoppable_acquisition() as stop:

            async def tell():
                stop()

            docker.on_slow = lambda: asyncio.run_coroutine_threadsafe(tell(), loop).result(5)
            await asyncio.to_thread(chat.run, False)

    with pytest.raises(provider_module._AcquisitionCancelledError):
        asyncio.run(scenario())
    assert chat.local.create.call_count == 1 and docker.primaries == []


@pytest.fixture
def tool_call(start, tmp_path, monkeypatch):
    """Acquire as a chat's tool call does, through the lease manager and every lock.

    Those layers wait a cancelled acquisition out instead of cancelling it, so a
    creator called directly would not show whether a Stop reaches it.
    """

    def build(docker):
        chat = start(docker)
        provider = chat.provider
        monkeypatch.setattr(type(provider), "requires_managed_chat_storage_validation", False)
        monkeypatch.setattr(provider, "_ensure_skills_projection", lambda *_args: None)
        monkeypatch.setattr(provider, "_reuse_in_process_sandbox", lambda *_args, **_kwargs: None)
        monkeypatch.setattr(provider, "_sandbox_id_for_thread", lambda *_args: "a")
        monkeypatch.setattr(provider, "_reclaim_warm_pool_sandbox", lambda *_args, **_kwargs: None)
        monkeypatch.setattr(provider, "_thread_lock_path", lambda *_args, **_kwargs: tmp_path / "chat.lock")
        monkeypatch.setattr(provider, "_recheck_cached_sandbox", lambda *_args, **_kwargs: None)
        monkeypatch.setattr(provider, "_discover_thread_sandbox", lambda *_args, **_kwargs: None)
        monkeypatch.setattr(provider, "_register_created_sandbox", lambda _thread, sandbox_id, _info, **_kwargs: sandbox_id)

        async def acquire():
            with paths_scope(Paths(tmp_path / "legacy")):
                return await SandboxLeaseManager(provider).acquire_async("run", "chat", user_id="alice")

        return chat, acquire

    return build


async def _until_the_run_is_told(run):
    """Let the loop carry the cancellation down through the layers above the creator."""
    while not run.cancelling():
        await asyncio.sleep(0)
    for _ in range(20):
        await asyncio.sleep(0)


# A person's Stop and an account that is turned off both cancel the run; a closing Gateway shuts its manager down.
@pytest.mark.parametrize("end", ["cancelled", "gateway-closes"])
def test_a_run_that_ends_during_a_slow_start_gets_no_second_attempt(tool_call, end):
    docker = SlowDocker("start")
    chat, acquire = tool_call(docker)

    async def scenario():
        loop, runs, ending = asyncio.get_running_loop(), RunManager(), []
        record = await runs.create("chat", user_id="alice")
        await runs.set_status(record.run_id, RunStatus.running)

        async def end_run():
            ending.append(asyncio.create_task(runs.cancel(record.run_id, action="interrupt") if end == "cancelled" else runs.shutdown(timeout=5)))
            await _until_the_run_is_told(record.task)

        docker.on_slow = lambda: asyncio.run_coroutine_threadsafe(end_run(), loop).result(5)
        record.task = asyncio.create_task(acquire())
        with pytest.raises(asyncio.CancelledError):
            await record.task
        await asyncio.gather(*ending)

    asyncio.run(scenario())
    assert chat.local.create.call_count == 1 and docker.primaries == []
    assert not docker.containers and not docker.networks and not chat.provider._starting
    assert chat.bridge.evidence.pending() == ()


def test_a_tool_call_that_nobody_ended_gets_its_second_attempt(tool_call):
    """The control: the same entry, so the two tests above cannot pass for another reason."""
    docker = SlowDocker("start")
    chat, acquire = tool_call(docker)
    with pytest.raises(SandboxClientUnavailableError):
        # Registration is not part of this fixture, so no client is there to bind.
        asyncio.run(acquire())
    assert chat.local.create.call_count == 2 and len(docker.primaries) == 1


@both
def test_a_provider_that_closed_during_a_slow_start_makes_no_second_attempt(start, asynchronous):
    docker = SlowDocker("start")
    chat = start(docker)
    docker.on_slow = lambda: setattr(chat.provider, "_shutdown_called", True)
    with pytest.raises(RuntimeError, match="shut down"):
        chat.run(asynchronous)
    assert chat.local.create.call_count == 1 and docker.primaries == []


def test_the_warning_names_the_step_that_ran_out_of_time(start, caplog, monkeypatch):
    """A real child process, because the frames of its wait used to hide the step."""
    docker = SlowDocker()
    chat = start(docker, budget=0.0)
    fake = docker.run

    def run(cmd, **kwargs):
        if cmd[1] == "start":
            return subprocess.run(["sleep", "5"], capture_output=True, text=True, timeout=0.01)
        return fake(cmd, **kwargs)

    chat.local._runtime_runner = run
    with caplog.at_level("WARNING"), pytest.raises(NativeCreateUnconfirmed):
        chat.run(False)
    (message,) = [record.getMessage() for record in caplog.records if "Managed native sandbox creation unconfirmed:" in record.getMessage()]
    assert '"function":"_start_network_proxy"' in message
